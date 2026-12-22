/**
 * GĐ2-F1 — soạn bảng chỉ tiêu: ô TRỐNG gửi `null` (KHÔNG BAO GIỜ 0); 0 chỉ khi gõ rõ; giữ phiên bản lúc mở; lỗi 422 ⇒ câu
 * nêu nhóm + ngành. Dữ liệu giả.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"
import { QueryClientProvider } from "@tanstack/react-query"
import { toast } from "sonner"

import { API, renderWithClient } from "@/components/document-review/test-helpers"
import { server } from "@/test/mocks/server"
import type { DraftGroup } from "@/lib/quota-tables/draft"

import { QuotaTableEditor, type MemberOption } from "./QuotaTableEditor"

const P = `${API}/api/admission-config/quota-tables/2026`
const FP = "a".repeat(64)
const FP_MOI = "b".repeat(64)

const NHOM: DraftGroup[] = [
  {
    key: "nhom-7",
    code: "N1",
    name: "Nhóm thử",
    ceiling: "120",
    members: [
      { offering_academic_info_id: 11, label: "M1 — Ngành Một", quota: "" },
      { offering_academic_info_id: 12, label: "M2 — Ngành Hai", quota: "40" },
    ],
  },
]

const LUA_CHON: MemberOption[] = [
  { offering_academic_info_id: 13, label: "M3 — Ngành Ba", annual_admission_quota: null },
  { offering_academic_info_id: 14, label: "M4 — Ngành Bốn", annual_admission_quota: 25 },
]

const labelOf = (id: number) =>
  ({ 11: "M1 — Ngành Một", 12: "M2 — Ngành Hai", 13: "M3 — Ngành Ba", 14: "M4 — Ngành Bốn" })[id] ?? `Học vụ #${id}`

let than: Array<Record<string, unknown>> = []
function batPut(status = 200, body: Record<string, unknown> = {}) {
  than = []
  server.use(
    http.put(P, async ({ request }) => {
      than.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json(
        status === 200
          ? { academic_year: 2026, status: "draft", version: 4, locked_by_user_id: null, locked_at: null, available_actions: ["edit", "lock"], groups: [] }
          : body,
        { status },
      )
    }),
  )
}

function ve(over: Partial<Parameters<typeof QuotaTableEditor>[0]> = {}) {
  const onSaved = vi.fn()
  renderWithClient(
    <QuotaTableEditor
      year={2026}
      version={3}
      quotaFingerprint={FP}
      initialGroups={NHOM}
      options={LUA_CHON}
      labelOf={labelOf}
      onCancel={vi.fn()}
      onSaved={onSaved}
      {...over}
    />,
  )
  return { onSaved }
}

const thanhVien = (t: Record<string, unknown>) =>
  (t.groups as Array<{ members: Array<{ offering_academic_info_id: number; annual_admission_quota: unknown }> }>)[0].members

// jsdom không có `scrollIntoView`: hàm giả ghi lại phần tử được cuộn tới (`mock.contexts`).
let cuon = vi.fn()
beforeEach(() => {
  cuon = vi.fn()
  Element.prototype.scrollIntoView = cuon
})
afterEach(() => server.resetHandlers())

describe("QuotaTableEditor — trống ≠ 0", () => {
  it("ô chỉ tiêu đang trống, lưu nguyên ⇒ gửi null (không 0); ô có số giữ số; đúng phiên bản", async () => {
    batPut()
    const u = userEvent.setup()
    const { onSaved } = ve()
    expect(screen.getByTestId("o-trong-11")).toHaveTextContent("Trống — chưa nhập")
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(than[0].version).toBe(3)
    expect(than[0].quota_fingerprint).toBe(FP)
    expect(thanhVien(than[0])).toEqual([
      { offering_academic_info_id: 11, annual_admission_quota: null },
      { offering_academic_info_id: 12, annual_admission_quota: 40 },
    ])
  })

  it("xoá hết số trong ô ⇒ null; gõ rõ 0 ⇒ 0", async () => {
    batPut()
    const u = userEvent.setup()
    ve()
    await u.clear(screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai"))
    await u.type(screen.getByLabelText("Chỉ tiêu năm — M1 — Ngành Một"), "0")
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(thanhVien(than[0])).toEqual([
      { offering_academic_info_id: 11, annual_admission_quota: 0 },
      { offering_academic_info_id: 12, annual_admission_quota: null },
    ])
  })

  it("nhóm mới chưa nhập trần ⇒ trần null (không 0)", async () => {
    batPut()
    const u = userEvent.setup()
    ve({ initialGroups: [], version: 0 })
    await u.click(screen.getByRole("button", { name: /Thêm nhóm ngành/ }))
    await u.type(screen.getByLabelText("Mã nhóm"), "N9")
    await u.type(screen.getByLabelText("Tên nhóm"), "Nhóm mới")
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      version: 0,
      quota_fingerprint: FP,
      groups: [{ code: "N9", name: "Nhóm mới", ceiling: null, members: [] }],
    })
  })

  it("thêm ngành chưa có chỉ tiêu năm ⇒ ô trống ⇒ null; ngành đã có chỉ tiêu ⇒ điền đúng số máy chủ", async () => {
    batPut()
    const u = userEvent.setup()
    ve()
    const chon = screen.getByLabelText("Thêm ngành vào nhóm")
    await u.selectOptions(chon, "13")
    await u.selectOptions(screen.getByLabelText("Thêm ngành vào nhóm"), "14")
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(thanhVien(than[0]).slice(2)).toEqual([
      { offering_academic_info_id: 13, annual_admission_quota: null },
      { offering_academic_info_id: 14, annual_admission_quota: 25 },
    ])
  })
})

describe("QuotaTableEditor — lỗi máy chủ", () => {
  it("422 ô chỉ tiêu trống ⇒ câu nêu nhóm + ngành, không gọi onSaved", async () => {
    batPut(422, {
      error_code: "VALIDATION_ERROR",
      errors: [{ loc: ["body", "groups", 0, "members", 0, "annual_admission_quota"], msg: "Input should be a valid integer" }],
    })
    const u = userEvent.setup()
    const { onSaved } = ve()
    await u.click(screen.getByTestId("luu-bang"))
    const loi = await screen.findByRole("alert")
    expect(loi).toHaveTextContent(/Nhóm N1 — M1 — Ngành Một: chỉ tiêu năm còn trống/)
    expect(onSaved).not.toHaveBeenCalled()
  })

  it("bảng được làm mới sau lỗi (phiên bản mới) ⇒ bấm Lưu lần nữa VẪN gửi phiên bản lúc mở (không đè bản chưa xem)", async () => {
    batPut(409, { reason_code: "quota_table_stale", error_code: "QUOTA_TABLE_STALE", current_version: 5, detail: "x" })
    const u = userEvent.setup()
    const props = {
      year: 2026, initialGroups: NHOM, options: LUA_CHON, labelOf, onCancel: vi.fn(), onSaved: vi.fn(),
    }
    const { queryClient, rerender } = renderWithClient(<QuotaTableEditor version={3} quotaFingerprint={FP} {...props} />)
    await u.click(screen.getByTestId("luu-bang"))
    await screen.findByRole("alert")
    rerender(
      <QueryClientProvider client={queryClient}>
        <QuotaTableEditor version={5} quotaFingerprint={FP} {...props} />
      </QueryClientProvider>,
    )
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than.map((t) => t.version)).toEqual([3, 3])
  })

  it("GĐ2-F1: dấu chỉ tiêu mới sau khi bảng làm mới ⇒ Lưu lần nữa VẪN gửi DẤU LÚC MỞ (không đè chỉ tiêu sửa ở trang khác)", async () => {
    batPut(409, { reason_code: "quota_table_stale", error_code: "QUOTA_TABLE_STALE", current_version: 3, detail: "x" })
    const u = userEvent.setup()
    const props = {
      year: 2026, version: 3, initialGroups: NHOM, options: LUA_CHON, labelOf, onCancel: vi.fn(), onSaved: vi.fn(),
    }
    const { queryClient, rerender } = renderWithClient(<QuotaTableEditor quotaFingerprint={FP} {...props} />)
    await u.click(screen.getByTestId("luu-bang"))
    await screen.findByRole("alert")
    rerender(
      <QueryClientProvider client={queryClient}>
        <QuotaTableEditor quotaFingerprint={FP_MOI} {...props} />
      </QueryClientProvider>,
    )
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than.map((t) => t.quota_fingerprint)).toEqual([FP, FP])
  })

  it("Codex lượt 3: danh sách thêm ngành + chỉ tiêu điền sẵn CHỐT lúc mở cùng dấu — bảng làm mới (số mới) không đổi số điền sẵn", async () => {
    batPut()
    const u = userEvent.setup()
    const props = {
      year: 2026, version: 3, quotaFingerprint: FP, initialGroups: NHOM, labelOf, onCancel: vi.fn(), onSaved: vi.fn(),
    }
    const { queryClient, rerender } = renderWithClient(<QuotaTableEditor options={LUA_CHON} {...props} />)
    rerender(
      <QueryClientProvider client={queryClient}>
        <QuotaTableEditor
          options={[{ offering_academic_info_id: 14, label: "M4 — Ngành Bốn", annual_admission_quota: 99 }]}
          {...props}
        />
      </QueryClientProvider>,
    )
    await u.selectOptions(screen.getByLabelText("Thêm ngành vào nhóm"), "14")
    expect(screen.getByLabelText("Chỉ tiêu năm — M4 — Ngành Bốn")).toHaveValue(25)
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0].quota_fingerprint).toBe(FP)
  })

  it("409 quota_table_stale ⇒ câu tải lại, giữ bản nháp", async () => {
    batPut(409, { reason_code: "quota_table_stale", error_code: "QUOTA_TABLE_STALE", current_version: 5, detail: "x" })
    const u = userEvent.setup()
    ve()
    await u.click(screen.getByTestId("luu-bang"))
    const loi = await screen.findByRole("alert")
    expect(loi).toHaveTextContent(/sửa ở nơi khác/)
    expect(screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai")).toHaveValue(40)
  })
})

const BA_NHOM: DraftGroup[] = [0, 1, 2].map((i) => ({
  key: `nhom-${i}`,
  code: `N${i}`,
  name: `Nhóm ${i}`,
  ceiling: "10",
  members: [{ offering_academic_info_id: 11 + i, label: labelOf(11 + i), quota: "5" }],
}))

/** PUT treo tới khi gọi `tha()` rồi mới trả lỗi. */
function batPutTreo(status: number, body: Record<string, unknown>) {
  than = []
  let tha: () => void = () => undefined
  const cho = new Promise<void>((resolve) => {
    tha = resolve
  })
  server.use(
    http.put(P, async ({ request }) => {
      than.push((await request.json()) as Record<string, unknown>)
      await cho
      return HttpResponse.json(body, { status })
    }),
  )
  return { tha: () => tha() }
}

const loi422 = (...locs: unknown[][]) => ({
  error_code: "VALIDATION_ERROR",
  errors: locs.map((loc) => ({ loc, msg: "x" })),
})

const nhom = (i: number) => within(screen.getByTestId(`soan-nhom-${i}`))
const oBiDanhDau = () => Array.from(document.querySelectorAll('[aria-invalid="true"]'))

async function luu(over: Parameters<typeof ve>[0] = {}) {
  const u = userEvent.setup()
  ve(over)
  await u.click(screen.getByTestId("luu-bang"))
  return u
}

describe("QuotaTableEditor — báo lỗi lưu", () => {
  it("khung lỗi: role alert, viền + nền lỗi, biểu tượng, nguyên văn câu, đứng trước hàng nút", async () => {
    batPut(403, { detail: "x" })
    await luu()
    const khung = await screen.findByRole("alert")
    expect(khung.textContent).toBe("Chỉ Admin được sửa, khoá hoặc mở khoá bảng chỉ tiêu năm.")
    expect(khung).toHaveClass("border-destructive", "bg-destructive/10")
    expect(khung.querySelector("svg")).not.toBeNull()
    const huy = screen.getByRole("button", { name: "Huỷ" })
    expect(khung.compareDocumentPosition(huy) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it("thông báo nổi: tiêu đề trung tính theo năm, chỉ về khung đỏ", async () => {
    const noi = vi.spyOn(toast, "error")
    batPut(500, {})
    await luu()
    await screen.findByRole("alert")
    expect(noi).toHaveBeenCalledTimes(1)
    expect(noi).toHaveBeenCalledWith("Có lỗi khi lưu bảng chỉ tiêu năm 2026", {
      description: "Xem khung đỏ phía trên nút Lưu.",
    })
    noi.mockRestore()
  })

  it("422 ⇒ đánh dấu mọi ô sai; con trỏ vào ô đầu tiên TRÊN MÀN HÌNH, không theo thứ tự máy chủ", async () => {
    batPut(
      422,
      loi422(
        ["body", "groups", 0, "members", 1, "annual_admission_quota"],
        ["body", "groups", 0, "ceiling"],
        ["body", "groups", 0, "name"],
        ["body", "groups", 0, "code"],
      ),
    )
    await luu()
    const khung = await screen.findByRole("alert")
    const ma = screen.getByLabelText("Mã nhóm")
    const sai = [
      ma,
      screen.getByLabelText("Tên nhóm"),
      screen.getByLabelText("Trần chỉ tiêu nhóm"),
      screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai"),
    ]
    expect(oBiDanhDau()).toEqual(sai)
    for (const o of sai) {
      expect(o).toHaveAttribute("aria-describedby", khung.id)
      expect(o).toHaveClass("border-destructive")
    }
    await waitFor(() => expect(ma).toHaveFocus())
    expect(cuon).toHaveBeenCalledWith({ block: "center" })
    expect(cuon.mock.contexts).toEqual([ma])
  })

  it("400 quota_table_duplicate ⇒ ô mã của các nhóm trùng + ô chỉ tiêu của ngành nằm hai chỗ", async () => {
    batPut(400, {
      reason_code: "quota_table_duplicate",
      duplicate_group_codes: ["N0"],
      duplicate_offering_academic_info_ids: [13],
    })
    await luu({
      initialGroups: [
        BA_NHOM[0],
        { ...BA_NHOM[1], code: " N0 " },
        BA_NHOM[2],
        { ...BA_NHOM[2], key: "nhom-3", code: "N3" },
      ],
    })
    await screen.findByRole("alert")
    expect(oBiDanhDau()).toEqual([
      nhom(0).getByLabelText("Mã nhóm"),
      nhom(1).getByLabelText("Mã nhóm"),
      nhom(2).getByLabelText("Chỉ tiêu năm — M3 — Ngành Ba"),
      nhom(3).getByLabelText("Chỉ tiêu năm — M3 — Ngành Ba"),
    ])
  })

  it("400 quota_table_bad_member ⇒ đúng ô chỉ tiêu của ngành ấy", async () => {
    batPut(400, { reason_code: "quota_table_bad_member", offering_academic_info_ids: [12] })
    await luu()
    await screen.findByRole("alert")
    const o = screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai")
    expect(oBiDanhDau()).toEqual([o])
    await waitFor(() => expect(o).toHaveFocus())
  })

  it("đang chờ máy chủ ⇒ khoá mọi ô + nút (không nhập thêm phần sẽ mất khi lưu xong); lỗi về ⇒ mở lại, bản nháp nguyên vẹn, con trỏ vào ô sai", async () => {
    const { tha } = batPutTreo(422, loi422(["body", "groups", 1, "members", 0, "annual_admission_quota"]))
    const u = await luu({ initialGroups: BA_NHOM })
    await waitFor(() => expect(than).toHaveLength(1))
    const soan = within(screen.getByTestId("bang-chi-tieu-soan"))
    const dieuKhien = () =>
      ["textbox", "spinbutton", "combobox", "button"].flatMap((vai) => soan.getAllByRole(vai))
    await waitFor(() => expect(nhom(0).getByLabelText("Mã nhóm")).toBeDisabled())
    for (const o of dieuKhien()) expect(o).toBeDisabled()
    await u.type(nhom(0).getByLabelText("Mã nhóm"), "X")
    await u.click(screen.getByRole("button", { name: "Xoá nhóm N0" }))
    tha()
    await screen.findByRole("alert")
    await waitFor(() => expect(nhom(0).getByLabelText("Mã nhóm")).toBeEnabled())
    for (const o of dieuKhien()) expect(o).toBeEnabled()
    expect(nhom(0).getByLabelText("Mã nhóm")).toHaveValue("N0")
    const sai = screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai")
    expect(oBiDanhDau()).toEqual([sai])
    await waitFor(() => expect(sai).toHaveFocus())
  })

  it("sau khi báo lỗi, xoá nhóm phía trên ⇒ dấu vẫn đúng ô của nhóm đã sai (không theo chỉ số), không cuộn lại; xoá nhóm sai ⇒ hết dấu", async () => {
    batPut(422, loi422(["body", "groups", 1, "members", 0, "annual_admission_quota"]))
    const u = await luu({ initialGroups: BA_NHOM })
    await screen.findByRole("alert")
    await u.click(screen.getByRole("button", { name: "Xoá nhóm N0" }))
    expect(oBiDanhDau()).toEqual([screen.getByLabelText("Chỉ tiêu năm — M2 — Ngành Hai")])
    await u.click(screen.getByRole("button", { name: "Xoá nhóm N1" }))
    expect(oBiDanhDau()).toEqual([])
    expect(cuon).toHaveBeenCalledTimes(1)
  })

  it("sửa ô nào gỡ dấu ô đó; ô khác giữ dấu, không cuộn lại", async () => {
    batPut(
      422,
      loi422(["body", "groups", 0, "ceiling"], ["body", "groups", 0, "members", 0, "annual_admission_quota"]),
    )
    const u = await luu()
    await screen.findByRole("alert")
    const tran = screen.getByLabelText("Trần chỉ tiêu nhóm")
    await waitFor(() => expect(tran).toHaveFocus())
    const chiTieu = screen.getByLabelText("Chỉ tiêu năm — M1 — Ngành Một")
    await u.type(chiTieu, "3")
    expect(chiTieu).not.toHaveAttribute("aria-invalid")
    expect(chiTieu).not.toHaveAttribute("aria-describedby")
    expect(oBiDanhDau()).toEqual([tran])
    expect(chiTieu).toHaveFocus()
    expect(cuon).toHaveBeenCalledTimes(1)
  })

  it("bấm Lưu lại ⇒ xoá hết dấu + khung lỗi cũ trước khi có trả lời mới", async () => {
    batPut(422, loi422(["body", "groups", 0, "ceiling"]))
    const u = await luu()
    await screen.findByRole("alert")
    const { tha } = batPutTreo(422, loi422(["body", "groups", 0, "name"]))
    await u.click(screen.getByTestId("luu-bang"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(oBiDanhDau()).toEqual([])
    tha()
    await screen.findByRole("alert")
    expect(oBiDanhDau()).toEqual([screen.getByLabelText("Tên nhóm")])
  })

  it.each([
    ["409", () => batPut(409, { reason_code: "quota_table_stale", current_version: 5 })],
    ["mất kết nối", () => server.use(http.put(P, () => HttpResponse.error()))],
  ])("%s ⇒ không ô nào bị đánh dấu, cuộn tới khung lỗi, không chuyển con trỏ vào ô", async (_ten, dung) => {
    dung()
    await luu()
    const khung = await screen.findByRole("alert")
    expect(oBiDanhDau()).toEqual([])
    await waitFor(() => expect(cuon.mock.contexts).toEqual([khung]))
    expect(document.activeElement).not.toBeInstanceOf(HTMLInputElement)
  })

  it("loc lạ / thiếu ⇒ không vỡ, vẫn có câu lỗi, không đánh dấu", async () => {
    batPut(422, {
      errors: [
        null,
        { msg: "x" },
        { loc: ["body", "groups", "x"] },
        { loc: ["body", "groups", 9, "ceiling"] },
        { loc: ["body", "groups", 0, "members", 7, "annual_admission_quota"] },
      ],
    })
    await luu()
    const khung = await screen.findByRole("alert")
    expect(khung).toHaveTextContent(/Chưa lưu được/)
    expect(oBiDanhDau()).toEqual([])
  })
})
