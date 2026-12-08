/**
 * SmartConsultationStatusSelector (kiểu `combobox`) — hai trạng thái CÙNG TÊN, CÙNG GIAI ĐOẠN, khác mã (gói menu lượt 5, owner chọn
 * 08-12; cùng loại lỗi với `Combobox` lượt 4 và Ctrl+K lượt 3).
 *
 * Trước sửa: `<CommandItem value={`${tên} ${giai đoạn}`}>`. `consultation_status` chỉ khoá `id` và `code` (tên KHÔNG duy nhất) nên hai
 * trạng thái cùng tên trong một giai đoạn cho cùng `value` ⇒ cmdk coi là MỘT (cùng `aria-selected`; mũi tên kẹt; Enter chọn mục ĐẦU)
 * ⇒ bàn phím luôn ra trạng thái thứ nhất. Nay `value = status.id`, chữ khớp tìm (tên + giai đoạn) đi qua `keywords`, bộ lọc chung
 * chỉ chấm trên `keywords[0]`. Lượt 7 (owner chốt 08-12, mục 16): gõ tìm chỉ LỌC, giữ thứ tự giai đoạn / trạng thái — bộ lọc là
 * `filterByKeywordKeepOrder` (điểm 0/1), không phải `filterByKeyword` (chấm điểm ⇒ cmdk xếp lại theo điểm khớp).
 *
 * Dựng `SmartConsultationStatusSelector` + `Popover` + cmdk THẬT trong jsdom; chỉ giả ba hook dữ liệu của `usePipeline` và `useAuth`
 * (không gọi mạng). Mỗi ca một bất biến:
 *  - A: `data-value` của mọi lựa chọn KHÁC nhau (hai trạng thái cùng tên không bị gộp) và bằng `status.id`;
 *  - B: ↓ Enter ⇒ `onChange` với id của trạng thái THỨ HAI cùng tên, đúng một lần — không phải trạng thái thứ nhất;
 *  - D: gõ tìm vẫn lọc theo CHỮ (tên / giai đoạn): "liên" còn đúng hai trạng thái cùng tên; "Kết" (tên giai đoạn) còn trạng thái của
 *    giai đoạn ấy; chữ không có ⇒ câu "không tìm thấy";
 *  - E: gõ tìm rồi ↓ Enter ⇒ chọn đúng trạng thái thứ hai TRONG DANH SÁCH ĐÃ LỌC;
 *  - F: mã nội bộ KHÔNG chấm điểm: gõ đúng mã của một trạng thái không làm nó hiện;
 *  - H: gõ tìm chỉ LỌC, giữ thứ tự cây: "h" khớp cả bốn trạng thái, trong giai đoạn "Tư vấn" mục "Hẹn gặp" (khớp mạnh hơn, đứng SAU trong cây)
 *    vẫn đứng sau hai "Đã liên hệ" (đối chứng ngay trong ca: điểm của nó cao hơn);
 *  - I: gõ rồi xoá chữ tìm ⇒ danh sách ĐÚNG thứ tự cây (cmdk không tự trả DOM về thứ tự cũ khi chữ tìm rỗng).
 *
 * Biến thể phá dự kiến: `value` về chữ ⇒ A, B, E ĐỎ; bỏ `keywords` ⇒ D, E ĐỎ; bỏ bộ lọc chung (bộ lọc mặc định chấm cả mã) ⇒ F ĐỎ; bộ lọc
 * chấm trên `value` ⇒ D, E, F ĐỎ; `keywords` chỉ có tên (mất tìm theo giai đoạn) ⇒ chỉ D ĐỎ; về `filterByKeyword` (chấm điểm, xếp theo
 * điểm) ⇒ H, I ĐỎ.
 */
import type { ComponentProps } from "react"
import { beforeAll, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { filterByKeyword } from "@/components/ui/command-filter"
import { SmartConsultationStatusSelector } from "./SmartConsultationStatusSelector"

// Giai đoạn "Tư vấn" có hai trạng thái "Đã liên hệ" (zq-0001, zq-0002) + "Hẹn gặp"; giai đoạn "Kết quả" có "Hoàn tất". Chữ gõ trong ca
// được chọn để KHÔNG là dãy con của tên khác (cmdk khớp mờ theo dãy con): "liên" cần chữ "l" — chỉ có ở "Đã liên hệ"; "Kết" cần "ế".
const DU_LIEU = vi.hoisted(() => {
  const trangThai = (id: string, name: string, stage_id: string) =>
    ({
      id,
      name,
      color_code: "#4CAF50",
      stage_id,
      outcome_type: "neutral",
      is_final: false,
      status_type: "transition",
      selectable_mode: "user",
      phase: "consultation",
      display_order: 1,
      is_universal: false,
      updates_pipeline: true,
      counts_for_funnel: true,
    }) as const
  return {
    giaiDoan: [
      { id: "gd-tuvan", name: "Tư vấn", order: 1, is_final_stage: false },
      { id: "gd-ketqua", name: "Kết quả", order: 2, is_final_stage: true },
    ],
    trangThai: [
      trangThai("zq-0001", "Đã liên hệ", "gd-tuvan"),
      trangThai("zq-0002", "Đã liên hệ", "gd-tuvan"),
      trangThai("zq-0003", "Hẹn gặp", "gd-tuvan"),
      trangThai("zq-0004", "Hoàn tất", "gd-ketqua"),
    ],
  }
})

vi.mock("@/hooks/usePipeline", () => ({
  useConsultationStatuses: () => ({ data: DU_LIEU.trangThai, isLoading: false }),
  usePipelineStages: () => ({ data: DU_LIEU.giaiDoan, isLoading: false }),
  useAllowedNextStatuses: () => ({ data: [], isLoading: false }),
}))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { role: "admin" } }) }))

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
async function moOChon(props: Partial<ComponentProps<typeof SmartConsultationStatusSelector>> = {}) {
  const onChange = vi.fn()
  render(<SmartConsultationStatusSelector variant="combobox" onChange={onChange} {...props} />)
  fireEvent.click(screen.getByRole("combobox"))
  const oTim = await screen.findByPlaceholderText("Tim kiem trang thai...")
  await waitFor(() => expect(cacMuc().length).toBeGreaterThan(0))
  return { onChange, oTim }
}

describe("SmartConsultationStatusSelector — hai trạng thái 'Đã liên hệ' (mã zq-0001, zq-0002)", () => {
  it("A mọi lựa chọn có `data-value` KHÁC nhau và bằng mã trạng thái — hai trạng thái cùng tên không bị cmdk gộp", async () => {
    await moOChon()
    expect(giaTri()).toEqual(["zq-0001", "zq-0002", "zq-0003", "zq-0004"])
    expect(new Set(giaTri()).size).toBe(4)
    // Đối chứng (ca không xanh rỗng): hai lựa chọn đầu thật sự cùng chữ hiển thị, là HAI phần tử khác nhau.
    const haiTrangThai = screen.getAllByText("Đã liên hệ").map((s) => s.closest('[role="option"]'))
    expect(haiTrangThai.every((o) => o !== null)).toBe(true)
    expect(new Set(haiTrangThai.map((o) => o?.id)).size).toBe(2)
  })

  it("B ↓ Enter ⇒ onChange với mã của trạng thái THỨ HAI cùng tên ('zq-0002') — không phải trạng thái thứ nhất, đúng một lần", async () => {
    const { onChange, oTim } = await moOChon()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("zq-0002")
  })

  it("D gõ tìm vẫn lọc theo CHỮ: 'liên' còn đúng hai trạng thái cùng tên; 'Kết' (tên giai đoạn) còn trạng thái của giai đoạn ấy; chữ không có ⇒ 'không tìm thấy'", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "liên" } })
    await waitFor(() => expect(giaTri()).toEqual(["zq-0001", "zq-0002"]))
    fireEvent.change(oTim, { target: { value: "Kết" } })
    await waitFor(() => expect(giaTri()).toEqual(["zq-0004"]))
    fireEvent.change(oTim, { target: { value: "zzz" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Khong tim thay trang thai nao.")).toBeInTheDocument()
  })

  it("E gõ tìm rồi ↓ Enter ⇒ chọn đúng trạng thái thứ hai TRONG DANH SÁCH ĐÃ LỌC ('zq-0002')", async () => {
    const { onChange, oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "liên" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(2))
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oTim, { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oTim, { key: "Enter" })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith("zq-0002")
  })

  it("F mã nội bộ KHÔNG chấm điểm: gõ đúng mã 'zq-0002' không làm trạng thái nào hiện (tìm theo chữ như trước khi `value` đổi thành mã)", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "zq-0002" } })
    await waitFor(() => expect(cacMuc()).toHaveLength(0))
    expect(screen.getByText("Khong tim thay trang thai nao.")).toBeInTheDocument()
  })

  it("H gõ tìm chỉ LỌC, giữ thứ tự cây: 'h' khớp cả bốn trạng thái — 'Hẹn gặp' (khớp mạnh hơn, đứng SAU hai 'Đã liên hệ' trong cây) vẫn đứng sau", async () => {
    // Đối chứng (ca không xanh rỗng): phép chấm điểm `filterByKeyword` (bộ lọc TRƯỚC lượt 7) chấm "Hẹn gặp" CAO hơn "Đã liên hệ"; nếu cmdk
    // còn xếp theo điểm thì "Hẹn gặp" (zq-0003) nhảy lên ĐẦU giai đoạn. Điểm đổi ⇒ ca này đỏ ở đây, không xanh rỗng.
    const diem = (chu: string) => filterByKeyword("id", "h", [chu])
    expect(diem("Hẹn gặp Tư vấn")).toBeGreaterThan(diem("Đã liên hệ Tư vấn"))
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "h" } })
    await waitFor(() => expect(oTim).toHaveValue("h"))
    await waitFor(() => expect(giaTri()).toEqual(["zq-0001", "zq-0002", "zq-0003", "zq-0004"]))
  })

  it("I gõ rồi xoá chữ tìm ⇒ danh sách ĐÚNG thứ tự cây (cmdk không tự trả DOM về thứ tự cũ khi chữ tìm rỗng)", async () => {
    const { oTim } = await moOChon()
    fireEvent.change(oTim, { target: { value: "h" } })
    await waitFor(() => expect(oTim).toHaveValue("h"))
    fireEvent.change(oTim, { target: { value: "" } })
    await waitFor(() => expect(oTim).toHaveValue(""))
    await waitFor(() => expect(giaTri()).toEqual(["zq-0001", "zq-0002", "zq-0003", "zq-0004"]))
  })
})
