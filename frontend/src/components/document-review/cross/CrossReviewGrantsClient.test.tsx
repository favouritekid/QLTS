/**
 * GĐ1b §6 — Admin quản lý quyền duyệt chéo: không phải Admin ⇒ máy chủ 403 ⇒ trang báo (không suy vai); cấp quyền
 * gửi đúng thân (hạn giờ Việt Nam +07:00, lý do); thu hồi cần lý do.
 * Q7 (owner 26-11): chọn cán bộ / đơn vị THEO TÊN từ danh sách máy chủ (không gõ mã); danh sách quyền hiện lý do thu hồi.
 * R12 (owner 26-11): 10 câu của màn cấp quyền — khoá NGUYÊN VĂN bằng chuỗi viết tay (không so hằng với chính nó).
 * R14 (owner 26-11, khuôn S3/S7): danh sách quyền hiện họ tên người được cấp + tên đơn vị; trống ⇒ "Người dùng #id" / "Đơn vị #id".
 * Biến thể phá dự kiến (R14): `grantee_full_name ?? "Người dùng #id"` thay `userRef` ⇒ tên rỗng / khoảng trắng hiện ô trống ⇒ ĐỎ.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"

import { organizationKeys } from "@/hooks/useOrganization"
import { server } from "@/test/mocks/server"

import { API, renderWithClient } from "../test-helpers"
import { CrossReviewGrantsClient, GRANT_PICKER_TEXT, granteeOptionLabel, vnLocalToIso } from "./CrossReviewGrantsClient"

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

// Cây đơn vị cho các ca "danh sách đổi sau khi đã chọn": gốc 12 + con 14.
const PHONG_14 = { id: 14, name: "Phòng Tuyển sinh Giả", type: "department", parent_id: 12, is_active: true, children: [] }
const NHAN_PHONG_14 = "Trường Giả › Phòng Tuyển sinh Giả"
function cayGoc12(con: unknown[]) {
  return [{ id: 12, name: "Trường Giả", type: "school", parent_id: null, is_active: true, children: con }]
}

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

  // Máy chủ chỉ trả đơn vị GỐC ở mảng ngoài, đơn vị con nằm trong `children`; quyền khớp ĐÚNG mã đơn vị.
  // Biến thể phá: ô chọn dựng lại từ mảng gốc (không phẳng hoá cây) ⇒ không có lựa chọn cho đơn vị 14 ⇒ ĐỎ;
  // bỏ lọc `is_active` ⇒ đơn vị 15 xuất hiện ⇒ ĐỎ.
  it("cấp quyền cho ĐƠN VỊ CON: cây gốc 12 + con 14 ⇒ ô chọn có lựa chọn cho 14; chọn 14 rồi cấp ⇒ thân POST có unit_id 14", async () => {
    server.use(
      http.get(`${API}/api/organization-units`, () =>
        HttpResponse.json([
          {
            id: 12,
            name: "Trường Giả",
            type: "school",
            parent_id: null,
            is_active: true,
            children: [
              { id: 14, name: "Phòng Tuyển sinh Giả", type: "department", parent_id: 12, is_active: true, children: [] },
              { id: 15, name: "Phòng Đã Ngừng", type: "department", parent_id: 12, is_active: false, children: [] },
            ],
          },
        ]),
      ),
      http.get(`${C}/grants`, () => HttpResponse.json([])),
      http.post(`${C}/grants`, async ({ request }) => {
        thanTao.push(await request.json())
        return HttpResponse.json({ ...QUYEN, unit_id: 14 }, { status: 201 })
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    const chonNguoi = within(form).getByLabelText("Cán bộ được cấp")
    await waitFor(() => expect(within(chonNguoi).getByRole("option", { name: "Cán Bộ Chín (canbo9)" })).toBeInTheDocument())
    await u.selectOptions(chonNguoi, "9")
    const chonDonVi = within(form).getByLabelText("Đơn vị được duyệt chéo")
    // gốc giữ nhãn là tên; con có nhãn là đường đi từ gốc
    await waitFor(() => expect(within(chonDonVi).getByRole("option", { name: "Trường Giả › Phòng Tuyển sinh Giả" })).toBeInTheDocument())
    expect(within(chonDonVi).getByRole("option", { name: "Trường Giả" })).toHaveAttribute("value", "12")
    // đơn vị ngừng hoạt động không chọn được
    expect(within(chonDonVi).queryByRole("option", { name: /Phòng Đã Ngừng/ })).toBeNull()
    await u.selectOptions(chonDonVi, "14")
    expect(chonDonVi).toHaveValue("14")
    fireEvent.change(within(form).getByLabelText(/Hết hạn/), { target: { value: "2026-12-24T17:00" } })
    await u.type(within(form).getByLabelText(/Lý do cấp/), "đơn vị 14 cần người duyệt")
    await u.click(within(form).getByRole("button", { name: "Cấp quyền" }))
    await waitFor(() => expect(thanTao).toHaveLength(1))
    expect(thanTao[0]).toEqual({
      grantee_user_id: 9,
      unit_id: 14,
      allow_verify: true,
      allow_reject: false,
      expires_at: "2026-12-24T17:00:00+07:00",
      reason: "đơn vị 14 cần người duyệt",
    })
  })

  // Máy chủ chỉ kiểm đơn vị TỒN TẠI, không kiểm `is_active` ⇒ giao diện không được gửi mã đã mất khỏi danh sách đang hiện.
  // Một ca chỉ đổi MỘT thứ: danh sách đơn vị do máy chủ trả (sau khi mọi ô khác đã đủ và nút đã mở).
  // Biến thể phá: `unitId` chỉ kiểm chuỗi là số dương (không kiểm mã còn trong `unitOptions`) ⇒ nút vẫn mở ⇒ ĐỎ ở `toBeDisabled`.
  it.each<[string, unknown[]]>([
    ["đơn vị 14 vắng khỏi cây", []],
    ["đơn vị 14 còn trong cây nhưng is_active = false", [{ ...PHONG_14, is_active: false }]],
  ])("danh sách đơn vị đổi SAU khi đã chọn (%s) ⇒ ô về trống, nút Cấp khoá, KHÔNG gửi POST", async (_ten, conSau) => {
    let cay = cayGoc12([PHONG_14])
    server.use(
      http.get(`${API}/api/organization-units`, () => HttpResponse.json(cay)),
      http.get(`${C}/grants`, () => HttpResponse.json([])),
      http.post(`${C}/grants`, async ({ request }) => {
        thanTao.push(await request.json())
        return HttpResponse.json({ ...QUYEN, unit_id: 14 }, { status: 201 })
      }),
    )
    const u = userEvent.setup()
    const { queryClient } = renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    const chonNguoi = within(form).getByLabelText("Cán bộ được cấp")
    await waitFor(() => expect(within(chonNguoi).getByRole("option", { name: "Cán Bộ Chín (canbo9)" })).toBeInTheDocument())
    await u.selectOptions(chonNguoi, "9")
    const chonDonVi = within(form).getByLabelText("Đơn vị được duyệt chéo")
    await waitFor(() => expect(within(chonDonVi).getByRole("option", { name: NHAN_PHONG_14 })).toBeInTheDocument())
    await u.selectOptions(chonDonVi, "14")
    fireEvent.change(within(form).getByLabelText(/Hết hạn/), { target: { value: "2026-12-24T17:00" } })
    await u.type(within(form).getByLabelText(/Lý do cấp/), "đơn vị 14 cần người duyệt")
    // Điều kiện của ca: TRƯỚC khi danh sách đổi, mọi ô đủ ⇒ nút mở và ô đang hiện đơn vị 14.
    const nut = within(form).getByRole("button", { name: "Cấp quyền" })
    await waitFor(() => expect(nut).toBeEnabled())
    expect(chonDonVi).toHaveValue("14")

    cay = cayGoc12(conSau)
    await queryClient.invalidateQueries({ queryKey: organizationKeys.lists() })
    await waitFor(() => expect(within(chonDonVi).queryByRole("option", { name: NHAN_PHONG_14 })).toBeNull())
    // Danh sách đã tải lại THẬT (đơn vị gốc vẫn còn) chứ không phải đang trống vì tải.
    expect(within(chonDonVi).getByRole("option", { name: "Trường Giả" })).toHaveAttribute("value", "12")
    expect(chonDonVi).toHaveValue("")
    expect(nut).toBeDisabled()
    fireEvent.click(nut)
    await new Promise((xong) => setTimeout(xong, 100))
    expect(thanTao).toEqual([])
  })

  // Khuôn anh em của ca trên cho ô cán bộ: danh sách cán bộ đổi theo ô tìm kiếm; cán bộ đã chọn không còn trong kết quả mới.
  // Biến thể phá: `granteeId` chỉ kiểm chuỗi là số dương (không kiểm mã còn trong `userOptions`) ⇒ nút vẫn mở ⇒ ĐỎ ở `toBeDisabled`.
  it("ô tìm cán bộ đổi SAU khi đã chọn: kết quả mới không còn cán bộ đã chọn ⇒ ô về trống, nút Cấp khoá, KHÔNG gửi POST", async () => {
    server.use(
      http.get(`${API}/api/admin/users`, ({ request }) => {
        const tim = new URL(request.url).searchParams.get("search") ?? ""
        timNguoi.push(tim)
        const ketQua = tim === "canbo12" ? [NGUOI[1]] : NGUOI
        return HttpResponse.json({ total_count: ketQua.length, users: ketQua })
      }),
      http.get(`${C}/grants`, () => HttpResponse.json([])),
      http.post(`${C}/grants`, async ({ request }) => {
        thanTao.push(await request.json())
        return HttpResponse.json({ ...QUYEN, grantee_user_id: 9 }, { status: 201 })
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    const chonNguoi = within(form).getByLabelText("Cán bộ được cấp")
    await waitFor(() => expect(within(chonNguoi).getByRole("option", { name: "Cán Bộ Chín (canbo9)" })).toBeInTheDocument())
    await u.selectOptions(chonNguoi, "9")
    const chonDonVi = within(form).getByLabelText("Đơn vị được duyệt chéo")
    await waitFor(() => expect(within(chonDonVi).getByRole("option", { name: "Khoa Giả Ba" })).toBeInTheDocument())
    await u.selectOptions(chonDonVi, "3")
    fireEvent.change(within(form).getByLabelText(/Hết hạn/), { target: { value: "2026-12-24T17:00" } })
    await u.type(within(form).getByLabelText(/Lý do cấp/), "đơn vị 3 thiếu người")
    // Điều kiện của ca: TRƯỚC khi gõ tìm, mọi ô đủ ⇒ nút mở và ô đang hiện cán bộ 9.
    const nut = within(form).getByRole("button", { name: "Cấp quyền" })
    await waitFor(() => expect(nut).toBeEnabled())
    expect(chonNguoi).toHaveValue("9")

    await u.type(within(form).getByLabelText("Tìm cán bộ theo tên hoặc tên đăng nhập"), "canbo12")
    // Chỉ khi kết quả của lần tìm mới ĐÃ về: cả ba điều kiện cùng đúng (trước khi tìm còn cán bộ 9; đang tải thì không có cán bộ 12).
    await waitFor(
      () => {
        expect(timNguoi).toContain("canbo12")
        expect(within(chonNguoi).queryByRole("option", { name: "Cán Bộ Chín (canbo9)" })).toBeNull()
        expect(within(chonNguoi).getByRole("option", { name: "canbo12" })).toBeInTheDocument()
      },
      { timeout: 3000 },
    )
    expect(chonNguoi).toHaveValue("")
    expect(nut).toBeDisabled()
    fireEvent.click(nut)
    await new Promise((xong) => setTimeout(xong, 100))
    expect(thanTao).toEqual([])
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

  it("R12: 10 câu màn cấp quyền đúng nguyên văn owner duyệt 26-11", () => {
    expect(GRANT_PICKER_TEXT).toEqual({
      granteeLabel: "Cán bộ được cấp",
      granteeSearchLabel: "Tìm cán bộ theo tên hoặc tên đăng nhập",
      granteePlaceholder: "Chọn cán bộ",
      granteeEmpty: "Không tìm thấy cán bộ nào",
      unitLabel: "Đơn vị được duyệt chéo",
      unitPlaceholder: "Chọn đơn vị",
      loading: "Đang tải…",
      listError: "Không tải được danh sách — tải lại trang rồi thử lại.",
      revokeReasonPrefix: "lý do thu hồi:",
    })
    expect(granteeOptionLabel({ full_name: "Cán Bộ Chín", username: "canbo9" })).toBe("Cán Bộ Chín (canbo9)")
    expect(granteeOptionLabel({ full_name: "  ", username: "canbo12" })).toBe("canbo12")
    expect(granteeOptionLabel({ full_name: null, username: "canbo12" })).toBe("canbo12")
  })

  it("R12: câu hiện trên màn (nhãn, chỗ chọn, danh sách rỗng) đúng nguyên văn", async () => {
    server.use(
      http.get(`${C}/grants`, () => HttpResponse.json([])),
      http.get(`${API}/api/admin/users`, () => HttpResponse.json({ total_count: 0, users: [] })),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    const form = await screen.findByTestId("cap-quyen-cheo")
    expect(within(form).getByLabelText("Tìm cán bộ theo tên hoặc tên đăng nhập")).toBeInTheDocument()
    const chonNguoi = within(form).getByLabelText("Cán bộ được cấp")
    await waitFor(() => expect(within(chonNguoi).getByRole("option", { name: "Không tìm thấy cán bộ nào" })).toBeInTheDocument())
    const chonDonVi = within(form).getByLabelText("Đơn vị được duyệt chéo")
    await waitFor(() => expect(within(chonDonVi).getByRole("option", { name: "Chọn đơn vị" })).toBeInTheDocument())
  })

  it("R14: danh sách quyền hiện họ tên người được cấp + tên đơn vị (đơn vị ngừng hoạt động vẫn là tên, không nhãn)", async () => {
    server.use(
      http.get(`${C}/grants`, () =>
        HttpResponse.json([{ ...QUYEN, grantee_full_name: "Cán Bộ Chín", unit_name: "Khoa Đã Ngừng", granted_by_full_name: "Quản Trị" }]),
      ),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    const ai = await screen.findByTestId("quyen-cheo-ai-31")
    expect(ai.textContent).toBe("Cán Bộ Chín · Khoa Đã Ngừng")
  })

  it.each<[string, Record<string, unknown>]>([
    ["null", { grantee_full_name: null, unit_name: null }],
    ["vắng khoá (máy chủ cũ)", {}],
    ["chuỗi rỗng / khoảng trắng", { grantee_full_name: "   ", unit_name: "" }],
  ])("R14: tên %s ⇒ 'Người dùng #id · Đơn vị #id'", async (_ten, over) => {
    server.use(http.get(`${C}/grants`, () => HttpResponse.json([{ ...QUYEN, ...over }])))
    renderWithClient(<CrossReviewGrantsClient />)
    const ai = await screen.findByTestId("quyen-cheo-ai-31")
    expect(ai.textContent).toBe("Người dùng #9 · Đơn vị #3")
  })

  // Mục 48 (R120, câu kế hoạch §4.3) — "ai cấp, ai thu hồi". Người cấp / người được cấp / người thu hồi KHÁC id, KHÁC tên.
  // Biến thể phá: "Cấp bởi" lấy nhầm tên / id người được cấp ⇒ ĐỎ; bỏ vế "Thu hồi bởi" ⇒ ĐỎ.
  it("mục 48: 'Cấp bởi {người cấp} lúc …' — đúng người CẤP, không phải người được cấp", async () => {
    server.use(
      http.get(`${C}/grants`, () =>
        HttpResponse.json([{ ...QUYEN, grantee_full_name: "Cán Bộ Chín", granted_by_user_id: 1, granted_by_full_name: "Quản Trị Giả" }]),
      ),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    const dong = await screen.findByTestId("quyen-cheo-cap-31")
    expect(dong).toHaveTextContent(/^Cấp bởi Quản Trị Giả lúc .+ · hết hạn .+ · lý do: đơn vị 3 thiếu người$/)
    expect(dong).not.toHaveTextContent("Cán Bộ Chín")
    expect(screen.queryByTestId("quyen-cheo-thu-hoi-31")).toBeNull()
  })

  it.each<[string, Record<string, unknown>]>([
    ["null", { granted_by_full_name: null }],
    ["vắng khoá (máy chủ cũ)", {}],
    ["khoảng trắng", { granted_by_full_name: "  " }],
  ])("mục 48: tên người cấp %s ⇒ 'Cấp bởi Người dùng #<id người cấp>'", async (_ten, over) => {
    server.use(http.get(`${C}/grants`, () => HttpResponse.json([{ ...QUYEN, grantee_full_name: "Cán Bộ Chín", ...over }])))
    renderWithClient(<CrossReviewGrantsClient />)
    const dong = await screen.findByTestId("quyen-cheo-cap-31")
    expect(dong).toHaveTextContent("Cấp bởi Người dùng #1 lúc")
    expect(dong).not.toHaveTextContent("#9")
  })

  it("mục 48: đã thu hồi ⇒ '· Thu hồi bởi {người thu hồi} lúc … · lý do thu hồi: …'", async () => {
    server.use(
      http.get(`${C}/grants`, () =>
        HttpResponse.json([
          {
            ...QUYEN,
            id: 40,
            is_active: false,
            granted_by_full_name: "Quản Trị Giả",
            revoked_at: "2026-11-18T01:00:00Z",
            revoked_by_user_id: 2,
            revoked_by_full_name: "Người Thu Hồi Giả",
            revoke_reason: "đã đủ người",
          },
        ]),
      ),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    const thuHoi = await screen.findByTestId("quyen-cheo-thu-hoi-40")
    expect(thuHoi.textContent).toMatch(/^ · Thu hồi bởi Người Thu Hồi Giả lúc .+$/)
    expect(screen.getByTestId("quyen-cheo-cap-40")).toHaveTextContent(
      /Cấp bởi Quản Trị Giả lúc .+ · Thu hồi bởi Người Thu Hồi Giả lúc .+ · lý do thu hồi: đã đủ người$/,
    )
  })

  it("mục 48: đã thu hồi mà tên người thu hồi trống ⇒ 'Thu hồi bởi Người dùng #<id người thu hồi>'", async () => {
    server.use(
      http.get(`${C}/grants`, () =>
        HttpResponse.json([
          { ...QUYEN, id: 40, is_active: false, revoked_at: "2026-11-18T01:00:00Z", revoked_by_user_id: 2, revoked_by_full_name: null },
        ]),
      ),
    )
    renderWithClient(<CrossReviewGrantsClient />)
    expect(await screen.findByTestId("quyen-cheo-thu-hoi-40")).toHaveTextContent("Thu hồi bởi Người dùng #2 lúc")
  })

  it("vnLocalToIso: chỉ nhận đúng dạng datetime-local", () => {
    expect(vnLocalToIso("2026-11-24T17:00")).toBe("2026-11-24T17:00:00+07:00")
    expect(vnLocalToIso("")).toBeNull()
    expect(vnLocalToIso("24/11/2026 17:00")).toBeNull()
  })
})
