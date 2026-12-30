/**
 * S2 — khối "Kết quả cuối" ở khung chi tiết em, dựng qua ĐÚNG trang lần xét, máy chủ giả MSW. Dữ liệu giả.
 */
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  CLEAR_SELECTION_QUESTION,
  DRAFT_CHANGED_NOTICE,
  RUN_RULE_OUTDATED_FACT, RUN_RULE_OUTDATED_MESSAGE, SELECTION_KIND_LABEL,
} from "@/lib/review-selections/messages"
import {
  MEMBER_STALE,
  MEMBER_STALE_FACT,
  NOT_WRITTEN,
  RELOAD_FAILED,
  RELOAD_LOADING,
  RESELECT_ALL_NOTE,
  RESELECT_FACT,
  RESELECT_UNSEEN,
  REMOVE_AS_MISTAKE_HINT,
  SELECTION_CHANGED_FACT,
  SELECTION_CHANGED_RELOADED,
} from "@/lib/review-sessions/member-messages"
import { FORBIDDEN_MESSAGE, SESSION_NOT_FOUND_MESSAGE } from "@/lib/review-sessions/messages"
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

function mayChu(detail: Record<string, unknown>, session: Record<string, unknown> = sessionDanhSachGia()) {
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(session)),
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members/501`, () => HttpResponse.json(detail)),
  )
}

const chiTiet = (decision: Record<string, unknown> | null, over: Record<string, unknown> = {}) =>
  memberDetailGia({ row: E9_BANG_DIEM_CHO_CUOI, decision: decision === null ? null : decisionGia(decision), ...over })

async function moEm() {
  const kq = await moTrang()
  fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
  await screen.findByTestId("khung-muc")
  return kq
}

/** Đổi dữ liệu máy chủ rồi tải lại ngầm; chờ tới khi trang đọc xong. */
async function taiLai(detail: Record<string, unknown>, session: Record<string, unknown> = sessionDanhSachGia()) {
  let lan = 0
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(session)),
    http.get(`${RS}/3/members/501`, () => {
      lan += 1
      return HttpResponse.json(detail)
    }),
  )
  await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
  fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
  await waitFor(() => expect(lan).toBeGreaterThan(0))
  await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
  await new Promise((r) => setTimeout(r, 30))
}

/** Mở phần bỏ em thì trang đọc lại lần xét ⇒ nút xác nhận khoá trong lúc ấy. */
async function xacNhanBo() {
  await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
  fireEvent.click(screen.getByTestId("bo-xac-nhan"))
}

const MOI = { based_on_run_id: 12, row_hash: "d".repeat(64), last_selection_id: 91 }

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
  // Bảo kiểm lại hay không thì theo nút chạy kiểm của trang, không theo quyền trả lời câu hỏi: Ban thư ký trả lời được mà không chạy kiểm được.
  it.each([
    ["có nút chạy kiểm ⇒ bảo kiểm lại", {}, false, RUN_RULE_OUTDATED_MESSAGE],
    ["Ban thư ký ⇒ chỉ nêu sự thật", { can_view_runs: false, available_actions: [] }, true, RUN_RULE_OUTDATED_FACT],
  ])("lượt kiểm theo luật cũ, %s", async (_ten, nguoiXem, canAnswer, cau) => {
    mayChu(chiTiet({ rule_outdated: true, questions: [], can_answer: canAnswer }), sessionDanhSachGia(nguoiXem))
    await moEm()
    await waitFor(() => expect(screen.getByTestId("cau-hoi-luat-cu").textContent).toBe(cau))
  })

  it("lượt theo luật cũ mà đã có câu trả lời ⇒ hiện câu ấy để xem, không nút chọn, ô lý do hay nút ghi", async () => {
    const cu = questionGia({ required: false, options: [], can_clear: false, answer: TRA_LOI })
    mayChu(chiTiet({ rule_outdated: true, can_answer: true, questions: [cu] }))
    await moEm()
    expect(screen.getByTestId("cau-hoi-luat-cu").textContent).toBe(RUN_RULE_OUTDATED_MESSAGE)
    expect(screen.getByTestId("tra-loi-seat")).toHaveTextContent(`Đang chọn: ${SELECTION_KIND_LABEL.admit_over_major_quota}`)
    expect(oCau("seat").queryByRole("radio")).toBeNull()
    expect(oCau("seat").queryByRole("textbox")).toBeNull()
    expect(oCau("seat").queryByRole("button")).toBeNull()
  })

  it("questions rỗng mà máy chủ không báo luật cũ ⇒ không câu báo", async () => {
    mayChu(chiTiet({ questions: [] }))
    await moEm()
    expect(screen.queryByTestId("cau-hoi-luat-cu")).toBeNull()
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
    fireEvent.click(screen.getByTestId("bo-chon-seat-dong-y"))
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
    await xacNhanBo()
    await waitFor(() => expect(than).toHaveLength(1))
    return than
  }

  it("không đánh dấu ⇒ thân KHÔNG có khoá as_mistake", async () => {
    expect(await boEm(false)).toEqual([{ reason: "<lý do>", version: 2 }])
  })

  it("đánh dấu ⇒ as_mistake true", async () => {
    expect(await boEm(true)).toEqual([{ reason: "<lý do>", version: 2, as_mistake: true }])
  })

  it("mở phần bỏ em ⇒ đọc lại lần xét: vừa có lựa chọn thì câu báo hiện ngay", async () => {
    mayChu(chiTiet(null))
    await moEm()
    expect(screen.queryByTestId("bao-chon-lai")).toBeNull()
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia({ has_selections: true }))))
    fireEvent.click(screen.getByTestId("bo-mo"))
    expect(await screen.findByTestId("bao-chon-lai")).toHaveTextContent(RESELECT_ALL_NOTE)
  })

  it("lựa chọn đầu tiên có sau khi đã mở phần bỏ em ⇒ chưa gửi, hiện câu báo; bấm lần nữa mới bỏ", async () => {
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
    await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
    // Ghi lựa chọn không tăng `version` ⇒ máy chủ sẽ nhận lệnh bỏ em, không từ chối thay được.
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia({ has_selections: true }))))
    fireEvent.click(screen.getByTestId("bo-xac-nhan"))
    expect(await screen.findByTestId("bo-loi")).toHaveTextContent(RESELECT_UNSEEN)
    expect(await screen.findByTestId("bao-chon-lai")).toBeInTheDocument()
    expect(than).toHaveLength(0)
    expect(screen.getByTestId("bo-ly-do")).toHaveValue("<lý do>")
    await xacNhanBo()
    await waitFor(() => expect(than).toEqual([{ reason: "<lý do>", version: 2 }]))
  })

  it.each([
    ["hết quyền", 403, FORBIDDEN_MESSAGE],
    ["không còn thấy lần xét", 404, SESSION_NOT_FOUND_MESSAGE],
  ])("lượt đọc ngay trước khi bỏ em bị từ chối vì %s ⇒ chưa gửi, câu lỗi nói đúng lý do, không bảo bấm lần nữa", async (_ten, status, cau) => {
    mayChu(chiTiet(null))
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
    let lan = 0
    server.use(
      http.get(`${RS}/3`, () => {
        lan += 1
        return lan === 1 ? HttpResponse.json({ detail: "x" }, { status }) : HttpResponse.json(sessionDanhSachGia())
      }),
    )
    fireEvent.click(screen.getByTestId("bo-xac-nhan")) // gửi `POST remove` là đỏ: ca này không khai handler cho nó
    await waitFor(() => expect(screen.getByTestId("bo-loi").textContent).toBe(cau))
  })

  it.each([
    ["máy chủ báo hỏi quá nhiều", () => HttpResponse.json({ detail: "x" }, { status: 429 })],
    ["mất kết nối", () => HttpResponse.error()],
  ])("chưa gửi vì vừa có lựa chọn, rồi khung em tải lại hỏng (%s) ⇒ không bảo bấm nút đang không có; có nút Tải lại, tải được thì bỏ được", async (_ten, hong) => {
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
    await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
    server.use(
      http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia({ has_selections: true }))),
      http.get(`${RS}/3/members/501`, hong),
    )
    fireEvent.click(screen.getByTestId("bo-xac-nhan"))
    await screen.findByTestId("khung-loi")
    expect(screen.queryByTestId("bo-xac-nhan")).toBeNull()
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(`${NOT_WRITTEN} ${RESELECT_FACT}`)
    expect(screen.getByTestId("bo-loi")).not.toHaveTextContent("lần nữa")
    server.use(http.get(`${RS}/3/members/501`, () => HttpResponse.json(chiTiet(null))))
    await waitFor(() => expect(screen.getByTestId("khung-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("khung-tai-lai"))
    expect(await screen.findByTestId("bo-ly-do")).toHaveValue("<lý do>")
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(RESELECT_UNSEEN)
    expect(screen.getByTestId("bao-chon-lai")).toBeInTheDocument()
    expect(than).toHaveLength(0)
    await xacNhanBo()
    await waitFor(() => expect(than).toEqual([{ reason: "<lý do>", version: 2 }]))
  })

  /** Đếm mọi lệnh gọi tới danh sách lựa chọn: màn không được gọi nữa. */
  function demDanhSach(): () => number {
    let lan = 0
    server.use(
      http.get(`${RS}/3/selections`, () => {
        lan += 1
        return HttpResponse.json({ session_id: 3, latest_run_id: 11, items: [] })
      }),
    )
    return () => lan
  }

  it.each([
    ["đã có lựa chọn", true, true],
    ["chưa có", false, false],
    ["máy chủ chưa trả khoá", undefined, true],
  ])("%s ⇒ phần bỏ em và hộp dán theo cờ của lần xét, không gọi danh sách lựa chọn", async (_ten, co, nhac) => {
    const dung = () => {
      mayChu(chiTiet(null))
      const than: Record<string, unknown> = sessionDanhSachGia({ has_selections: co })
      if (co === undefined) delete than.has_selections
      server.use(http.get(`${RS}/3`, () => HttpResponse.json(than)))
    }
    const kiem = async () => {
      await new Promise((r) => setTimeout(r, 50))
      if (nhac) expect(screen.getByTestId("bao-chon-lai")).toHaveTextContent(RESELECT_ALL_NOTE)
      else expect(screen.queryByTestId("bao-chon-lai")).toBeNull()
    }
    const dem = demDanhSach()
    dung()
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    await kiem()
    cleanup()
    dung()
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_members"))
    await screen.findByTestId("dan-ma")
    await kiem()
    expect(dem()).toBe(0)
  })
})

describe("bản soạn giữ mốc lúc bắt đầu soạn", () => {
  it("câu của Ban thư ký: dữ liệu đổi ⇒ khoá, giữ chữ; 'Đã xem' rồi mới gửi, mang mốc mới", async () => {
    mayChu(chiTiet({}))
    const than = nhanGhi()
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do>" } })
    expect(screen.queryByTestId("doi-exclude")).toBeNull()
    await taiLai(chiTiet(MOI))
    expect(screen.getByTestId("doi-exclude")).toHaveTextContent(DRAFT_CHANGED_NOTICE)
    expect(screen.getByTestId("ghi-exclude")).toBeDisabled()
    fireEvent.click(screen.getByTestId("ghi-exclude"))
    // gõ thêm không làm bản soạn nhận mốc mới
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do> thêm" } })
    expect(screen.getByTestId("ghi-exclude")).toBeDisabled()
    expect(than).toHaveLength(0)
    fireEvent.click(screen.getByTestId("doi-exclude-da-xem"))
    expect(screen.queryByTestId("doi-exclude")).toBeNull()
    fireEvent.click(screen.getByTestId("ghi-exclude"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      kind: "exclude_this_session",
      based_on_row_hash: "d".repeat(64),
      supersedes_id: 91,
      note: "<lý do> thêm",
      based_on_run_id: 12,
    })
  })

  /** Ghi câu "chỗ" xong, máy chủ trả dòng 55; lượt đọc sau đó thấy dòng cuối là `dongCuoi`. */
  async function ghiMotCauTrongHai(dongCuoi: number) {
    mayChu(chiTiet({}))
    const than: Record<string, unknown>[] = []
    server.use(
      http.put(EM, async ({ request }) => {
        than.push((await request.json()) as Record<string, unknown>)
        server.use(http.get(`${RS}/3/members/501`, () => HttpResponse.json(chiTiet({ last_selection_id: dongCuoi }))))
        return HttpResponse.json(TRA_LOI)
      }),
    )
    await moEm()
    fireEvent.click(oCau("exclude").getByLabelText("Loại khỏi lần này"))
    fireEvent.change(screen.getByTestId("ly-do-exclude"), { target: { value: "<lý do>" } })
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(than).toHaveLength(1))
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    await new Promise((r) => setTimeout(r, 50))
    return than
  }

  it("chính mình vừa ghi một câu ⇒ bản soạn câu kia gửi được ngay với supersedes_id mới", async () => {
    const than = await ghiMotCauTrongHai(TRA_LOI.id)
    expect(screen.queryByTestId("doi-exclude")).toBeNull()
    fireEvent.click(screen.getByTestId("ghi-exclude"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than[1]).toMatchObject({ kind: "exclude_this_session", supersedes_id: TRA_LOI.id })
  })

  it("người khác ghi xen ngay sau ⇒ bản soạn câu kia phải xem lại", async () => {
    await ghiMotCauTrongHai(TRA_LOI.id + 1)
    expect(screen.getByTestId("doi-exclude")).toBeInTheDocument()
    expect(screen.getByTestId("ghi-exclude")).toBeDisabled()
  })

  it("'Bỏ lựa chọn' hai bước: hỏi lại tại chỗ, 'Không bỏ' thì thôi, dữ liệu đổi thì câu hỏi tự đóng", async () => {
    const coCau = (over: Record<string, unknown>) =>
      chiTiet({ last_selection_id: 90, questions: [questionGia({ answer: TRA_LOI, can_clear: true })], ...over })
    mayChu(coCau({}))
    const than = nhanGhi()
    await moEm()
    fireEvent.click(screen.getByTestId("bo-chon-seat"))
    expect(screen.getByTestId("bo-chon-seat-hoi")).toHaveTextContent(CLEAR_SELECTION_QUESTION)
    expect(screen.queryByTestId("bo-chon-seat")).toBeNull()
    fireEvent.click(screen.getByTestId("bo-chon-seat-khong"))
    expect(screen.queryByTestId("bo-chon-seat-hoi")).toBeNull()
    fireEvent.click(screen.getByTestId("bo-chon-seat"))
    await taiLai(coCau({ last_selection_id: 92 }))
    expect(screen.queryByTestId("bo-chon-seat-hoi")).toBeNull()
    expect(than).toHaveLength(0)
    fireEvent.click(screen.getByTestId("bo-chon-seat"))
    fireEvent.click(screen.getByTestId("bo-chon-seat-dong-y"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ question: "seat", supersedes_id: 92 })
  })

  it("bỏ em: lần xét đổi giữa chừng ⇒ khoá tới khi xem lại, rồi gửi version mới", async () => {
    mayChu(chiTiet(null))
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members/501/remove`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 4 }))
      }),
    )
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    await taiLai(chiTiet(null), sessionDanhSachGia({ version: 3 }))
    expect(screen.getByTestId("doi-bo")).toBeInTheDocument()
    expect(screen.getByTestId("bo-xac-nhan")).toBeDisabled()
    expect(screen.getByTestId("bo-ly-do")).toHaveValue("<lý do>")
    expect(than).toHaveLength(0)
    fireEvent.click(screen.getByTestId("doi-bo-da-xem"))
    await xacNhanBo()
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ reason: "<lý do>", version: 3 })
  })
})

describe("câu lỗi ghi sống cùng bản soạn, chỉ nói 'đã tải' khi đã tải", () => {
  const TU_CHOI = () =>
    HttpResponse.json({ detail: "<x>", error_code: "SELECTION_CHANGED", reason_code: "selection_changed" }, { status: 409 })

  async function ghiBiTuChoi(docLai: () => Response | Promise<Response>) {
    mayChu(chiTiet({}))
    server.use(
      http.put(EM, () => {
        server.use(http.get(`${RS}/3/members/501`, docLai))
        return TU_CHOI()
      }),
    )
    await moEm()
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    fireEvent.click(screen.getByTestId("ghi-seat"))
  }

  it("lượt tải lại đang chạy ⇒ 'Đang tải bản mới…', chưa nói đã tải", async () => {
    await ghiBiTuChoi(async () => {
      await delay("infinite")
      return HttpResponse.json({})
    })
    const loi = await screen.findByTestId("loi-seat")
    await waitFor(() => expect(loi).toHaveTextContent(`${SELECTION_CHANGED_FACT} ${RELOAD_LOADING}`))
    expect(loi).not.toHaveTextContent("Đã tải")
  })

  it("lượt tải lại hỏng ⇒ câu 409 vẫn còn ngoài phần lỗi của khung; tải lại được thì mới nói đã tải", async () => {
    await ghiBiTuChoi(() => HttpResponse.json({ detail: "x" }, { status: 429 }))
    await screen.findByTestId("khung-loi")
    const loi = await screen.findByTestId("loi-seat")
    await waitFor(() => expect(loi).toHaveTextContent(`${SELECTION_CHANGED_FACT} ${RELOAD_FAILED}`))
    expect(loi).not.toHaveTextContent("Đã tải")
    expect(screen.queryByTestId("loi-seat-tai-lai")).toBeNull() // một nút Tải lại, ở câu lỗi của khung
    server.use(http.get(`${RS}/3/members/501`, () => HttpResponse.json(chiTiet({}))))
    fireEvent.click(screen.getByTestId("khung-tai-lai"))
    await waitFor(() => expect(screen.getByTestId("loi-seat")).toHaveTextContent(SELECTION_CHANGED_RELOADED))
    expect(screen.queryByTestId("khung-loi")).toBeNull()
    expect(screen.queryByTestId("loi-seat-tai-lai")).toBeNull()
  })

  it.each([
    ["không còn được trả lời", { can_answer: false }],
    ["không còn lựa chọn nào", { questions: [questionGia({ options: [] })] }],
  ])("bị từ chối rồi %s ⇒ câu hỏi còn đó nhưng câu từ chối không bảo chọn lại", async (_ten, sau) => {
    await ghiBiTuChoi(() => HttpResponse.json(chiTiet(sau)))
    await waitFor(() => expect(screen.queryByTestId("ghi-seat")).toBeNull())
    expect(screen.getByTestId("cau-hoi-seat")).toBeInTheDocument()
    expect(screen.getByTestId("loi-seat")).toHaveTextContent(`${NOT_WRITTEN} ${SELECTION_CHANGED_FACT}`)
  })

  it("bị từ chối rồi mọi lựa chọn đều tắt ⇒ lý do bị tắt vẫn hiện, câu từ chối không bảo chọn lại", async () => {
    const tat = optionGia({ enabled: false, blocked_text: "<vì sao tắt>" })
    await ghiBiTuChoi(() => HttpResponse.json(chiTiet({ questions: [questionGia({ options: [tat] })] })))
    expect(await screen.findByText("<vì sao tắt>")).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId("loi-seat").textContent).toBe(`${NOT_WRITTEN} ${SELECTION_CHANGED_FACT}`))
  })

  it("câu hỏi không còn sau khi bị từ chối ⇒ câu từ chối còn ở cuối khung, không bảo chọn lại", async () => {
    await ghiBiTuChoi(() => HttpResponse.json(chiTiet({ questions: [questionLoaiGia()], seat_ties: [] })))
    await waitFor(() => expect(screen.queryByTestId("cau-hoi-seat")).toBeNull())
    await waitFor(() => expect(screen.getByTestId("loi-seat")).toHaveTextContent(`${NOT_WRITTEN} ${SELECTION_CHANGED_FACT}`))
  })

  it("gửi lại ⇒ câu lỗi cũ xoá đi", async () => {
    await ghiBiTuChoi(() => HttpResponse.json(chiTiet({})))
    await waitFor(() => expect(screen.getByTestId("loi-seat")).toHaveTextContent(SELECTION_CHANGED_RELOADED))
    nhanGhi()
    await waitFor(() => expect(screen.getByTestId("ghi-seat")).toBeEnabled())
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(screen.queryByTestId("loi-seat")).toBeNull())
  })

  /** Bấm bỏ em, máy chủ từ chối vì lần xét đã đổi; lượt đọc em sau đó là `docLai`. */
  async function boBiTuChoi(docLai: () => Response | Promise<Response>) {
    mayChu(chiTiet(null))
    server.use(
      http.post(`${RS}/3/members/501/remove`, () => {
        server.use(http.get(`${RS}/3/members/501`, docLai))
        return HttpResponse.json(
          { detail: "<x>", error_code: "REVIEW_SESSION_STALE", reason_code: "review_session_stale" },
          { status: 409 },
        )
      }),
    )
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    await xacNhanBo()
    await screen.findByTestId("bo-loi")
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
  }

  it("bỏ em bị 409 ⇒ đọc lại cả em này; em chưa đọc xong thì chưa nói đã tải bản mới", async () => {
    await boBiTuChoi(async () => {
      await delay("infinite")
      return HttpResponse.json({})
    })
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(`${MEMBER_STALE_FACT} ${RELOAD_LOADING}`)
    expect(screen.getByTestId("bo-xac-nhan")).toBeDisabled()
  })

  it("bỏ em bị 409 mà máy chủ thôi cho bỏ ⇒ câu từ chối còn, không bảo bấm nút đã mất", async () => {
    await boBiTuChoi(() => HttpResponse.json(chiTiet(null, { item: memberGia({ can_remove: false }) })))
    await waitFor(() => expect(screen.queryByTestId("bo-xac-nhan")).toBeNull())
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(`${NOT_WRITTEN} ${MEMBER_STALE_FACT}`)
  })

  it("bỏ em bị 409 rồi khung em tải lại hỏng ⇒ nói chưa tải được, một nút Tải lại; tải được thì lý do còn", async () => {
    await boBiTuChoi(() => HttpResponse.json({ detail: "x" }, { status: 429 }))
    await screen.findByTestId("khung-loi")
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(`${MEMBER_STALE_FACT} ${RELOAD_FAILED}`)
    expect(screen.queryByTestId("bo-loi-tai-lai")).toBeNull()
    server.use(http.get(`${RS}/3/members/501`, () => HttpResponse.json(chiTiet(null))))
    fireEvent.click(screen.getByTestId("khung-tai-lai"))
    expect(await screen.findByTestId("bo-ly-do")).toHaveValue("<lý do>")
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(MEMBER_STALE)
  })

  it("bỏ em bị 409 rồi trang tải lại lỗi ⇒ câu từ chối hiện ngay ở trang lỗi; trang được lại thì câu lỗi và lý do còn", async () => {
    mayChu(chiTiet(null))
    server.use(
      http.post(`${RS}/3/members/501/remove`, () => {
        server.use(http.get(`${RS}/3`, () => HttpResponse.json({ detail: "x" }, { status: 429 })))
        return HttpResponse.json(
          { detail: "<x>", error_code: "REVIEW_SESSION_STALE", reason_code: "review_session_stale" },
          { status: 409 },
        )
      }),
    )
    await moEm()
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    await xacNhanBo()
    await screen.findByTestId("lan-xet-loi")
    expect(screen.getByTestId("bo-loi")).toHaveTextContent(`${MEMBER_STALE_FACT} ${RELOAD_FAILED}`)
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia())))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("bo-ly-do")).toHaveValue("<lý do>")
    await waitFor(() => expect(screen.getByTestId("bo-loi")).toHaveTextContent(MEMBER_STALE))
  })
})

describe("khoá theo thao tác của CHÍNH lần xét", () => {
  it("một thao tác ghi của màn khác đang treo ⇒ khung vẫn ghi và đóng được", async () => {
    mayChu(chiTiet({}))
    const than = nhanGhi()
    const { queryClient } = await moEm()
    void queryClient
      .getMutationCache()
      .build(queryClient, { mutationKey: ["man-khac"], mutationFn: () => new Promise(() => undefined) })
      .execute(undefined)
    void queryClient
      .getMutationCache()
      .build(queryClient, { mutationKey: ["review-session-write", 4], mutationFn: () => new Promise(() => undefined) })
      .execute(undefined)
    await new Promise((r) => setTimeout(r, 50))
    fireEvent.click(oCau("seat").getByLabelText("Cho trúng"))
    expect(screen.getByTestId("ghi-seat")).toBeEnabled()
    fireEvent.click(screen.getByTestId("ghi-seat"))
    await waitFor(() => expect(than).toHaveLength(1))
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    await new Promise((r) => setTimeout(r, 50))
    fireEvent.keyDown(document, { key: "Escape" })
    await waitFor(() => expect(screen.queryByTestId("khung-ho-so")).toBeNull())
  })
})
