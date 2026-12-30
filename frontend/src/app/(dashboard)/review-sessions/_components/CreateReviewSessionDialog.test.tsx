/**
 * GĐ2-B F1 — M1 hộp "Tạo lần xét" (E1), mở từ ĐÚNG trang `/review-sessions?nam=2026` (máy chủ giả MSW).
 *
 * Khoá (thiết kế §3.2, §6.2 F1; đính chính §2 + đính chính 2 §3; owner G1):
 *  - đợt hiện kèm NHÃN tình trạng; đợt "Tạm dừng" chọn được, đợt "Đã lưu trữ" KHOÁ (owner G1, phụ lục HĐ4 E10 §2, rà R2 — lớp UX;
 *    máy chủ vẫn là chốt với 400 `review_round_archived`); thân E1 đúng hai trường; 201 ⇒ sang chi tiết lần xét;
 *  - 409 `REVIEW_QUOTA_TABLE_MISSING` ⇒ câu máy chủ + liên kết `/quota-tables?year=<academic_year TRONG THÂN LỖI>` (không
 *    `/admin/quota-tables`) — biến thể phá: lấy năm của ô chọn thay vì thân lỗi, hoặc trỏ `/admin/quota-tables` ⇒ ĐỎ;
 *  - 400 `review_round_invalid` ⇒ câu máy chủ, TẢI LẠI danh sách đợt, giữ hộp;
 *  - 503 đóng băng ⇒ câu đóng băng; mất kết nối / 5xx ⇒ "Chưa rõ đã tạo hay chưa …" + E2 tải lại;
 *  - đợt không tải được (403) ⇒ câu "Chỉ Admin …".
 * Dữ liệu giả.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it, vi } from "vitest"

import {
  CREATE_UNCERTAIN,
  FORBIDDEN_MESSAGE,
  FROZEN_MESSAGE,
  NETWORK_DOWN,
  RELOAD_BUTTON,
  readFailedMessage,
} from "@/lib/review-sessions/messages"
import { useAuthStore } from "@/lib/stores/auth.store"
import { mocCoMenu, nguoiThu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import { API, RS, listItemGia, pageGia, roundGia, sessionGia } from "@/test/mocks/review-sessions-data"
import { renderApp } from "@/test/review-sessions-render"
import { resolveServerTree } from "@/test/server-component"

import ReviewSessionsPage from "../page"

const { push, replace } = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  usePathname: () => "/review-sessions",
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

afterEach(() => {
  server.resetHandlers()
  useAuthStore.setState({ user: null })
})

const DOT_2026 = [
  roundGia({ id: 7, round_code: "D2", round_name: "Đợt 2", is_active: true }),
  roundGia({ id: 8, round_code: "D1", round_name: "Đợt 1", is_active: false }),
  roundGia({ id: 9, round_code: "D0", round_name: "Đợt 0", is_active: false, archived_at: "2026-03-01T00:00:00Z" }),
]

interface Dem {
  e2: number
  dot: Record<number, number>
  than: unknown[]
}

/** Máy chủ giả cho trang + hộp: E2, đợt theo năm, E1 trả `taoTra()`. */
function mayChu(taoTra: () => Response, dotTra?: (year: number) => Response, trangE2 = pageGia([listItemGia()])): Dem {
  const dem: Dem = { e2: 0, dot: {}, than: [] }
  server.use(
    http.get(RS, () => {
      dem.e2 += 1
      return HttpResponse.json(trangE2)
    }),
    http.get(`${API}/api/v2/admin/years/:year/rounds`, ({ params }) => {
      const y = Number(params.year)
      dem.dot[y] = (dem.dot[y] ?? 0) + 1
      if (dotTra) return dotTra(y)
      return HttpResponse.json({ total: y === 2026 ? 3 : 0, items: y === 2026 ? DOT_2026 : [] })
    }),
    http.post(RS, async ({ request }) => {
      dem.than.push(await request.json())
      return taoTra()
    }),
  )
  return dem
}

async function moHop() {
  renderApp(await resolveServerTree(ReviewSessionsPage({ searchParams: Promise.resolve({ nam: "2026" }) })))
  await screen.findByTestId("ds-lan-xet")
  fireEvent.click(screen.getByTestId("nut-tao-lan-xet"))
  return screen.findByTestId("hop-tao-lan-xet")
}

async function chonDotVaTao(id: string) {
  const dot = await screen.findByTestId("tao-dot")
  fireEvent.change(dot, { target: { value: id } })
  await waitFor(() => expect(screen.getByTestId("tao-xac-nhan")).toBeEnabled())
  fireEvent.click(screen.getByTestId("tao-xac-nhan"))
}

// Chặn request rò (đối chiếu CI F4; quyết định điều phối 25-11): request không handler ⇒ ghi lại, máy giả trả 500 (KHÔNG ra mạng), ca ĐỎ ở cuối ca (src/test/setup.ts).
chanRequestRo()

describe("M1 — tạo lần xét (E1)", () => {
  it("đợt hiện kèm nhãn tình trạng; đợt Đang hoạt động / Tạm dừng chọn được (G1); 201 ⇒ sang chi tiết", async () => {
    const dem = mayChu(() =>
      HttpResponse.json(sessionGia({ id: 9, version: 1, floors: [], latest_run: null, latest_done_run_id: null }), { status: 201 }),
    )
    await moHop()
    const dot = await screen.findByTestId("tao-dot")
    const nhan = within(dot)
      .getAllByRole("option")
      .map((o) => o.textContent)
    expect(nhan).toEqual([
      "— Chọn đợt —",
      "Đợt 2 (D2) — Đang hoạt động",
      "Đợt 1 (D1) — Tạm dừng",
      "Đợt 0 (D0) — Đã lưu trữ",
    ])
    expect(within(dot).getByRole("option", { name: "Đợt 2 (D2) — Đang hoạt động" })).toBeEnabled()
    expect(within(dot).getByRole("option", { name: "Đợt 1 (D1) — Tạm dừng" })).toBeEnabled()
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()

    await chonDotVaTao("8")
    await waitFor(() => expect(push).toHaveBeenCalledWith("/review-sessions/9"))
    expect(dem.than).toEqual([{ academic_year: 2026, admission_round_id: 8 }])
  })

  it("S1 'Theo danh sách': một nửa Quyết định cũ ⇒ khoá nút; đủ hai ô ⇒ gửi phạm vi + Quyết định cũ", async () => {
    const dem = mayChu(() => HttpResponse.json(sessionGia({ id: 9 }), { status: 201 }))
    await moHop()
    fireEvent.change(await screen.findByTestId("tao-dot"), { target: { value: "8" } })
    fireEvent.click(screen.getByTestId("tao-pham-vi-list"))
    fireEvent.change(screen.getByTestId("tao-qd-so"), { target: { value: " 1786 " } })
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()
    expect(screen.getByTestId("tao-qd-thieu")).toBeInTheDocument()
    fireEvent.change(screen.getByTestId("tao-qd-ngay"), { target: { value: "2026-08-12" } })
    await waitFor(() => expect(screen.getByTestId("tao-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("tao-xac-nhan"))
    await waitFor(() => expect(push).toHaveBeenCalledWith("/review-sessions/9"))
    expect(dem.than).toEqual([
      {
        academic_year: 2026,
        admission_round_id: 8,
        scope_kind: "list",
        old_decision_number: "1786",
        old_decision_date: "2026-08-12",
      },
    ])
  })

  it("ô ngày ký không nhận năm quá bốn chữ số", async () => {
    mayChu(() => HttpResponse.json(sessionGia({ id: 9 }), { status: 201 }))
    await moHop()
    fireEvent.click(await screen.findByTestId("tao-pham-vi-list"))
    expect(screen.getByTestId("tao-qd-ngay")).toHaveAttribute("max", "9999-12-31")
  })

  it("Codex lần 2 R3: máy chủ trước S1 ⇒ không có ô chọn phạm vi; thân gửi không có khoá S1", async () => {
    // Biến thể phá: luôn hiện hai lựa chọn ⇒ chọn "Theo danh sách" là máy chủ cũ trả 422 ⇒ ĐỎ.
    const bo = (o: Record<string, unknown>, khoa: string[]) =>
      Object.fromEntries(Object.entries(o).filter(([k]) => !khoa.includes(k)))
    const dong = bo(listItemGia({ latest_run: null }), ["scope_kind", "old_decision", "member_count"])
    const dem = mayChu(
      () => HttpResponse.json(sessionGia({ id: 9 }), { status: 201 }),
      undefined,
      bo(pageGia([dong]), ["can_create", "supports_list_scope"]),
    )
    await moHop()
    await screen.findByTestId("tao-dot")
    expect(screen.queryByTestId("tao-pham-vi-list")).toBeNull()
    expect(screen.queryByTestId("tao-pham-vi-year")).toBeNull()
    await chonDotVaTao("8")
    await waitFor(() => expect(push).toHaveBeenCalledWith("/review-sessions/9"))
    expect(dem.than).toEqual([{ academic_year: 2026, admission_round_id: 8 }])
  })

  it("409 REVIEW_QUOTA_TABLE_MISSING ⇒ câu máy chủ + liên kết /quota-tables?year=<năm TRONG THÂN LỖI>", async () => {
    // Năm trong thân lỗi (2027) cố ý KHÁC năm đang chọn (2026) — chỉ để chứng minh NGUỒN của năm trên liên kết.
    // Lượt L2 (A17): liên kết chỉ là `Link` khi mục "Bảng chỉ tiêu năm" đang hiện trong menu ⇒ người trong kho phiên là Admin
    // (KHÔNG đặt `isAuthenticated` ⇒ `useAuth` không hỏi `/users/me`); menu máy chủ = handler mặc định (đủ bản kê). Chuỗi lọc
    // menu hỏi thêm ba API cờ (chưa có handler mặc định) ⇒ đặt đáp "cờ tắt" để không có request rò.
    useAuthStore.setState({ user: nguoiThu(1, "admin") })
    mocCoMenu()
    mayChu(() =>
      HttpResponse.json(
        {
          reason_code: "review_quota_table_missing",
          academic_year: 2027,
          detail: "Năm 2027 chưa có bảng chỉ tiêu — tạo bảng chỉ tiêu năm trước khi tạo lần xét.",
          error_code: "REVIEW_QUOTA_TABLE_MISSING",
        },
        { status: 409 },
      ),
    )
    await moHop()
    await chonDotVaTao("7")
    const loi = await screen.findByTestId("tao-loi")
    expect(loi).toHaveTextContent("Năm 2027 chưa có bảng chỉ tiêu — tạo bảng chỉ tiêu năm trước khi tạo lần xét.")
    const lienKet = await within(loi).findByTestId("tao-lien-ket-bang-chi-tieu")
    expect(lienKet).toHaveAttribute("href", "/quota-tables?year=2027")
    expect(lienKet).toHaveTextContent("Mở Bảng chỉ tiêu năm 2027")
    expect(lienKet.getAttribute("href")).not.toContain("/admin/")
    expect(push).not.toHaveBeenCalled()
  })

  it("400 review_round_invalid ⇒ câu máy chủ, TẢI LẠI danh sách đợt, giữ hộp", async () => {
    // Đợt 7 vừa bị xoá / chuyển năm ở nơi khác sau khi hộp tải danh sách đợt.
    const dem = mayChu(() =>
      HttpResponse.json(
        {
          reason_code: "review_round_invalid",
          admission_round_id: 7,
          detail: "Đợt tuyển sinh không tồn tại hoặc không thuộc năm của lần xét.",
          error_code: "VALIDATION_ERROR",
        },
        { status: 400 },
      ),
    )
    await moHop()
    await chonDotVaTao("7")
    expect(await screen.findByTestId("tao-loi")).toHaveTextContent("Đợt tuyển sinh không tồn tại hoặc không thuộc năm của lần xét.")
    await waitFor(() => expect(dem.dot[2026]).toBe(2))
    expect(screen.getByTestId("hop-tao-lan-xet")).toBeInTheDocument()
  })

  it("rà F01-5 — 400 review_round_archived (đợt vừa bị lưu trữ ở nơi khác) ⇒ câu máy chủ nguyên văn; tải lại đợt, đợt ấy nay KHOÁ, bỏ chọn", async () => {
    // Lúc hộp tải danh sách, đợt 1 (id 8) còn "Tạm dừng"; người khác lưu trữ nó TRƯỚC khi bấm Tạo ⇒ máy chủ (chốt) trả 400.
    // Biến thể phá V22: bỏ `roundSelectable` khỏi kiểm "đợt đã chọn còn hợp lệ" ⇒ nút Tạo mở lại cho đợt đã lưu trữ ⇒ ĐỎ.
    const CAU_S1 =
      "Đợt tuyển sinh này đã lưu trữ — không tạo lần xét trên đợt đã lưu trữ. Khôi phục đợt hoặc chọn đợt khác rồi làm lại."
    const dem = mayChu(
      () =>
        HttpResponse.json(
          { reason_code: "review_round_archived", admission_round_id: 8, detail: CAU_S1, error_code: "VALIDATION_ERROR" },
          { status: 400 },
        ),
      (y) => {
        const daLuuTru = (dem.dot[y] ?? 0) > 1
        const items = DOT_2026.map((r) => (r.id === 8 && daLuuTru ? { ...r, archived_at: "2026-11-24T05:00:00Z" } : r))
        return HttpResponse.json({ total: items.length, items })
      },
    )
    await moHop()
    await chonDotVaTao("8")
    const loi = await screen.findByTestId("tao-loi")
    expect(loi).toHaveTextContent(CAU_S1)
    expect(loi).not.toHaveTextContent("Có lỗi (mã:")
    await waitFor(() => expect(dem.dot[2026]).toBe(2))
    await waitFor(() => expect(screen.getByRole("option", { name: "Đợt 1 (D1) — Đã lưu trữ" })).toBeDisabled())
    expect(screen.getByTestId("tao-dot")).toHaveValue("")
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()
    expect(screen.getByTestId("hop-tao-lan-xet")).toBeInTheDocument()
    expect(dem.than).toEqual([{ academic_year: 2026, admission_round_id: 8 }])
  })

  it("rà R2 — đợt đã lưu trữ: nhãn 'Đã lưu trữ', KHÔNG chọn được (G1, phụ lục E10 §2); cố chọn vẫn không mở nút Tạo, không gửi E1", async () => {
    // Biến thể phá V21: bỏ `disabled` của <option> đợt đã lưu trữ ⇒ ĐỎ ở `toBeDisabled`.
    // Biến thể phá V22: bỏ `roundSelectable` khỏi kiểm "đợt đã chọn còn hợp lệ" ⇒ nút Tạo mở ⇒ ĐỎ ở bước cố chọn.
    const dem = mayChu(() => HttpResponse.json({}, { status: 201 }))
    await moHop()
    const dot = await screen.findByTestId("tao-dot")
    const luuTru = within(dot).getByRole("option", { name: "Đợt 0 (D0) — Đã lưu trữ" })
    expect(luuTru).toBeDisabled()
    expect(within(dot).getByRole("option", { name: "Đợt 1 (D1) — Tạm dừng" })).toBeEnabled()

    // Đặt giá trị bằng lập trình (trình duyệt không cho bấm đợt khoá; jsdom vẫn đặt được) ⇒ lựa chọn không được nhận.
    fireEvent.change(dot, { target: { value: "9" } })
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()
    expect(dot).toHaveValue("")
    expect(dem.than).toEqual([])
  })

  it("503 đóng băng ⇒ câu đóng băng", async () => {
    mayChu(() => HttpResponse.json({ detail: "frozen", code: "NGINX_ADMISSION_FROZEN" }, { status: 503 }))
    await moHop()
    await chonDotVaTao("7")
    expect(await screen.findByTestId("tao-loi")).toHaveTextContent(FROZEN_MESSAGE)
  })

  const CHUA_RO: [string, () => Response][] = [
    ["mất kết nối", () => HttpResponse.error()],
    ["500", () => HttpResponse.json({ detail: "x", error_code: "INTERNAL_ERROR" }, { status: 500 })],
    ["504", () => new HttpResponse("gateway timeout", { status: 504 })],
  ]

  it.each(CHUA_RO)("%s ⇒ 'Chưa rõ đã tạo hay chưa …' + danh sách lần xét được tải lại", async (_ten, tra) => {
    const dem = mayChu(tra)
    await moHop()
    expect(dem.e2).toBe(1)
    await chonDotVaTao("7")
    expect(await screen.findByTestId("tao-loi")).toHaveTextContent(CREATE_UNCERTAIN)
    await waitFor(() => expect(dem.e2).toBe(2))
  })

  it("đợt không tải được (403) ⇒ câu 'Chỉ Admin …', không có nút Tạo bấm được", async () => {
    mayChu(
      () => HttpResponse.json({}, { status: 201 }),
      () => HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
    )
    await moHop()
    expect(await screen.findByTestId("tao-dot-loi")).toHaveTextContent(FORBIDDEN_MESSAGE)
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()
  })

  it("đợt tải hỏng ⇒ câu lỗi bảo bấm nút nào thì hộp có đúng nút ấy; bấm thì tải lại đợt và chọn được", async () => {
    let hong = true
    const dem = mayChu(
      () => HttpResponse.json({}, { status: 201 }),
      () => (hong ? HttpResponse.error() : HttpResponse.json({ total: 3, items: DOT_2026 })),
    )
    const hop = await moHop()
    expect(await screen.findByTestId("tao-dot-loi")).toHaveTextContent(readFailedMessage(NETWORK_DOWN))
    hong = false
    fireEvent.click(within(hop).getByRole("button", { name: RELOAD_BUTTON }))
    fireEvent.change(await screen.findByTestId("tao-dot"), { target: { value: "7" } })
    await waitFor(() => expect(screen.getByTestId("tao-xac-nhan")).toBeEnabled())
    expect(dem.dot[2026]).toBe(2)
    expect(screen.queryByTestId("tao-dot-loi")).toBeNull()
  })

  it("đổi năm trong hộp ⇒ tải đợt của năm mới, bỏ đợt đã chọn", async () => {
    const dem = mayChu(() => HttpResponse.json({}, { status: 201 }))
    await moHop()
    fireEvent.change(await screen.findByTestId("tao-dot"), { target: { value: "7" } })
    await waitFor(() => expect(screen.getByTestId("tao-xac-nhan")).toBeEnabled())
    const namKhac = String(new Date().getFullYear() + 1)
    fireEvent.change(screen.getByTestId("tao-nam"), { target: { value: namKhac } })
    expect(await screen.findByTestId("tao-dot-rong")).toHaveTextContent(`Năm ${namKhac} chưa có đợt tuyển sinh nào.`)
    expect(dem.dot[Number(namKhac)]).toBe(1)
    expect(screen.getByTestId("tao-xac-nhan")).toBeDisabled()
  })
})
