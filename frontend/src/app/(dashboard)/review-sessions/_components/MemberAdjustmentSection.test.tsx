/**
 * S2 — khối "Admin điều chỉnh" ở khung chi tiết em, dựng qua ĐÚNG trang lần xét, máy chủ giả MSW. Dữ liệu giả.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { CLEAR_ADJUSTMENT_QUESTION } from "@/lib/review-selections/messages"
import {
  NOT_WRITTEN,
  RELOAD_LOADING,
  SELECTION_CHANGED_FACT,
  SELECTION_CHANGED_RELOADED,
} from "@/lib/review-sessions/member-messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  E9_BANG_DIEM_CHO_CUOI,
  RS,
  adjustmentGia,
  decisionGia,
  majorRefGia,
  memberDetailGia,
  memberPageGia,
  sessionDanhSachGia,
} from "@/test/mocks/review-sessions-data"
import { renderApp } from "@/test/review-sessions-render"
import { resolveServerTree } from "@/test/server-component"

import ReviewSessionDetailPage from "../[sessionId]/page"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/review-sessions/3",
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

beforeEach(() => mocCoMenu())
afterEach(() => server.resetHandlers())

chanRequestRo()

const EM = `${RS}/3/adjustments/131`

const DIEU_CHINH = {
  id: 70,
  session_id: 3,
  profile_id: 131,
  question: "admin",
  kind: "admin_remove",
  choice_id: null,
  based_on_run_id: 11,
  based_on_row_hash: "c".repeat(64),
  decided_by_user_id: 1,
  decided_by_username: "<tài khoản>",
  decided_by_full_name: "<người chỉnh>",
  decided_at: "2026-11-22T02:00:00Z",
  note: "<lý do cũ>",
  supersedes_id: null,
  is_stale: false,
  stale_reasons: [],
}

async function moEm(decision: Record<string, unknown>, row: Record<string, unknown> | null = null) {
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia())),
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members/501`, () =>
      HttpResponse.json(memberDetailGia({ row, decision: decisionGia({ questions: [], seat_ties: [], ...decision }) })),
    ),
  )
  renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
  fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
  await screen.findByTestId("khung-muc")
}

function nhanGhi(tra: () => Response = () => HttpResponse.json(DIEU_CHINH)): unknown[] {
  const than: unknown[] = []
  const nhan = async ({ request }: { request: Request }) => {
    than.push(await request.json())
    return tra()
  }
  server.use(http.put(EM, nhan), http.post(`${EM}/clear`, nhan))
  return than
}

const goLyDo = (value: string) => fireEvent.change(screen.getByTestId("ly-do-dieu-chinh"), { target: { value } })

describe("S2 — Admin điều chỉnh", () => {
  it("không phải Admin, chưa có điều chỉnh ⇒ không vẽ khối", async () => {
    await moEm({ can_adjust: false })
    expect(screen.queryByTestId("khoi-dieu-chinh")).toBeNull()
  })

  it("không phải Admin ⇒ chỉ thấy điều chỉnh đang có, không nút nào", async () => {
    await moEm({ can_adjust: false, adjustment: adjustmentGia({ current: DIEU_CHINH }) })
    const khoi = within(screen.getByTestId("khoi-dieu-chinh"))
    expect(screen.getByTestId("dieu-chinh-dang-co")).toHaveTextContent("Admin loại ra")
    expect(screen.getByTestId("dieu-chinh-dang-co")).not.toHaveTextContent("Nguyện vọng")
    expect(screen.getByTestId("dieu-chinh-dang-co")).toHaveTextContent("Lý do: <lý do cũ>")
    expect(khoi.queryByRole("button")).toBeNull()
  })

  it("nút tắt kèm lý do của máy chủ, gắn bằng aria-describedby", async () => {
    await moEm({
      adjustment: adjustmentGia({
        can_add: false,
        add_blocked_text: "<vì sao không cho vào được>",
        can_remove: false,
        remove_blocked_text: "<vì sao không loại được>",
      }),
    })
    for (const [id, cau] of [
      ["cho-vao-mo", "<vì sao không cho vào được>"],
      ["loai-ra-mo", "<vì sao không loại được>"],
    ]) {
      expect(screen.getByTestId(id)).toBeDisabled()
      expect(screen.getByText(cau).id).toBe(screen.getByTestId(id).getAttribute("aria-describedby"))
    }
  })

  it("cho vào: một nguyện vọng thì chọn sẵn, liệt kê đủ điều đang vượt và câu còn phải trả lời, thân đúng từng khoá", async () => {
    const than = nhanGhi()
    await moEm({ adjustment: adjustmentGia({ add_warnings: ["<vượt một>", "<vượt hai>"], answers_needed: ["seat", "ethnic"] }) })
    fireEvent.click(screen.getByTestId("cho-vao-mo"))
    expect(within(screen.getByTestId("dieu-dang-vuot")).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "<vượt một>",
      "<vượt hai>",
    ])
    expect(screen.getByTestId("con-phai-tra-loi")).toHaveTextContent(
      "Ban thư ký còn phải trả lời: Chỗ còn lại; Ưu tiên dân tộc",
    )
    expect(screen.getByRole("radio", { name: /<tên ngành> \(Cao đẳng\)/ })).toBeChecked()
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    goLyDo("  <lý do>  ")
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "admin_add",
      choice_id: 5001,
      note: "<lý do>",
      based_on_run_id: 11,
      based_on_row_hash: "c".repeat(64),
      supersedes_id: null,
    })
  })

  it("hai nguyện vọng ⇒ phải chọn; gửi đúng nguyện vọng đã chọn", async () => {
    const than = nhanGhi()
    await moEm({
      adjustment: adjustmentGia({
        add_choices: [
          { choice_id: 5001, major: majorRefGia(), review_total: "18.50", floor_score: "15.00" },
          { choice_id: 5002, major: majorRefGia({ degree_level: "Trung cấp" }), review_total: null, floor_score: null },
        ],
      }),
    })
    fireEvent.click(screen.getByTestId("cho-vao-mo"))
    goLyDo("<lý do>")
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    fireEvent.click(screen.getByRole("radio", { name: /Trung cấp/ }))
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toMatchObject({ choice_id: 5002 })
  })

  it("hai nguyện vọng cùng ngành ⇒ phân biệt bằng số thứ tự, kể cả ở điều chỉnh đang có", async () => {
    const than = nhanGhi()
    const nguyenVong = (E9_BANG_DIEM_CHO_CUOI.per_choice as Record<string, unknown>[])[0]
    await moEm(
      {
        last_selection_id: 90,
        adjustment: adjustmentGia({
          current: { ...DIEU_CHINH, kind: "admin_add", choice_id: 5009 },
          add_choices: [5001, 5009].map((choice_id) => ({
            choice_id,
            major: majorRefGia(),
            review_total: "18.50",
            floor_score: "15.00",
          })),
        }),
      },
      { ...E9_BANG_DIEM_CHO_CUOI, per_choice: [nguyenVong, { ...nguyenVong, choice_id: 5009, display_order: 3 }] },
    )
    expect(screen.getByTestId("dieu-chinh-dang-co")).toHaveTextContent("Đang điều chỉnh: Admin cho vào · Nguyện vọng 3")
    fireEvent.click(screen.getByTestId("cho-vao-mo"))
    expect(screen.getByRole("radio", { name: /<tên ngành> \(Cao đẳng\) · Nguyện vọng 1/ })).not.toBeChecked()
    fireEvent.click(screen.getByRole("radio", { name: /· Nguyện vọng 3/ }))
    goLyDo("<lý do>")
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toMatchObject({ choice_id: 5009 })
  })

  it("lý do quá 500 ký tự ⇒ khoá", async () => {
    await moEm({})
    fireEvent.click(screen.getByTestId("loai-ra-mo"))
    goLyDo("a".repeat(501))
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    goLyDo("a".repeat(500))
    expect(screen.getByTestId("xac-nhan-nut")).toBeEnabled()
  })

  it("loại ra ⇒ choice_id null; supersedes_id là dòng cuối của em", async () => {
    const than = nhanGhi()
    await moEm({ last_selection_id: 90 })
    fireEvent.click(screen.getByTestId("loai-ra-mo"))
    goLyDo("<lý do>")
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "admin_remove",
      choice_id: null,
      note: "<lý do>",
      based_on_run_id: 11,
      based_on_row_hash: "c".repeat(64),
      supersedes_id: 90,
    })
  })

  it("'Bỏ điều chỉnh' ⇒ thân chỉ có dòng cuối", async () => {
    const than = nhanGhi()
    await moEm({ last_selection_id: 90, adjustment: adjustmentGia({ current: DIEU_CHINH, can_clear: true }) })
    fireEvent.click(screen.getByTestId("bo-dieu-chinh"))
    fireEvent.click(screen.getByTestId("bo-dieu-chinh-dong-y"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ supersedes_id: 90 })
  })

  it("chi tiết em đang tải lại sau khi ghi ⇒ nút của khối này khoá", async () => {
    let lan = 0
    const than = nhanGhi()
    await moEm({ last_selection_id: 90, adjustment: adjustmentGia({ current: DIEU_CHINH, can_clear: true }) })
    server.use(
      http.get(`${RS}/3/members/501`, async () => {
        lan += 1
        await delay("infinite")
        return HttpResponse.json({})
      }),
    )
    fireEvent.click(screen.getByTestId("loai-ra-mo"))
    goLyDo("<lý do>")
    expect(screen.getByTestId("xac-nhan-nut")).toBeEnabled()
    fireEvent.click(screen.getByTestId("bo-dieu-chinh"))
    fireEvent.click(screen.getByTestId("bo-dieu-chinh-dong-y"))
    await waitFor(() => expect(than).toHaveLength(1))
    await waitFor(() => expect(lan).toBe(1))
    await new Promise((r) => setTimeout(r, 50)) // lệnh ghi đã xong, chỉ còn lần tải lại đang treo
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    expect(screen.getByTestId("bo-dieu-chinh")).toBeDisabled()
  })

  it("máy chủ từ chối ⇒ hiện nguyên câu, lý do đang gõ còn", async () => {
    nhanGhi(() =>
      HttpResponse.json(
        { detail: "<câu nguyên của máy chủ>", error_code: "VALIDATION_ERROR", reason_code: "adjustment_hard_limit" },
        { status: 400 },
      ),
    )
    await moEm({})
    fireEvent.click(screen.getByTestId("loai-ra-mo"))
    goLyDo("<lý do>")
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    expect(await screen.findByTestId("loi-dieu-chinh")).toHaveTextContent("<câu nguyên của máy chủ>")
    expect(screen.getByTestId("ly-do-dieu-chinh")).toHaveValue("<lý do>")
  })

  it.each([
    [
      "không cho vào, không loại ra được nữa",
      {
        adjustment: adjustmentGia({
          can_add: false,
          add_blocked_text: "<vì sao không cho vào được>",
          can_remove: false,
          remove_blocked_text: "<vì sao không loại được>",
        }),
      },
    ],
    ["người xem không còn quyền điều chỉnh", { can_adjust: false, adjustment: adjustmentGia({ current: DIEU_CHINH }) }],
  ])("bị từ chối rồi %s ⇒ khối còn đó nhưng câu từ chối không bảo chọn lại", async (_ten, sau) => {
    await biTuChoi(sau)
    expect(screen.getByTestId("loi-dieu-chinh").textContent).toBe(`${NOT_WRITTEN} ${SELECTION_CHANGED_FACT}`)
  })

  it.each([
    ["loại ra", { adjustment: adjustmentGia({ can_add: false, add_blocked_text: "<vì sao không cho vào được>" }) }],
    [
      "bỏ điều chỉnh đang có",
      {
        adjustment: adjustmentGia({
          current: DIEU_CHINH,
          can_add: false,
          add_blocked_text: "<vì sao không cho vào được>",
          can_remove: false,
          remove_blocked_text: "<vì sao không loại được>",
          can_clear: true,
        }),
      },
    ],
  ])("bị từ chối rồi chỉ còn làm được một việc (%s) ⇒ câu từ chối vẫn bảo chọn lại", async (_ten, sau) => {
    await biTuChoi(sau)
    expect(screen.getByTestId("loi-dieu-chinh").textContent).toBe(SELECTION_CHANGED_RELOADED)
  })

  /** Bấm loại ra, máy chủ từ chối; lượt đọc em sau đó trả phần quyết định là `sau`. */
  async function biTuChoi(sau: Record<string, unknown>) {
    nhanGhi(() => {
      server.use(
        http.get(`${RS}/3/members/501`, () =>
          HttpResponse.json(memberDetailGia({ row: null, decision: decisionGia({ questions: [], seat_ties: [], ...sau }) })),
        ),
      )
      return HttpResponse.json({ detail: "<x>", error_code: "SELECTION_CHANGED", reason_code: "selection_changed" }, { status: 409 })
    })
    await moEm({})
    fireEvent.click(screen.getByTestId("loai-ra-mo"))
    goLyDo("<lý do>")
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    await waitFor(() => expect(screen.getByTestId("loi-dieu-chinh")).not.toHaveTextContent(RELOAD_LOADING))
  }
})

describe("bản soạn điều chỉnh giữ mốc lúc bắt đầu soạn", () => {
  const chiTiet = (decision: Record<string, unknown>) =>
    memberDetailGia({ row: null, decision: decisionGia({ questions: [], seat_ties: [], ...decision }) })
  const nv = (choice_id: number) => ({ choice_id, major: majorRefGia(), review_total: "18.50", floor_score: "15.00" })

  async function taiLai(decision: Record<string, unknown>) {
    let lan = 0
    server.use(
      http.get(`${RS}/3/members/501`, () => {
        lan += 1
        return HttpResponse.json(chiTiet(decision))
      }),
    )
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(lan).toBeGreaterThan(0))
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    await new Promise((r) => setTimeout(r, 30))
  }

  it("lúc mở chỉ có nguyện vọng 1, tải lại chỉ còn nguyện vọng 2 ⇒ không gửi được, lý do còn, không tự chọn hộ", async () => {
    const than = nhanGhi()
    await moEm({ adjustment: adjustmentGia({ add_choices: [nv(5001)] }) })
    fireEvent.click(screen.getByTestId("cho-vao-mo"))
    goLyDo("<lý do>")
    expect(screen.getByRole("radio")).toBeChecked()
    const moi = {
      based_on_run_id: 12,
      row_hash: "d".repeat(64),
      last_selection_id: 91,
      adjustment: adjustmentGia({ add_choices: [nv(5002)] }),
    }
    await taiLai(moi)
    expect(screen.getByTestId("ly-do-dieu-chinh")).toHaveValue("<lý do>")
    expect(screen.getByRole("radio")).not.toBeChecked()
    expect(screen.getByTestId("doi-dieu-chinh")).toBeInTheDocument()
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    fireEvent.click(screen.getByTestId("doi-dieu-chinh-da-xem"))
    expect(screen.getByRole("radio")).not.toBeChecked()
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
    expect(than).toHaveLength(0)
    fireEvent.click(screen.getByRole("radio"))
    fireEvent.click(screen.getByTestId("xac-nhan-nut"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "admin_add",
      choice_id: 5002,
      note: "<lý do>",
      based_on_run_id: 12,
      based_on_row_hash: "d".repeat(64),
      supersedes_id: 91,
    })
  })

  it("nguyện vọng khác thay chỗ mà mốc không đổi ⇒ cũng coi như chưa chọn", async () => {
    await moEm({ adjustment: adjustmentGia({ add_choices: [nv(5001)] }) })
    fireEvent.click(screen.getByTestId("cho-vao-mo"))
    goLyDo("<lý do>")
    await taiLai({ adjustment: adjustmentGia({ add_choices: [nv(5002)] }) })
    expect(screen.queryByTestId("doi-dieu-chinh")).toBeNull()
    expect(screen.getByRole("radio")).not.toBeChecked()
    expect(screen.getByTestId("xac-nhan-nut")).toBeDisabled()
  })

  it("'Bỏ điều chỉnh' hai bước; dữ liệu đổi ⇒ câu hỏi tự đóng, chưa gửi gì", async () => {
    const co = { last_selection_id: 90, adjustment: adjustmentGia({ current: DIEU_CHINH, can_clear: true }) }
    const than = nhanGhi()
    await moEm(co)
    fireEvent.click(screen.getByTestId("bo-dieu-chinh"))
    expect(screen.getByTestId("bo-dieu-chinh-hoi")).toHaveTextContent(CLEAR_ADJUSTMENT_QUESTION)
    expect(than).toHaveLength(0)
    await taiLai({ ...co, last_selection_id: 92 })
    expect(screen.queryByTestId("bo-dieu-chinh-hoi")).toBeNull()
    expect(screen.getByTestId("bo-dieu-chinh")).toBeEnabled()
    fireEvent.click(screen.getByTestId("bo-dieu-chinh"))
    fireEvent.click(screen.getByTestId("bo-dieu-chinh-khong"))
    expect(screen.queryByTestId("bo-dieu-chinh-hoi")).toBeNull()
    expect(than).toHaveLength(0)
  })
})
