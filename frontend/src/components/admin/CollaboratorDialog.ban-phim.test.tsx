/**
 * CollaboratorDialog (ô "Nhân viên quản lý") — chọn bằng BÀN PHÍM (gói menu lượt 7, owner chốt 08-12 mục 18; lỗi gốc ở lượt 6: `Command`
 * không có `CommandList`).
 *
 * cmdk 1.1.1 chỉ tìm mục trong vùng do `Command.List` gắn ref (`getValidItems()` `index.tsx:492-494`, `getSelectedItem()` `:488-490`):
 * thiếu `CommandList` thì không mục nào được `aria-selected`, mũi tên / Enter không làm gì (chỉ chuột chọn được). Khoá tĩnh
 * `command-list.static.test.ts` canh hình dạng mã; ca hành vi ở đây canh cái người dùng làm được.
 *
 * Dựng `CollaboratorDialog` (chế độ tạo) THẬT — `Dialog` + `Popover` + cmdk + react-hook-form trong jsdom; chỉ giả ba hook dữ liệu
 * (`useAdminUsersList`, `useAssignableUnits`, `useCreateCollaborator` / `useUpdateCollaborator`) và ô chọn đơn vị (không liên quan).
 * Ba cán bộ: hai người CÙNG TÊN "Nguyễn Văn An" (khác tên đăng nhập và vai: officer / manager) + một người khác tên. Nhãn trên nút sau
 * khi chọn là `${tên} (${vai})` nên KHÁC nhau giữa hai người cùng tên ⇒ nút cho biết chọn đúng người nào. Mỗi ca một bất biến:
 *  - A: mở ô ⇒ đúng MỘT mục được chọn sẵn (mục "Không có"); ↓ ↓ Enter ⇒ chọn người THỨ HAI trong danh sách (cùng tên với người thứ nhất, vai
 *    manager) — nút hiện "Nguyễn Văn An (manager)", không phải "(officer)";
 *  - B: gõ tìm "an" (còn đúng hai người cùng tên) rồi ↓ Enter ⇒ chọn người thứ hai TRONG DANH SÁCH ĐÃ LỌC (cũng "(manager)").
 *
 * Biến thể phá dự kiến: gỡ `CommandList` ⇒ A, B ĐỎ (không mục nào `aria-selected`: `expected [] to deeply equal [ 'radix-…' ]`).
 */
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { CollaboratorDialog } from "./CollaboratorDialog"

// Hằng ngoài `vi.mock` và giữ MỘT tham chiếu: `CollaboratorDialog` dựng `officers` bằng `useMemo` theo `usersData`.
const NHAN_VIEN = vi.hoisted(() => ({
  users: [
    { id: 101, username: "an.nv1", full_name: "Nguyễn Văn An", role: "officer" },
    { id: 102, username: "an.nv2", full_name: "Nguyễn Văn An", role: "manager" },
    { id: 103, username: "binh.tt", full_name: "Trần Thị Bình", role: "officer" },
  ],
}))

vi.mock("@/hooks/useAdminUsers", () => ({
  useAdminUsersList: () => ({ data: NHAN_VIEN, isLoading: false }),
  useAssignableUnits: () => ({ data: undefined, isLoading: false }),
}))
vi.mock("@/hooks/useCollaborators", () => ({
  useCreateCollaborator: () => ({ mutate: () => undefined, isPending: false }),
  useUpdateCollaborator: () => ({ mutate: () => undefined, isPending: false }),
}))
vi.mock("@/components/common/selectors", () => ({
  SmartUnitSelector: () => <div data-testid="unit-selector" />,
}))

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi đổi mục chọn); Radix Popover dùng hasPointerCapture.
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
  if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false
})

const cacMuc = () => screen.queryAllByRole("option")
/** `id` phần tử của các mục đang `aria-selected` (duy nhất mỗi mục, kể cả khi chữ hiển thị trùng). */
const dangChon = () => cacMuc().filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.id)

/**
 * Mở hộp thoại tạo CTV, mở phần "Thông tin bổ sung", rồi mở ô "Nhân viên quản lý". Trả về nút của ô (đọc TRƯỚC khi mở: sau khi mở,
 * ô tìm cũng có role `combobox`) và ô tìm.
 */
async function moOChon() {
  render(<CollaboratorDialog open onOpenChange={() => undefined} mode="create" />)
  fireEvent.click(screen.getByRole("button", { name: /Thông tin bổ sung/ }))
  const nut = await screen.findByRole("combobox")
  expect(nut).toHaveTextContent("Chọn nhân viên quản lý")
  fireEvent.click(nut)
  const oTim = await screen.findByPlaceholderText("Tìm theo tên…")
  await waitFor(() => expect(cacMuc()).toHaveLength(4))
  return { nut, oTim }
}

describe("CollaboratorDialog — ô 'Nhân viên quản lý' chọn bằng bàn phím (↓ Enter)", () => {
  it("A ↓ ↓ Enter ⇒ chọn người THỨ HAI trong danh sách: 'Nguyễn Văn An (manager)', không phải người cùng tên '(officer)'", async () => {
    const { nut, oTim } = await moOChon()
    const [khongCo, mot, hai] = cacMuc()
    // Mục đầu ("Không có") được chọn sẵn: nếu không có `CommandList` thì KHÔNG mục nào được chọn ⇒ ĐỎ ngay ở đây (mảng rỗng).
    await waitFor(() => expect(dangChon()).toEqual([khongCo.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([mot.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    await waitFor(() => expect(nut).toHaveTextContent("Nguyễn Văn An (manager)"))
    expect(nut).not.toHaveTextContent("(officer)")
  })

  it("B gõ tìm 'an' (còn đúng hai người cùng tên) rồi ↓ Enter ⇒ chọn người thứ hai TRONG DANH SÁCH ĐÃ LỌC: 'Nguyễn Văn An (manager)'", async () => {
    const { nut, oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "an" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(2))
    const [mot, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([mot.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    await waitFor(() => expect(nut).toHaveTextContent("Nguyễn Văn An (manager)"))
    expect(nut).not.toHaveTextContent("(officer)")
  })
})
