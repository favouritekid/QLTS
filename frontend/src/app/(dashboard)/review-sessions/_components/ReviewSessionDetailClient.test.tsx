/**
 * GĐ2-B F1 — M2 chi tiết lần xét + M7 huỷ, dựng qua ĐÚNG `[sessionId]/page.tsx` (máy chủ giả MSW theo hình HĐ4 §3.1, QueryClient
 * mang mặc định thật của ứng dụng).
 *
 * Khoá (thiết kế §3.3, §3.8, §6.2 F1; đính chính 2 §1):
 *  - id trên URL kiểm dạng ở trang (sai ⇒ 404 của Next);
 *  - đầu trang "Lần xét số N — năm Y — Đợt"; trạng thái lạ ⇒ chữ máy chủ; băng cảnh báo CHỈ theo cờ máy chủ;
 *  - thanh nút CHỈ theo `available_actions` (`[]` ⇒ không nút; giá trị lạ bỏ qua) — biến thể phá: vẽ nút theo `status === "draft"`
 *    ⇒ ca "trạng thái nháp mà máy chủ không cho huỷ" ĐỎ;
 *  - tải lại lỗi (429) ⇒ hiện LỖI, không vẽ dữ liệu cũ;
 *  - huỷ: lý do trắng / quá 1000 ký tự ⇒ khoá nút; gửi `version` của E3 + lý do đã cắt khoảng trắng; 409 STALE ⇒ GIỮ lý do, E3 tải
 *    lại, đóng hộp xem lại rồi mở lại mới gửi được, `version` MỚI; 409 NOT_DRAFT ⇒ đóng hộp + câu máy chủ; 503 đóng băng; 422;
 *    bị từ chối mà máy chủ thôi cho huỷ ⇒ câu ấy còn trên trang tới khi bấm Đóng; mất kết nối ⇒ "chưa rõ", E3 tải lại
 *    (đã huỷ thì hộp tự đóng vì máy chủ thôi trả `cancel`).
 * Dữ liệu giả.
 */
import { QueryClientProvider } from "@tanstack/react-query"
import { act, fireEvent, screen, waitFor } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { toast } from "sonner"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  CANCEL_DONE,
  CANCEL_REASON_INVALID,
  CANCEL_STALE,
  CANCELLED_FLOORS_NOTE,
  CANCELLED_NOTE,
  CONFIG_CHANGED_BANNER,
  CONFIG_CHANGED_FACT,
  FROZEN_MESSAGE,
  LOCKED_BANNER,
  NETWORK_DOWN,
  NO_DONE_RUN,
  RATE_LIMITED_MESSAGE,
  REVIEW_DRAFT_NOTE,
  SESSION_NOT_FOUND_MESSAGE,
  quotaTableDraftBanner,
  readFailedMessage,
  writeUncertainMessage,
} from "@/lib/review-sessions/messages"
import { MEMBER_STALE_FACT, RELOAD_FAILED } from "@/lib/review-sessions/member-messages"
import { reviewSessionKeys } from "@/lib/hooks/use-review-sessions"
import { useAuthStore } from "@/lib/stores/auth.store"
import { mocCoMenu, nguoiThu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import { RS, pageGia, runSummaryGia, sessionDaHuyGia, sessionGia, truocS1Gia } from "@/test/mocks/review-sessions-data"
import { renderApp } from "@/test/review-sessions-render"
import { resolveServerTree } from "@/test/server-component"

import ReviewSessionDetailPage from "../[sessionId]/page"

const { push, replace, notFound } = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND")
  }),
}))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  usePathname: () => "/review-sessions/3",
  notFound,
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

// Lượt L2 (A18): liên kết "Bảng chỉ tiêu năm" ở đầu trang đi qua cổng menu (`NavGatedLink` → chuỗi lọc vai → cờ → quyền máy
// chủ) ⇒ mọi lần dựng trang hỏi ba API cờ menu (chưa có handler mặc định) — đặt đáp "cờ tắt" để không có request rò.
beforeEach(() => {
  mocCoMenu()
})
afterEach(() => {
  server.resetHandlers()
  useAuthStore.setState({ user: null })
})

async function moChiTiet(id = "3") {
  return renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: id }) })))
}

/** E3 giả: lần gọi thứ n trả `chuoi[n-1]` (hết chuỗi ⇒ phần tử cuối). Trả bộ đếm. */
function mayChuE3(chuoi: (() => Response | Promise<Response>)[]): { lan: number } {
  const dem = { lan: 0 }
  server.use(
    http.get(`${RS}/3`, () => {
      dem.lan += 1
      return chuoi[Math.min(dem.lan, chuoi.length) - 1]()
    }),
  )
  return dem
}

const json = (body: Record<string, unknown>, status = 200) => () => HttpResponse.json(body, { status })

// Chặn request rò (đối chiếu CI F4; quyết định điều phối 25-11): request không handler ⇒ ghi lại, máy giả trả 500 (KHÔNG ra mạng), ca ĐỎ ở cuối ca (src/test/setup.ts).
chanRequestRo()

describe("M2 — trang chi tiết: id trên URL", () => {
  it.each(["abc", "0", "__placeholder__", "1234567890", "-3"])("id %j ⇒ 404 của Next (không gọi máy chủ)", async (id) => {
    const dem = mayChuE3([json(sessionGia())])
    await expect(resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: id }) }))).rejects.toThrow(
      "NEXT_NOT_FOUND",
    )
    expect(dem.lan).toBe(0)
  })
})

describe("M2 — đầu trang, băng cảnh báo", () => {
  it("đầu trang 'Lần xét số N — năm Y — Đợt' + trạng thái + bảng chỉ tiêu + người tạo; liên kết bảng chỉ tiêu ?year=", async () => {
    // Lượt L2 (A18): liên kết chỉ là `Link` khi mục "Bảng chỉ tiêu năm" đang hiện trong menu ⇒ người trong kho phiên là Admin
    // (KHÔNG đặt `isAuthenticated` ⇒ `useAuth` không hỏi `/users/me`); menu máy chủ = handler mặc định (đủ bản kê) ⇒ chờ menu.
    useAuthStore.setState({ user: nguoiThu(1, "admin") })
    mayChuE3([json(sessionGia())])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-tieu-de")).toHaveTextContent("Lần xét số 3 — năm 2026 — Đợt 2")
    expect(screen.getByTestId("lan-xet-trang-thai")).toHaveTextContent("Nháp")
    expect(screen.getByTestId("lan-xet-bang-chi-tieu")).toHaveTextContent("Bảng chỉ tiêu năm: Đã khoá (phiên bản 2)")
    expect(await screen.findByTestId("lan-xet-lien-ket-bang-chi-tieu")).toHaveAttribute("href", "/quota-tables?year=2026")
    expect(screen.getByTestId("lan-xet-tao")).toHaveTextContent("Tạo bởi Người dùng #1")
    expect(screen.getByTestId("lan-xet-so-san")).toHaveTextContent("1")
    expect(screen.queryByTestId("bang-cau-hinh-doi")).toBeNull()
    expect(screen.queryByTestId("bang-chi-tieu-nhap")).toBeNull()
  })

  it("trạng thái lạ ⇒ chữ máy chủ", async () => {
    mayChuE3([json(sessionGia({ status: "trang_thai_moi", available_actions: [] }))])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-trang-thai")).toHaveTextContent("trang_thai_moi")
  })

  it("băng 'Cấu hình đã đổi' khi máy chủ trả cờ; băng bảng chỉ tiêu nháp khi quota_table.status = draft", async () => {
    mayChuE3([
      json(
        sessionGia({
          latest_run: runSummaryGia({ config_changed_since_run: true }),
          quota_table: { status: "draft", version: 1, quota_fingerprint: "a".repeat(64) },
        }),
      ),
    ])
    await moChiTiet()
    expect(await screen.findByTestId("bang-cau-hinh-doi")).toHaveTextContent(CONFIG_CHANGED_BANNER)
    expect(screen.getByTestId("bang-chi-tieu-nhap")).toHaveTextContent(quotaTableDraftBanner(2026))
  })

  it("R20 / R24: lượt mới nhất theo luật cũ (latest_run.rule_outdated) ⇒ băng câu đã duyệt; cờ false / vắng ⇒ không băng", async () => {
    // Biến thể phá: băng đọc cờ khác (vd `config_changed_since_run`) hoặc bị bỏ ⇒ ĐỎ.
    mayChuE3([json(sessionGia({ latest_run: runSummaryGia({ rule_outdated: true }) }))])
    await moChiTiet()
    expect(await screen.findByTestId("bang-luat-cu")).toHaveTextContent("Kết quả của lần xét này được tính theo luật xét cũ — chạy kiểm hồ sơ lại rồi mới chọn.")
    expect(screen.queryByTestId("bang-cau-hinh-doi")).toBeNull()
  })

  it("R20: latest_run không mang rule_outdated (máy chủ cũ) ⇒ không băng luật cũ", async () => {
    mayChuE3([json(truocS1Gia(sessionGia(), ["rule_outdated"]))])
    await moChiTiet()
    await screen.findByTestId("lan-xet-so-san")
    expect(screen.queryByTestId("bang-luat-cu")).toBeNull()
  })

  it("lần xét đã huỷ, lượt theo luật cũ ⇒ KHÔNG băng bảo kiểm lại", async () => {
    // Biến thể phá: băng chỉ hỏi cờ `rule_outdated`, không hỏi trạng thái ⇒ ĐỎ.
    mayChuE3([json(sessionDaHuyGia({ latest_run: runSummaryGia({ rule_outdated: true }) }))])
    await moChiTiet()
    await screen.findByTestId("bang-da-huy")
    expect(screen.queryByTestId("bang-luat-cu")).toBeNull()
  })

  it("chưa có lượt xong ⇒ 'Chưa có lượt kiểm nào xong.'", async () => {
    mayChuE3([json(sessionGia({ latest_run: null, latest_done_run_id: null }))])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-chua-luot-xong")).toHaveTextContent(NO_DONE_RUN)
  })

  it("đã huỷ ⇒ câu giải phóng sàn + người huỷ + lý do; KHÔNG nút nào", async () => {
    mayChuE3([json(sessionDaHuyGia())])
    await moChiTiet()
    expect(await screen.findByTestId("bang-da-huy")).toHaveTextContent(CANCELLED_FLOORS_NOTE)
    expect(screen.getByTestId("lan-xet-huy")).toHaveTextContent("Huỷ bởi Người dùng #1")
    expect(screen.getByTestId("lan-xet-huy")).toHaveTextContent("Lý do: <lý do>")
    expect(screen.queryByTestId("thanh-nut")).toBeNull()
  })

  it("đã huỷ, người không xem được lượt kiểm ⇒ băng không chỉ sang lượt kiểm", async () => {
    mayChuE3([json(sessionDaHuyGia({ can_view_runs: false }))])
    await moChiTiet()
    expect((await screen.findByTestId("bang-da-huy")).textContent).toBe(CANCELLED_NOTE)
  })

  it("S3 (phụ lục S3/S7): 'Tạo bởi' / 'Huỷ bởi' hiện HỌ TÊN của ĐÚNG người ở từng cột (hai người khác nhau)", async () => {
    // Biến thể phá: lẫn cột (huỷ lấy tên người tạo) hoặc bỏ tên ⇒ ĐỎ.
    mayChuE3([
      json(
        sessionDaHuyGia({
          created_by_full_name: "Người Tạo Giả",
          cancelled_by_user_id: 2,
          cancelled_by_full_name: "Người Huỷ Giả",
        }),
      ),
    ])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-tao")).toHaveTextContent("Tạo bởi Người Tạo Giả")
    expect(screen.getByTestId("lan-xet-huy")).toHaveTextContent("Huỷ bởi Người Huỷ Giả")
    expect(screen.getByTestId("lan-xet-huy")).not.toHaveTextContent("Người Tạo Giả")
  })
})

/**
 * Mục 43 (kế hoạch menu + P2 §4.1) — băng / nhãn "cấu hình đã đổi" qua MỘT chỗ quyết `configChangedNotice`:
 *  K43-1 lần xét đã huỷ (huỷ tăng `version` ⇒ cờ máy chủ luôn bật) ⇒ KHÔNG băng, KHÔNG nhãn ở lượt gần nhất lẫn danh sách lượt;
 *  K43-2 cờ bật + có `run_evaluate` ⇒ câu cũ bảo bấm "Kiểm hồ sơ" (ca "băng 'Cấu hình đã đổi' khi máy chủ trả cờ" ở trên);
 *  K43-3 cờ bật, chưa huỷ, KHÔNG có `run_evaluate` ⇒ câu chỉ nêu sự thật, không chữ "Kiểm hồ sơ".
 * Biến thể phá: gỡ cổng ⇒ K43-1 ĐỎ; cổng chỉ theo `status` ⇒ K43-3 ĐỎ; cổng chỉ theo `available_actions` ⇒ K43-1 ĐỎ.
 */
describe("Mục 43 — băng 'cấu hình đã đổi' trên lần xét đã huỷ", () => {
  it("K43-1: lần xét đã huỷ, cờ máy chủ bật ⇒ KHÔNG băng, KHÔNG nhãn 'Cấu hình đã đổi' ở lượt gần nhất", async () => {
    mayChuE3([json(sessionDaHuyGia({ latest_run: runSummaryGia({ config_changed_since_run: true }) }))])
    await moChiTiet()
    expect(await screen.findByTestId("bang-da-huy")).toHaveTextContent(CANCELLED_FLOORS_NOTE)
    expect(screen.queryByTestId("bang-cau-hinh-doi")).toBeNull()
    expect(screen.queryByTestId("lan-xet-luot-cau-hinh-doi")).toBeNull()
    expect(screen.queryByText(/Kiểm hồ sơ/)).toBeNull()
  })

  it("K43-1 (danh sách lượt — nhánh anh em): lần xét đã huỷ ⇒ dòng lượt mang cờ KHÔNG nhãn 'Cấu hình đã đổi'", async () => {
    mayChuE3([json(sessionDaHuyGia({ latest_run: runSummaryGia({ id: 12, config_changed_since_run: true }) }))])
    server.use(http.get(`${RS}/3/runs`, () => HttpResponse.json(pageGia([runSummaryGia({ id: 12, config_changed_since_run: true })]))))
    await moChiTiet()
    fireEvent.click(await screen.findByTestId("luot-kiem-mo"))
    expect(await screen.findByTestId("luot-12")).toBeInTheDocument()
    expect(screen.queryByTestId("luot-12-cau-hinh-doi")).toBeNull()
  })

  it("K43-3: chưa huỷ, cờ bật, máy chủ KHÔNG trả run_evaluate ⇒ câu chỉ nêu sự thật, không bảo bấm 'Kiểm hồ sơ'", async () => {
    mayChuE3([
      json(sessionGia({ available_actions: ["cancel"], latest_run: runSummaryGia({ config_changed_since_run: true }) })),
    ])
    await moChiTiet()
    const bang = await screen.findByTestId("bang-cau-hinh-doi")
    expect(bang).toHaveTextContent(CONFIG_CHANGED_FACT)
    expect(bang.textContent).not.toMatch(/Kiểm hồ sơ|Bấm/)
    // nhãn ở lượt gần nhất vẫn hiện (cờ thật, chưa huỷ)
    expect(screen.getByTestId("lan-xet-luot-cau-hinh-doi")).toBeInTheDocument()
  })
})

describe("M2 — thanh nút CHỈ theo available_actions", () => {
  it.each([
    { ten: "đủ ba", actions: ["edit_floors", "run_evaluate", "cancel"], nut: ["nut-edit_floors", "nut-run_evaluate", "nut-cancel"] },
    { ten: "rỗng ⇒ không nút", actions: [], nut: [] },
    { ten: "giá trị lạ bỏ qua", actions: ["cancel", "lock"], nut: ["nut-cancel"] },
    { ten: "nháp mà máy chủ không cho huỷ", actions: ["edit_floors"], nut: ["nut-edit_floors"] },
  ])("$ten", async ({ actions, nut }) => {
    mayChuE3([json(sessionGia({ status: "draft", available_actions: actions }))])
    await moChiTiet()
    await screen.findByTestId("lan-xet-tieu-de")
    const co = ["nut-edit_floors", "nut-run_evaluate", "nut-cancel"].filter((t) => screen.queryByTestId(t) !== null)
    expect(co).toEqual(nut)
    if (nut.length === 0) expect(screen.queryByTestId("thanh-nut")).toBeNull()
  })

  it("'Sửa điểm sàn' bấm được (F2); 'Kiểm hồ sơ' bấm được (F3); 'Huỷ lần xét' bấm được", async () => {
    mayChuE3([json(sessionGia())])
    await moChiTiet()
    expect(await screen.findByTestId("nut-edit_floors")).toBeEnabled()
    expect(screen.getByTestId("nut-run_evaluate")).toBeEnabled()
    expect(screen.getByTestId("nut-cancel")).toBeEnabled()
  })

  it("E3 đang tải lại ⇒ khoá nút ghi (thao tác kế phải dùng version mới)", async () => {
    mayChuE3([
      json(sessionGia()),
      async () => {
        await delay("infinite")
        return HttpResponse.json(sessionGia())
      },
    ])
    await moChiTiet()
    expect(await screen.findByTestId("nut-cancel")).toBeEnabled()
    expect(screen.getByTestId("nut-edit_floors")).toBeEnabled()
    fireEvent.click(screen.getAllByTestId("lan-xet-tai-lai")[0])
    await waitFor(() => expect(screen.getByTestId("nut-cancel")).toBeDisabled())
    // F2: "Sửa điểm sàn" cũng là nút ghi ⇒ cùng khoá (biến thể phá: bỏ `busy` khỏi `disabled` của nút ⇒ ĐỎ).
    expect(screen.getByTestId("nut-edit_floors")).toBeDisabled()
    // F3: "Kiểm hồ sơ" gửi `version` của E3 ⇒ cùng khoá khi E3 đang tải lại.
    expect(screen.getByTestId("nut-run_evaluate")).toBeDisabled()
    expect(screen.getByTestId("lan-xet-dang-tai-lai")).toBeInTheDocument()
  })
})

describe("M2 — lỗi tải", () => {
  it("404 ⇒ câu 'Không tìm thấy lần xét (hoặc bạn không có quyền xem).' + liên kết về danh sách", async () => {
    mayChuE3([json({ reason_code: "review_session_not_found", detail: "x", error_code: "RESOURCE_NOT_FOUND" }, 404)])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-loi")).toHaveTextContent(SESSION_NOT_FOUND_MESSAGE)
    expect(screen.getByTestId("ve-danh-sach")).toHaveAttribute("href", "/review-sessions")
  })

  it("đính chính 2 §1: tải lại bị 429 sau khi đã có dữ liệu ⇒ hiện LỖI, KHÔNG vẽ đầu trang / nút cũ", async () => {
    // Biến thể phá: đọc `data` trước `isError` ⇒ đầu trang cũ còn ⇒ ĐỎ.
    mayChuE3([json(sessionGia()), json({ detail: "Rate limit exceeded" }, 429)])
    await moChiTiet()
    await screen.findByTestId("lan-xet-tieu-de")
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("lan-xet-loi")).toHaveTextContent(RATE_LIMITED_MESSAGE)
    expect(screen.queryByTestId("lan-xet-tieu-de")).toBeNull()
    expect(screen.queryByTestId("nut-cancel")).toBeNull()
  })
})

// ═══════════════════════════════════════ M7 — huỷ ═══════════════════════════════════════
function mayChuHuy(tra: () => Response): unknown[] {
  const than: unknown[] = []
  server.use(
    http.post(`${RS}/3/cancel`, async ({ request }) => {
      than.push(await request.json())
      return tra()
    }),
  )
  return than
}

async function moHopHuy() {
  fireEvent.click(await screen.findByTestId("nut-cancel"))
  return screen.findByTestId("hop-huy-lan-xet")
}

const goLyDo = (s: string) => fireEvent.change(screen.getByTestId("huy-ly-do"), { target: { value: s } })

describe("M7 — huỷ lần xét", () => {
  it("lý do trắng ⇒ khoá nút; có chữ ⇒ mở; quá 1000 ký tự ⇒ khoá; đúng 1000 ⇒ mở", async () => {
    mayChuE3([json(sessionGia())])
    await moChiTiet()
    await moHopHuy()
    const nut = screen.getByTestId("huy-xac-nhan")
    expect(nut).toBeDisabled()
    goLyDo("   \n  ")
    expect(nut).toBeDisabled()
    goLyDo("lý do")
    expect(nut).toBeEnabled()
    goLyDo("ạ".repeat(1001))
    expect(nut).toBeDisabled()
    goLyDo(`  ${"ạ".repeat(1000)}  `)
    expect(nut).toBeEnabled()
  })

  it("thành công ⇒ gửi version của E3 + lý do đã cắt khoảng trắng; đóng hộp; E3 tải lại; báo đã huỷ", async () => {
    const dem = mayChuE3([json(sessionGia()), json(sessionDaHuyGia())])
    const than = mayChuHuy(json(sessionDaHuyGia()))
    await moChiTiet()
    await moHopHuy()
    goLyDo("  lý do huỷ  ")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    expect(than).toEqual([{ version: 2, reason: "lý do huỷ" }])
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith(CANCEL_DONE)
    await waitFor(() => expect(dem.lan).toBe(2))
    expect(await screen.findByTestId("lan-xet-trang-thai")).toHaveTextContent("Đã huỷ")
  })

  /** Bấm Đóng để xem lại trang, rồi mở hộp lần nữa. */
  async function dongRoiMoLai() {
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    await waitFor(() => expect(screen.getByTestId("nut-cancel")).toBeEnabled())
    await moHopHuy()
  }

  it("409 REVIEW_SESSION_STALE ⇒ câu riêng, khoá nút; đóng xem lại rồi mở lại ⇒ lý do CÒN, gửi version MỚI", async () => {
    // Biến thể phá: làm mới chỉ ở onSuccess ⇒ E3 không tải lại ⇒ lần bấm hai vẫn gửi version 2 ⇒ ĐỎ.
    const dem = mayChuE3([json(sessionGia({ version: 2 })), json(sessionGia({ version: 5 }))])
    let lan = 0
    const than = mayChuHuy(() => {
      lan += 1
      return lan === 1
        ? HttpResponse.json(
            { reason_code: "review_session_stale", current_version: 5, detail: "x", error_code: "REVIEW_SESSION_STALE" },
            { status: 409 },
          )
        : HttpResponse.json(sessionDaHuyGia({ version: 6 }))
    })
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do huỷ")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    expect(await screen.findByTestId("huy-loi")).toHaveTextContent(CANCEL_STALE)
    expect(screen.getByTestId("huy-ly-do")).toHaveValue("lý do huỷ")
    await waitFor(() => expect(dem.lan).toBe(2))
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    expect(screen.getByTestId("huy-xac-nhan")).toBeDisabled() // hộp che trang ⇒ chưa xem lại được
    await dongRoiMoLai()
    expect(screen.queryByTestId("huy-loi")).toBeNull()
    expect(screen.getByTestId("huy-ly-do")).toHaveValue("lý do huỷ")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than).toEqual([
      { version: 2, reason: "lý do huỷ" },
      { version: 5, reason: "lý do huỷ" },
    ])
  })

  it("lần xét đổi ở nơi khác và E3 đã tải lại ngầm lúc đang gõ lý do ⇒ khoá nút, nói vì sao; mở lại hộp mới gửi được, version mới", async () => {
    mayChuE3([json(sessionGia({ version: 2 })), json(sessionGia({ version: 5, floors: [] }))])
    const than = mayChuHuy(json(sessionDaHuyGia({ version: 6 })))
    const { queryClient } = await moChiTiet()
    await moHopHuy()
    goLyDo("lý do huỷ")
    await act(() => queryClient.invalidateQueries({ queryKey: reviewSessionKeys.detail(3) }))
    await waitFor(() => expect(screen.getByTestId("lan-xet-so-san")).toHaveTextContent("0")) // màn đã vẽ bản mới
    expect(screen.getByTestId("huy-doi")).toHaveTextContent(CANCEL_STALE)
    expect(screen.getByTestId("huy-xac-nhan")).toBeDisabled()
    await dongRoiMoLai()
    expect(screen.queryByTestId("huy-doi")).toBeNull()
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    expect(than).toEqual([{ version: 5, reason: "lý do huỷ" }])
  })

  it("bị từ chối vì lý do khác mà lần xét cũng vừa đổi ⇒ hiện cả hai câu, vẫn khoá nút", async () => {
    mayChuE3([json(sessionGia({ version: 2 })), json(sessionGia({ version: 5 }))])
    mayChuHuy(json({ detail: "Admission frozen", code: "ADMISSION_FROZEN", frozen_prefix: "/api/admission-config" }, 503))
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    expect(await screen.findByTestId("huy-doi")).toHaveTextContent(CANCEL_STALE)
    expect(screen.getByTestId("huy-loi")).toHaveTextContent(FROZEN_MESSAGE)
    expect(screen.getByTestId("huy-xac-nhan")).toBeDisabled()
  })

  it("bị từ chối, máy chủ thôi cho huỷ (lần xét đã khoá) ⇒ câu từ chối còn trên trang tới khi bấm Đóng", async () => {
    mayChuE3([json(sessionGia()), json(sessionGia({ status: "locked", available_actions: [], locked_at: "2026-12-29T03:00:00Z" }))])
    mayChuHuy(json({ detail: "Admission frozen", code: "ADMISSION_FROZEN", frozen_prefix: "/api/admission-config" }, 503))
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    const nut = await screen.findByTestId("huy-loi-dong")
    expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull()
    expect(screen.getByTestId("huy-loi")).toHaveTextContent(FROZEN_MESSAGE)
    fireEvent.click(nut)
    expect(screen.queryByTestId("huy-loi")).toBeNull()
  })

  it("đóng hộp huỷ, xem lại rồi mở lại ⇒ mốc là version lúc mở lại", async () => {
    mayChuE3([json(sessionGia({ version: 2 })), json(sessionGia({ version: 5, floors: [] }))])
    const than = mayChuHuy(json(sessionDaHuyGia({ version: 6 })))
    const { queryClient } = await moChiTiet()
    await moHopHuy()
    goLyDo("lý do huỷ")
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    await act(() => queryClient.invalidateQueries({ queryKey: reviewSessionKeys.detail(3) }))
    await waitFor(() => expect(screen.getByTestId("lan-xet-so-san")).toHaveTextContent("0"))
    await moHopHuy()
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(than).toEqual([{ version: 5, reason: "lý do huỷ" }]))
  })

  it("409 REVIEW_SESSION_NOT_DRAFT ⇒ đóng hộp, báo câu máy chủ, E3 tải lại", async () => {
    const dem = mayChuE3([json(sessionGia()), json(sessionDaHuyGia())])
    mayChuHuy(
      json(
        {
          reason_code: "review_session_not_draft",
          status: "cancelled",
          detail: "Lần xét không còn ở trạng thái nháp — không sửa điểm sàn, không chạy kiểm hồ sơ và không huỷ được nữa.",
          error_code: "REVIEW_SESSION_NOT_DRAFT",
        },
        409,
      ),
    )
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    expect(vi.mocked(toast.error)).toHaveBeenCalledWith(
      "Lần xét không còn ở trạng thái nháp — không sửa điểm sàn, không chạy kiểm hồ sơ và không huỷ được nữa.",
    )
    await waitFor(() => expect(dem.lan).toBe(2))
  })

  it("503 đóng băng ⇒ câu đóng băng, GIỮ lý do, hộp còn mở", async () => {
    mayChuE3([json(sessionGia())])
    mayChuHuy(json({ detail: "Admission frozen", code: "ADMISSION_FROZEN", frozen_prefix: "/api/admission-config" }, 503))
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    expect(await screen.findByTestId("huy-loi")).toHaveTextContent(FROZEN_MESSAGE)
    expect(screen.getByTestId("huy-ly-do")).toHaveValue("lý do")
  })

  it("422 ⇒ 'Lý do không được trống / quá 1000 ký tự'", async () => {
    mayChuE3([json(sessionGia())])
    mayChuHuy(
      json({ detail: "Dữ liệu gửi lên chưa hợp lệ.", error_code: "VALIDATION_ERROR", errors: [{ loc: ["body", "reason"], msg: "x" }] }, 422),
    )
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    expect(await screen.findByTestId("huy-loi")).toHaveTextContent(CANCEL_REASON_INVALID)
  })

  it("mất kết nối, E3 tải lại vẫn nháp ⇒ 'chưa rõ đã ghi', hộp còn mở, E3 đã tải lại", async () => {
    const dem = mayChuE3([json(sessionGia())])
    mayChuHuy(() => HttpResponse.error())
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    expect(await screen.findByTestId("huy-loi")).toHaveTextContent(writeUncertainMessage(NETWORK_DOWN))
    await waitFor(() => expect(dem.lan).toBe(2))
    expect(screen.getByTestId("hop-huy-lan-xet")).toBeInTheDocument()
  })

  it("mất kết nối, E3 tải lại cho thấy ĐÃ huỷ ⇒ máy chủ thôi trả `cancel` ⇒ hộp tự đóng, trạng thái 'Đã huỷ'", async () => {
    mayChuE3([json(sessionGia()), json(sessionDaHuyGia())])
    mayChuHuy(() => HttpResponse.error())
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    expect(screen.getByTestId("lan-xet-trang-thai")).toHaveTextContent("Đã huỷ")
  })
})

// ═══════════════════════ rà F01-4 (CHẶN) — bản soạn lý do huỷ sống qua nhánh lỗi / tải lại ═══════════════════════
describe("rà F01-4 — lý do huỷ đã gõ không mất khi E3 tải lại lỗi", () => {
  it("gõ lý do → E5 409 STALE → E3 tải lại lỗi 429 → tải lại lỗi mạng → tải lại thành công ⇒ mở hộp huỷ, lý do còn NGUYÊN, gửi version mới", async () => {
    // Biến thể phá V19: bản soạn nằm trong hộp (state của hộp) ⇒ nhánh lỗi tháo hộp ⇒ lý do mất ⇒ ĐỎ ở `toHaveValue`.
    // Biến thể phá V14: xoá lý do khi E5 lỗi ⇒ ĐỎ cùng chỗ.
    const dem = mayChuE3([
      json(sessionGia({ version: 2 })),
      json({ detail: "Rate limit exceeded" }, 429),
      () => HttpResponse.error(),
      json(sessionGia({ version: 5 })),
    ])
    let lan = 0
    const than = mayChuHuy(() => {
      lan += 1
      return lan === 1
        ? HttpResponse.json(
            { reason_code: "review_session_stale", current_version: 5, detail: "x", error_code: "REVIEW_SESSION_STALE" },
            { status: 409 },
          )
        : HttpResponse.json(sessionDaHuyGia({ version: 6 }))
    })
    await moChiTiet()
    await moHopHuy()
    goLyDo("lý do huỷ")
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))

    // E5 409 ⇒ làm mới E3 ⇒ 429 ⇒ nhánh lỗi THÁO màn (và hộp huỷ).
    expect(await screen.findByTestId("lan-xet-loi")).toHaveTextContent(RATE_LIMITED_MESSAGE)
    expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull()
    expect(screen.queryByTestId("huy-ly-do")).toBeNull()
    expect(screen.getByTestId("huy-loi")).toHaveTextContent(`${MEMBER_STALE_FACT} ${RELOAD_FAILED}`)
    expect(dem.lan).toBe(2)

    // Tải lại ⇒ lỗi mạng (vẫn nhánh lỗi).
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(screen.getByTestId("lan-xet-loi")).toHaveTextContent(readFailedMessage(NETWORK_DOWN)))
    expect(dem.lan).toBe(3)

    // Tải lại ⇒ thành công (version 5).
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("lan-xet-tieu-de")).toBeInTheDocument()
    expect(dem.lan).toBe(4)

    // Hộp tự hiện lại, câu từ chối còn nguyên và chưa bấm huỷ được: người dùng chưa xem bản mới.
    expect(await screen.findByTestId("hop-huy-lan-xet")).toBeInTheDocument()
    expect(screen.getByTestId("huy-loi")).toHaveTextContent(CANCEL_STALE)
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    expect(screen.getByTestId("huy-xac-nhan")).toBeDisabled()

    // Đóng, xem lại, mở lại: lý do còn nguyên.
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())
    fireEvent.click(screen.getByTestId("nut-cancel"))
    expect(await screen.findByTestId("hop-huy-lan-xet")).toBeInTheDocument()
    expect(screen.getByTestId("huy-ly-do")).toHaveValue("lý do huỷ")

    // Gửi lại dùng version MỚI + đúng lý do đã gõ.
    await waitFor(() => expect(screen.getByTestId("huy-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("huy-xac-nhan"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than[1]).toEqual({ version: 5, reason: "lý do huỷ" })
  })

  it("đổi sang lần xét KHÁC ⇒ không mang bản soạn của lần xét trước (trang dựng thành phần với `key` = id)", async () => {
    // Biến thể phá V20: bỏ `key` ở `[sessionId]/page.tsx` ⇒ React giữ state ⇒ lý do của lần xét 3 hiện ở lần xét 4 ⇒ ĐỎ.
    server.use(
      http.get(`${RS}/3`, () => HttpResponse.json(sessionGia())),
      http.get(`${RS}/4`, () => HttpResponse.json(sessionGia({ id: 4, seq_no: 4 }))),
    )
    const cay = (id: string) => resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: id }) }))
    const { queryClient, rerender } = renderApp(await cay("3"))
    await moHopHuy()
    goLyDo("lý do của lần xét 3")
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }))
    await waitFor(() => expect(screen.queryByTestId("hop-huy-lan-xet")).toBeNull())

    rerender(<QueryClientProvider client={queryClient}>{await cay("4")}</QueryClientProvider>)
    expect(await screen.findByTestId("lan-xet-tieu-de")).toHaveTextContent("Lần xét số 4")
    await moHopHuy()
    expect(screen.getByTestId("huy-ly-do")).toHaveValue("")
  })
})

/**
 * Thanh nút và lần xét đã khoá.
 * Biến thể phá: thao tác lạ vẽ thành "Kiểm hồ sơ" ⇒ ca thứ nhất ĐỎ; coi mọi trạng thái khác nháp là đã huỷ ⇒ ca thứ hai ĐỎ.
 */
describe("M2 — thao tác có nút ở chỗ khác, lần xét đã khoá", () => {
  it("edit_caps, adjust, select không lên thanh nút và không thành nút 'Kiểm hồ sơ'", async () => {
    mayChuE3([json(sessionGia({ available_actions: ["edit_caps", "adjust", "select", "cancel"] }))])
    await moChiTiet()
    const thanh = await screen.findByTestId("thanh-nut")
    expect(Array.from(thanh.querySelectorAll("button")).map((b) => b.textContent)).toEqual(["Huỷ lần xét"])
  })

  it("đã khoá: ai khoá, băng đã khoá; không câu lần xét nháp, không câu đã huỷ; cờ đã đổi chỉ nêu sự thật", async () => {
    mayChuE3([
      json(
        sessionGia({
          status: "locked",
          available_actions: [],
          locked_by_user_id: 1,
          locked_by_full_name: "<người khoá>",
          locked_at: "2026-12-29T03:00:00Z",
          latest_run: runSummaryGia({ config_changed_since_run: true }),
        }),
      ),
    ])
    await moChiTiet()
    expect(await screen.findByTestId("lan-xet-khoa")).toHaveTextContent("Khoá bởi <người khoá> lúc")
    expect(screen.getByTestId("bang-da-khoa")).toHaveTextContent(LOCKED_BANNER)
    expect(screen.queryByTestId("lan-xet-mo-khoa")).toBeNull()
    expect(screen.queryByTestId("bang-da-huy")).toBeNull()
    expect(screen.queryByText(REVIEW_DRAFT_NOTE)).toBeNull()
    expect(screen.getByTestId("bang-cau-hinh-doi").textContent).toBe(CONFIG_CHANGED_FACT)
  })

  it("đã từng mở khoá ⇒ ai mở, lý do", async () => {
    mayChuE3([
      json(
        sessionGia({
          unlocked_by_user_id: 2,
          unlocked_by_full_name: "<người mở>",
          unlocked_at: "2026-12-29T04:00:00Z",
          unlock_reason: "<lý do>",
        }),
      ),
    ])
    await moChiTiet()
    const dong = await screen.findByTestId("lan-xet-mo-khoa")
    expect(dong).toHaveTextContent("Mở khoá bởi <người mở> lúc")
    expect(dong).toHaveTextContent("lý do: <lý do>")
    expect(screen.queryByTestId("bang-da-khoa")).toBeNull()
  })
})
