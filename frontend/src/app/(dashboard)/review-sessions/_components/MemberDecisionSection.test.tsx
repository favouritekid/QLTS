/**
 * S2 — khối "Kết quả cuối" ở khung chi tiết em, dựng qua ĐÚNG trang lần xét, máy chủ giả MSW. Dữ liệu giả.
 */
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { RUN_RULE_OUTDATED_FACT, RUN_RULE_OUTDATED_MESSAGE } from "@/lib/review-selections/messages"
import {
  RESELECT_ALL_NOTE,
  REMOVE_AS_MISTAKE_HINT,
  SELECTION_CHANGED_RELOADED,
} from "@/lib/review-sessions/member-messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  E9_BANG_DIEM_CHO_CUOI,
  RS,
  decisionGia,
  memberDetailGia,
  memberGia,
  memberPageGia,
  optionGia,
  questionGia,
  questionLoaiGia,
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

const EM = `${RS}/3/selections/131`

const TRA_LOI = {
  id: 55,
  session_id: 3,
  profile_id: 131,
  question: "seat",
  kind: "admit_over_major_quota",
  choice_id: 5001,
  based_on_run_id: 11,
  based_on_row_hash: "c".repeat(64),
  decided_by_user_id: 3,
  decided_by_username: "<tài khoản>",
  decided_by_full_name: "<người chọn>",
  decided_at: "2026-11-22T02:00:00Z",
  note: null,
  supersedes_id: null,
  is_stale: false,
  stale_reasons: [],
}

async function moTrang() {
  return renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
}

function mayChu(detail: Record<string, unknown>) {
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia())),
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members/501`, () => HttpResponse.json(detail)),
  )
}

const chiTiet = (decision: Record<string, unknown> | null, over: Record<string, unknown> = {}) =>
  memberDetailGia({ row: E9_BANG_DIEM_CHO_CUOI, decision: decision === null ? null : decisionGia(decision), ...over })

async function moEm() {
  await moTrang()
  fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
  await screen.findByTestId("khung-muc")
}

const oCau = (question: string) => within(screen.getByTestId(`cau-hoi-${question}`))

/** Ghi mọi thân gửi lên đường lựa chọn của em; `tra` = phản hồi. */
function nhanGhi(tra: () => Response = () => HttpResponse.json(TRA_LOI)): unknown[] {
  const than: unknown[] = []
  const nhan = async ({ request }: { request: Request }) => {
    than.push(await request.json())
    return tra()
  }
  server.use(http.put(EM, nhan), http.post(`${EM}/clear`, nhan))
  return than
}

describe("S2 — khối Kết quả cuối", () => {
  it("máy chủ không trả decision ⇒ không vẽ khối", async () => {
    mayChu(chiTiet(null))
    await moEm()
    expect(screen.queryByTestId("khung-ket-qua-cuoi")).toBeNull()
  })

  it("câu bằng điểm, các câu hỏi đúng thứ tự, nhãn nút của máy chủ, 'Cần trả lời' chỉ ở câu bắt buộc", async () => {
    mayChu(chiTiet({}))
    await moEm()
    expect(screen.getByTestId("cau-bang-diem")).toHaveTextContent("nhóm 3 em, còn 1 chỗ")
    expect(screen.getAllByTestId(/^cau-hoi-/).map((e) => e.getAttribute("data-testid"))).toEqual([
      "cau-hoi-seat",
      "cau-hoi-exclude",
    ])
    expect(oCau("seat").getByLabelText("Cho trúng")).toBeInTheDocument()
    expect(oCau("seat").getByText("Cần trả lời")).toBeInTheDocument()
    expect(oCau("exclude").queryByText("Cần trả lời")).toBeNull()
  })

  it("em trúng ⇒ nêu ai quyết và nguyện vọng cuối", async () => {
    mayChu(
      chiTiet(
        { outcome: "admitted", decision_source: "secretary", final_choice_id: 5002, questions: [questionLoaiGia()], seat_ties: [] },
        { item: memberGia({ outcome: "admitted", outcome_label: "Trúng", decision_source: "secretary" }) },
      ),
    )
    await moEm()
    expect(screen.getByTestId("ket-qua-cuoi-dong").textContent).toBe("Trúng · Ban thư ký quyết · Nguyện vọng 2")
    expect(screen.queryByTestId("cau-hoi-luat-cu")).toBeNull()
  })

  // Máy chủ chỉ trả danh sách câu hỏi rỗng khi lượt kiểm tính theo luật cũ: nói "không có câu nào phải trả lời" là sai.
  it.each([
    ["còn ghi được ⇒ bảo kiểm lại", true, RUN_RULE_OUTDATED_MESSAGE],
    ["không ghi được ⇒ chỉ nêu sự thật", false, RUN_RULE_OUTDATED_FACT],
  ])("lượt kiểm theo luật cũ, %s", async (_ten, canAnswer, cau) => {
    mayChu(chiTiet({ questions: [], can_answer: canAnswer }))
    await moEm()
    expect(screen.getByTestId("cau-hoi-luat-cu").textContent).toBe(cau)
  })

  it("nút tắt: không bấm được, có lý do của máy chủ, trình đọc màn hình đọc được", async () => {
    mayChu(
      chiTiet({
        questions: [questionGia({ options: [optionGia({ enabled: false, blocked_text: "<vì sao không chọn được>" })] })],
      }),
    )
    await moEm()
    const nut = oCau("seat").getByLabelText("Cho trúng")
    expect(nut).toBeDisabled()
    expect(oCau("seat").getByText("<vì sao không chọn được>").id).toBe(nut.getAttribute("aria-describedby"))
    fireEvent.click(nut)
    expect(screen.getByTestId("ghi-seat")).toBeDisabled()
  })

  it("không được trả lời ⇒ chỉ câu hỏi và câu trả lời; nhãn trả lời theo lựa chọn của máy chủ; câu cũ vẫn 'Cần trả lời'", async () => {
    mayChu(
      chiTiet({
        can_answer: false,
        can_adjust: false,
        questions: [questionGia({ answer: { ...TRA_LOI, is_stale: true, stale_reasons: ["row_changed"] } })],
      }),
    )
    await moEm()
    expect(screen.getByTestId("tra-loi-seat")).toHaveTextContent("Đang chọn: Cho trúng")
    expect(screen.getByTestId("tra-loi-seat")).toHaveTextContent("Đã cũ")
    expect(oCau("seat").getByText("Cần trả lời")).toBeInTheDocument()
    expect(oCau("seat").queryByRole("radio")).toBeNull()
    expect(oCau("seat").queryByRole("button")).toBeNull()
  })

  it("thân ghi đúng từng khoá; supersedes_id là dòng CUỐI của em, không phải id câu trả lời đang hiện", async () => {
    mayChu(chiTiet({ last_selection_id: 90, questions: [questionGia({ answer: TRA_LOI })] }))
    const than = nhanGhi()
    await moEm()
    fireEvent.click(oCau("seat").getByLabelText("Xét nguyện vọng kế"))
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "consider_next_choice",
      based_on_row_hash: "c".repeat(64),
      supersedes_id: 90,
      note: null,
      based_on_run_id: 11,
    })
  })

  it("lựa chọn đòi lý do ⇒ nút khoá tới khi có chữ; gửi lý do đã cắt", async () => {
    mayChu(chiTiet({}))
    const than = nhanGhi()
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "   " } })
    expect(screen.getByTestId("ghi-exclude")).toBeDisabled()
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: " <lý do>  " } })
    fireEvent.click(screen.getByTestId("ghi-exclude"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "exclude_this_session",
      based_on_row_hash: "c".repeat(64),
      supersedes_id: null,
      note: "<lý do>",
      based_on_run_id: 11,
    })
  })

  it("'Bỏ lựa chọn' chỉ khi can_clear; thân chỉ gồm câu hỏi và dòng cuối", async () => {
    mayChu(chiTiet({ last_selection_id: 90, questions: [questionGia({ answer: TRA_LOI, can_clear: true }), questionLoaiGia()] }))
    const than = nhanGhi()
    await moEm()
    expect(screen.queryByTestId("bo-chon-exclude")).toBeNull()
    fireEvent.click(screen.getByTestId("bo-chon-seat"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ question: "seat", supersedes_id: 90 })
  })

  it.each([
    ["SELECTION_CHANGED", "selection_changed", 409, SELECTION_CHANGED_RELOADED],
    ["VALIDATION_ERROR", "selection_kind_not_applicable", 400, "<câu nguyên của máy chủ>"],
  ])("máy chủ từ chối %s ⇒ câu hiện ngay dưới nhóm vừa bấm", async (errorCode, reasonCode, status, cau) => {
    mayChu(chiTiet({}))
    nhanGhi(() =>
      HttpResponse.json({ detail: "<câu nguyên của máy chủ>", error_code: errorCode, reason_code: reasonCode }, { status }),
    )
    await moEm()
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    fireEvent.click(screen.getByTestId("ghi-seat"))
    expect(await oCau("seat").findByTestId("loi-seat")).toHaveTextContent(cau)
    expect(screen.queryByTestId("loi-exclude")).toBeNull()
  })

  /** Đường ghi lựa chọn treo tới khi gọi `tuChoi()`, rồi máy chủ trả 409. */
  function ghiTreo(): () => void {
    let tuChoi: () => void = () => undefined
    const cong = new Promise<void>((r) => {
      tuChoi = () => r()
    })
    server.use(
      http.put(EM, async () => {
        await cong
        return HttpResponse.json({ detail: "<x>", error_code: "SELECTION_CHANGED", reason_code: "selection_changed" }, { status: 409 })
      }),
    )
    return () => tuChoi()
  }

  it("đang gửi một câu ⇒ nút ghi của câu khác khoá", async () => {
    mayChu(chiTiet({}))
    const tuChoi = ghiTreo()
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do>" } })
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    expect(screen.getByTestId("ghi-exclude")).toBeEnabled()
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(screen.getByTestId("ghi-exclude")).toBeDisabled())
    tuChoi()
    await waitFor(() => expect(screen.getByTestId("ghi-exclude")).toBeEnabled())
  })

  it("đang gửi ⇒ bấm Esc không đóng khung; bị từ chối thì câu lỗi và lý do đã gõ còn", async () => {
    mayChu(chiTiet({}))
    const tuChoi = ghiTreo()
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do>" } })
    fireEvent.click(screen.getByTestId("ghi-exclude"))
    await waitFor(() => expect(screen.getByTestId("ghi-exclude")).toBeDisabled())
    fireEvent.keyDown(document, { key: "Escape" })
    tuChoi()
    expect(await screen.findByTestId("loi-exclude")).toHaveTextContent(SELECTION_CHANGED_RELOADED)
    expect(screen.getByTestId("ly-do-exclude")).toHaveValue("<lý do>")
    // gửi xong thì đóng được như thường
    await waitFor(() => expect(screen.getByTestId("ghi-exclude")).toBeEnabled())
    fireEvent.keyDown(document, { key: "Escape" })
    await waitFor(() => expect(screen.queryByTestId("khung-ho-so")).toBeNull())
  })

  it("chi tiết em đang tải lại sau khi ghi ⇒ mọi nút ghi khoá", async () => {
    let lan = 0
    mayChu(chiTiet({}))
    server.use(
      http.get(`${RS}/3/members/501`, async () => {
        lan += 1
        if (lan > 1) await delay("infinite")
        return HttpResponse.json(chiTiet({}))
      }),
    )
    nhanGhi()
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do>" } })
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    expect(screen.getByTestId("ghi-exclude")).toBeEnabled()
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(lan).toBe(2))
    await waitFor(() => expect(screen.queryByTestId("loi-seat")).toBeNull())
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByTestId("ghi-exclude")).toBeDisabled()
    expect(screen.getByTestId("bo-mo")).toBeInTheDocument()
  })

  it("trang tải lại lỗi rồi được ⇒ lựa chọn và lý do đang soạn còn nguyên", async () => {
    mayChu(chiTiet({}))
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<đang gõ dở>" } })
    server.use(http.get(`${RS}/3`, () => HttpResponse.json({ detail: "x" }, { status: 429 })))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await screen.findByTestId("lan-xet-loi")
    expect(screen.queryByTestId("khung-ho-so")).toBeNull()
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia())))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("ly-do-exclude")).toHaveValue("<đang gõ dở>")
    expect(oCau("exclude").getByLabelText("Loại khỏi lần này")).toBeChecked()
  })
})

describe("S2 — bỏ em 'Đưa nhầm' và câu báo trước", () => {
  async function boEm(danhDau: boolean): Promise<unknown[]> {
    mayChu(chiTiet(null))
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members/501/remove`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 3 }))
      }),
    )
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    expect(screen.getByText(REMOVE_AS_MISTAKE_HINT)).toBeInTheDocument()
    if (danhDau) fireEvent.click(screen.getByTestId("bo-dua-nham"))
    fireEvent.click(screen.getByTestId("bo-xac-nhan"))
    await waitFor(() => expect(than).toHaveLength(1))
    return than
  }

  it("không đánh dấu ⇒ thân KHÔNG có khoá as_mistake", async () => {
    expect(await boEm(false)).toEqual([{ reason: "<lý do>", version: 2 }])
  })

  it("đánh dấu ⇒ as_mistake true", async () => {
    expect(await boEm(true)).toEqual([{ reason: "<lý do>", version: 2, as_mistake: true }])
  })

  function luaChon(tra: () => Response): () => number {
    let lan = 0
    server.use(
      http.get(`${RS}/3/selections`, () => {
        lan += 1
        return tra()
      }),
    )
    return () => lan
  }

  it.each([
    ["đã có lựa chọn", () => HttpResponse.json({ session_id: 3, latest_run_id: 11, items: [TRA_LOI] })],
    ["tải lỗi", () => HttpResponse.json({ detail: "x" }, { status: 404 })],
  ])("%s ⇒ phần bỏ em và hộp dán đều nhắc; chưa mở thì không hỏi máy chủ", async (_ten, tra) => {
    mayChu(chiTiet(null))
    const dem = luaChon(tra)
    await moEm()
    expect(dem()).toBe(0)
    fireEvent.click(screen.getByTestId("bo-mo"))
    expect(await screen.findByTestId("bao-chon-lai")).toHaveTextContent(RESELECT_ALL_NOTE)
    cleanup()
    mayChu(chiTiet(null))
    luaChon(tra)
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_members"))
    expect(await screen.findByTestId("bao-chon-lai")).toHaveTextContent(RESELECT_ALL_NOTE)
  })

  it("chưa có lựa chọn nào ⇒ không nhắc", async () => {
    mayChu(chiTiet(null))
    const dem = luaChon(() => HttpResponse.json({ session_id: 3, latest_run_id: 11, items: [] }))
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    await waitFor(() => expect(dem()).toBe(1))
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByTestId("bao-chon-lai")).toBeNull()
  })
})
