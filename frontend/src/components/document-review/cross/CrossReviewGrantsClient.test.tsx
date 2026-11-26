/**
 * GĐ1b §6 — Admin quản lý quyền duyệt chéo: không phải Admin ⇒ máy chủ 403 ⇒ trang báo (không suy vai); cấp quyền
 * gửi đúng thân (hạn giờ Việt Nam +07:00, lý do); thu hồi cần lý do.
 * Q7 (owner 26-11): chọn cán bộ / đơn vị THEO TÊN từ danh sách máy chủ (không gõ mã); danh sách quyền hiện lý do thu hồi.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"

import { server } from "@/test/mocks/server"

import { API, renderWithClient } from "../test-helpers"
import { CrossReviewGrantsClient, vnLocalToIso } from "./CrossReviewGrantsClient"

const C = `${API}/api/admissions/cross-review`
const QUYEN = {
  id: 31,
  grantee_user_id: 9,
  unit_id: 3,
  allow_verify: true,
  allow_reject: false,
  granted_by_user_id: 1,
  granted_at: "2026-11-17T01:00:00Z",
  expires_at: "2026-11-24T10:00:00Z",
  reason: "đơn vị 3 thiếu người",
  revoked_at: null,
  revoked_by_user_id: null,
  is_active: true,
}

const NGUOI = [
  { id: 9, username: "canbo9", email: "cb9@example.invalid", full_name: "Cán Bộ Chín", role: "officer", status: "active" },
  { id: 12, username: "canbo12", email: "cb12@example.invalid", full_name: null, role: "officer", status: "active" },
]
const DON_VI = [
  { id: 3, name: "Khoa Giả Ba", type: "faculty", parent_id: null, is_active: true },
  { id: 4, name: "Khoa Giả Bốn", type: "faculty", parent_id: null, is_active: true },
]

let thanTao: unknown[] = []
let thanThuHoi: unknown[] = []
let timNguoi: string[] = []
beforeEach(() => {
  thanTao = []
  thanThuHoi = []
  timNguoi = []
  // Danh sách chọn theo tên (API có sẵn của màn quản trị) — mặc định cho MỌI ca của tệp.
  server.use(
    http.get(`${API}/api/admin/users`, ({ request }) => {
      const u = new URL(request.url)
      timNguoi.push(u.searchParams.get("search") ?? "")
      return HttpResponse.json({ total_count: NGUOI.length, users: NGUOI })
    }),
    http.get(`${API}/api/organization-units`, () => HttpResponse.json(DON_VI)),
  )
})
afterEach(() => server.resetHandlers())

describe("CrossReviewGrantsClient", () => {
  it("403 ⇒ 'Chỉ Admin quản lý quyền duyệt chéo'", async () => {
    server.use(http.get(`${C}/grants`, () => HttpResponse.json({ detail: "Forbidden" }, { status: 403 })))
    renderWithClient(<CrossReviewGrantsClient />)
    expect(await screen.findByTestId("quyen-cheo-loi")).toHaveTextContent("Chỉ Admin quản lý quyền duyệt chéo")
  })

  it("cấp quyền: chọn cán bộ / đơn vị THEO TÊN; thân đúng hợp đồng (mã máy chủ), hạn kèm +07:00", async () => {
    // Biến thể phá: còn ô gõ mã ⇒ không có ô chọn theo tên ⇒ ĐỎ.
    server.use(
      http.get(`${C}/grants`, () => HttpResponse.json([])),
      http.post(`${C}/grants`, async ({ request }) => {
        thanTao.push(await request.json())
        return HttpResponse.json(QUYEN, { status: 201 })
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    const nut = within(form).getByRole("button", { name: "Cấp quyền" })
    expect(nut).toBeDisabled()
    const chonNguoi = within(form).getByLabelText("Cán bộ được cấp")
    await waitFor(() => expect(within(chonNguoi).getByRole("option", { name: "Cán Bộ Chín (canbo9)" })).toBeInTheDocument())
    expect(within(chonNguoi).getByRole("option", { name: "canbo12" })).toBeInTheDocument()
    await u.selectOptions(chonNguoi, "9")
    const chonDonVi = within(form).getByLabelText("Đơn vị được duyệt chéo")
    await waitFor(() => expect(within(chonDonVi).getByRole("option", { name: "Khoa Giả Ba" })).toBeInTheDocument())
    await u.selectOptions(chonDonVi, "3")
    expect(within(form).queryByLabelText(/Mã người dùng/)).toBeNull()
    expect(within(form).queryByLabelText(/Mã đơn vị/)).toBeNull()
    fireEvent.change(within(form).getByLabelText(/Hết hạn/), { target: { value: "2026-11-24T17:00" } })
    await u.type(within(form).getByLabelText(/Lý do cấp/), "đơn vị 3 thiếu người")
    await u.click(nut)
    await waitFor(() => expect(thanTao).toHaveLength(1))
    expect(thanTao[0]).toEqual({
      grantee_user_id: 9,
      unit_id: 3,
      allow_verify: true,
      allow_reject: false,
      expires_at: "2026-11-24T17:00:00+07:00",
      reason: "đơn vị 3 thiếu người",
    })
  })

  it("thu hồi cần lý do; gửi {reason}", async () => {
    server.use(
      http.get(`${C}/grants`, () => HttpResponse.json([QUYEN])),
      http.post(`${C}/grants/31/revoke`, async ({ request }) => {
        thanThuHoi.push(await request.json())
        return HttpResponse.json({ ...QUYEN, revoked_at: "2026-11-18T01:00:00Z", revoked_by_user_id: 1, is_active: false })
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewGrantsClient />)
    await u.click(await screen.findByRole("button", { name: "Thu hồi quyền #31" }))
    const hop = await screen.findByRole("dialog")
    const nut = within(hop).getByRole("button", { name: "Thu hồi" })
    expect(nut).toBeDisabled()
    await u.type(within(hop).getByLabelText(/Lý do thu hồi/), "đủ người")
    await u.click(nut)
    await waitFor(() => expect(thanThuHoi).toEqual([{ reason: "đủ người" }]))
  })

  it("quyền hết hiệu lực (is_active = false, chưa thu hồi) ⇒ nhãn 'Hết hiệu lực', KHÔNG nút Thu hồi", async () => {
    server.use(http.get(`${C}/grants`, () => HttpResponse.json([{ ...QUYEN, is_active: false }])))
    renderWithClient(<CrossReviewGrantsClient />)
    const ds = await screen.findByTestId("danh-sach-quyen-cheo")
    expect(ds).toHaveTextContent("Hết hiệu lực")
    expect(screen.queryByRole("button", { name: "Thu hồi quyền #31" })).toBeNull()
  })

  it("ô tìm cán bộ ⇒ gửi `search` cho danh sách (chỉ tài khoản đang hoạt động do máy chủ lọc)", async () => {
    server.use(http.get(`${C}/grants`, () => HttpResponse.json([])))
    const u = userEvent.setup()
    renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    await u.type(within(form).getByLabelText("Tìm cán bộ theo tên hoặc tên đăng nhập"), "Chín")
    await waitFor(() => expect(timNguoi).toContain("Chín"))
  })

  it("danh sách quyền hiện lý do thu hồi (revoke_reason) khi có; không có ⇒ không dòng", async () => {
    server.use(
      http.get(`${C}/grants`, () =>
        HttpResponse.json([
          { ...QUYEN, id: 40, is_active: false, revoked_at: "2026-11-18T01:00:00Z", revoked_by_user_id: 1, revoke_reason: "đã đủ người" },
          { ...QUYEN, id: 41, revoke_reason: null },
        ]),
      ),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    const ds = await screen.findByTestId("danh-sach-quyen-cheo")
    expect(within(ds).getByTestId("ly-do-thu-hoi-40")).toHaveTextContent("lý do thu hồi: đã đủ người")
    expect(within(ds).queryByTestId("ly-do-thu-hoi-41")).toBeNull()
  })

  it("vnLocalToIso: chỉ nhận đúng dạng datetime-local", () => {
    expect(vnLocalToIso("2026-11-24T17:00")).toBe("2026-11-24T17:00:00+07:00")
    expect(vnLocalToIso("")).toBeNull()
    expect(vnLocalToIso("24/11/2026 17:00")).toBeNull()
  })
})
