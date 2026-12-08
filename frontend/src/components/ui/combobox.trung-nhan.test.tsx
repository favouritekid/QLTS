/**
 * Combobox — hai lựa chọn CÙNG CHỮ, khác mã (gói menu lượt 4, owner chọn 08-12; cùng loại lỗi với Ctrl+K `CommandPalette.trung-nhan.test.tsx`).
 *
 * Trước sửa: `<CommandItem value={option.label}>`; cmdk coi các mục cùng `value` là MỘT (cùng `aria-selected`, mũi tên tìm "mục kế" từ
 * mục chọn đầu nên kẹt lại, Enter chọn mục ĐẦU) ⇒ chọn bằng bàn phím luôn ra lựa chọn thứ nhất, dù người dùng đã đưa mũi tên tới lựa
 * chọn thứ hai (vd. hai xã / phường cùng tên ở hai nơi: mã khác, chữ giống hệt). Nay `value = option.value` (định danh), nhãn đi qua
 * `keywords` và bộ lọc chỉ chấm trên nhãn.
 *
 * Dựng `Combobox` + `Popover` + cmdk THẬT trong jsdom. Mỗi ca một bất biến:
 *  - A: `data-value` của mọi lựa chọn KHÁC nhau (hai lựa chọn cùng chữ không bị cmdk gộp);
 *  - B: lúc mở đúng MỘT lựa chọn được chọn; ↓ đi tới lựa chọn THỨ HAI (cùng chữ), rồi tới lựa chọn kế;
 *  - C: ↓ rồi Enter ⇒ `onChange` với mã của lựa chọn THỨ HAI, đúng một lần (không phải mã của lựa chọn đầu);
 *  - D: gõ tìm vẫn lọc theo CHỮ: còn đúng hai lựa chọn cùng chữ; gõ chữ không có ⇒ hiện `emptyText`;
 *  - E: gõ tìm rồi ↓ Enter ⇒ chọn đúng lựa chọn thứ hai TRONG DANH SÁCH ĐÃ LỌC;
 *  - F: mã nội bộ KHÔNG chấm điểm: gõ đúng mã của một lựa chọn không làm nó hiện (kết quả tìm giữ như trước khi `value` đổi thành mã);
 *  - G: kiểu cũ `suggestions` (chuỗi, mã = chữ) vẫn chọn đúng bằng ↓ Enter;
 *  - H: khoá React không trùng (khoá theo mã, không theo nhãn).
 *
 * Biến thể phá dự kiến: `value` về lại nhãn ⇒ A, B, C, E ĐỎ; bỏ `keywords` ⇒ D, E ĐỎ (không mục nào khớp chữ gõ); bỏ bộ lọc riêng (dùng bộ
 * lọc mặc định, chấm cả mã) ⇒ chỉ F ĐỎ; bộ lọc chấm trên `value` thay vì nhãn ⇒ D, E, F ĐỎ; `key` theo nhãn ⇒ H ĐỎ.
 */
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { Combobox } from "./combobox"

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi đổi mục chọn); Radix Popover dùng hasPointerCapture.
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
  if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false
})

/** Hai xã cùng tên "Xã Tân Hòa" (mã khác nhau) + một xã khác tên — như hai nơi trùng tên trong cùng một danh sách. */
const LUA_CHON = [
  { value: "W-0001", label: "Xã Tân Hòa" },
  { value: "W-0002", label: "Xã Tân Hòa" },
  { value: "W-0003", label: "Phường Bình An" },
]

/** Mở ô chọn (bấm nút `combobox` của Combobox) và trả về `onChange` giả. Đọc nút TRƯỚC khi mở: sau khi mở ô tìm cũng có role `combobox`. */
async function moOChon(props: { options?: typeof LUA_CHON; suggestions?: string[] } = { options: LUA_CHON }) {
  const onChange = vi.fn()
  render(
    <Combobox
      value=""
      onChange={onChange}
      {...props}
      placeholder="Chọn xã"
      searchPlaceholder="Tìm xã…"
      emptyText="Không tìm thấy"
      ariaLabel="Chọn xã"
    />,
  )
  fireEvent.click(screen.getByRole("combobox", { name: "Chọn xã" }))
  const oTim = await screen.findByPlaceholderText("Tìm xã…")
  await waitFor(() => expect(cacMuc().length).toBeGreaterThan(0))
  return { onChange, oTim }
}

const cacMuc = () => screen.queryAllByRole("option")
/** `id` của các mục đang `aria-selected` (so theo `id` phần tử — duy nhất mỗi mục, kể cả khi `data-value` trùng). */
const dangChon = () => cacMuc().filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.id)

describe("Combobox — hai lựa chọn 'Xã Tân Hòa' (mã W-0001, W-0002)", () => {
  it("A mọi lựa chọn có `data-value` KHÁC nhau — hai lựa chọn cùng chữ không bị cmdk gộp", async () => {
    await moOChon()
    const giaTri = cacMuc().map((o) => o.getAttribute("data-value"))
    expect(giaTri).toHaveLength(3)
    expect(new Set(giaTri).size).toBe(3)
    // Đối chứng (ca không xanh rỗng): hai lựa chọn đầu thật sự cùng chữ hiển thị, là HAI phần tử khác nhau.
    const haiXa = screen.getAllByText("Xã Tân Hòa").map((s) => s.closest('[role="option"]'))
    expect(haiXa.every((o) => o !== null)).toBe(true)
    expect(new Set(haiXa.map((o) => o?.id)).size).toBe(2)
  })

  it("B lúc mở đúng MỘT lựa chọn được chọn; ↓ đi tới lựa chọn THỨ HAI (cùng chữ) rồi tới lựa chọn kế — mỗi lần đúng một", async () => {
    const { oTim } = await moOChon()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([cacMuc()[2].id]))
  })

  it("C ↓ rồi Enter ⇒ onChange với mã của lựa chọn THỨ HAI (W-0002), đúng một lần — không phải W-0001", async () => {
    const { onChange, oTim } = await moOChon()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("W-0002")
  })

  it("D gõ tìm vẫn lọc theo CHỮ: 'Tân' còn đúng hai lựa chọn cùng chữ; chữ không có ⇒ hiện emptyText", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "Tân" } })
    await waitFor(() => expect(cacMuc().map((o) => o.textContent)).toEqual(["Xã Tân Hòa", "Xã Tân Hòa"]))
    fireEvent.change(oTim, { target: { value: "Bình" } })
    await waitFor(() => expect(cacMuc().map((o) => o.textContent)).toEqual(["Phường Bình An"]))
    fireEvent.change(oTim, { target: { value: "zzz" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Không tìm thấy")).toBeInTheDocument()
  })

  it("E gõ tìm rồi ↓ Enter ⇒ chọn đúng lựa chọn thứ hai TRONG DANH SÁCH ĐÃ LỌC (W-0002)", async () => {
    const { onChange, oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "Tân" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(2))
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("W-0002")
  })

  it("F mã nội bộ KHÔNG chấm điểm: gõ đúng mã 'W-0003' không làm 'Phường Bình An' hiện (tìm theo chữ hiển thị như trước)", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "W-0003" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Không tìm thấy")).toBeInTheDocument()
  })

  it("H không cảnh báo khoá React trùng — khoá theo mã, không theo nhãn (hai lựa chọn cùng chữ)", async () => {
    const loi = vi.spyOn(console, "error").mockImplementation(() => {})
    const { oTim } = await moOChon()
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    const trung = loi.mock.calls.filter((c) => c.map((a) => String(a)).join(" ").includes("same key"))
    expect(trung).toEqual([])
  })
})

describe("Combobox — kiểu cũ `suggestions` (chuỗi; mã = chữ)", () => {
  it("G ↓ ↓ Enter ⇒ onChange với chuỗi thứ ba", async () => {
    const { onChange, oTim } = await moOChon({ suggestions: ["admin", "manager", "officer"] })
    expect(cacMuc().map((o) => o.textContent)).toEqual(["admin", "manager", "officer"])
    const [dau, hai, ba] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([ba.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("officer")
  })
})
