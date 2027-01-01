/**
 * S1 "lần xét theo danh sách" — trang lần xét `list`, dựng qua ĐÚNG `[sessionId]/page.tsx`, máy chủ giả MSW theo khuôn hợp đồng S1
 * §3–§4. Dữ liệu giả (số CCCD là chuỗi số 0 + thứ tự).
 *
 * Khoá: số đạt / "—"; ô đếm bấm để lọc (`aria-pressed`, tham số M1); người chỉ xem (`can_view_runs = false`, không nút) không gọi
 * E7; danh sách rỗng; `year` không đổi; dán → xem trước → xác nhận (thân M4 / M5, đóng hộp xoá danh sách); dòng lỗi ⇒ không xác
 * nhận được; bỏ em có lý do (M6); sửa Quyết định cũ (M7); tải XLSX (M3). Ô tìm (Codex S7): chữ tìm chỉ đi trong thân POST — không URL,
 * không tệp tải; số giống CCCD / điện thoại không rời ô nhập.
 */
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { toast } from "sonner"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  EXPORT_ALL,
  EXPORT_FILTERED,
  EXPORT_IGNORES_SEARCH,
  LIST_FREEZE_FIRST_NOTE,
  LIST_MEMBERS_EMPTY,
  LIST_MEMBERS_EMPTY_READONLY,
  LIST_NO_SEAT_NOTE,
  LIST_NOT_ADMITTED_NOTE,
  looksLikePersonalNumber,
  MEMBER_STALE,
  NOT_WRITTEN,
  OLD_DECISION_FACT,
  OLD_DECISION_STALE,
  PREVIEW_STALE,
  RECHECK_FAILED,
  RELOAD_FAILED,
  RESELECT_FACT,
  RESELECT_UNSEEN,
  SEARCH_FROZEN,
  SEARCH_PERSONAL_NUMBER,
} from "@/lib/review-sessions/member-messages"
import { reviewSessionKeys } from "@/lib/hooks/use-review-sessions"
import { RUN_RULE_OUTDATED_FACT } from "@/lib/review-selections/messages"
import {
  FORBIDDEN_MESSAGE,
  FROZEN_MESSAGE,
  NETWORK_DOWN,
  SESSION_NOT_FOUND_MESSAGE,
  SESSION_NOT_RENEWED_MESSAGE,
  readFailedMessage,
} from "@/lib/review-sessions/messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  API,
  RS,
  memberDetailGia,
  memberGia,
  runDanhSachGia,
  memberPageGia,
  memberPreviewGia,
  runSummaryGia,
  sessionDanhSachGia,
  sessionGia,
} from "@/test/mocks/review-sessions-data"
import { renderApp } from "@/test/review-sessions-render"
import { resolveServerTree } from "@/test/server-component"

import ReviewSessionDetailPage from "../[sessionId]/page"

const { push, replace, downloadBlob, phien } = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  downloadBlob: vi.fn(),
  /** `giaHanDuoc`: lượt gia hạn phiên coi như xong. Gia hạn thật cần kho IndexedDB, jsdom không có. */
  phien: { giaHanDuoc: false },
}))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  usePathname: () => "/review-sessions/3",
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock("@/lib/utils/download-blob", () => ({ downloadBlob }))
vi.mock("@/lib/api/refresh", async (importOriginal) => {
  const goc = await importOriginal<typeof import("@/lib/api/refresh")>()
  return { ...goc, refreshAccessToken: () => (phien.giaHanDuoc ? Promise.resolve() : goc.refreshAccessToken()) }
})

beforeEach(() => {
  mocCoMenu()
  downloadBlob.mockClear()
  push.mockClear()
  vi.mocked(toast.error).mockClear()
  phien.giaHanDuoc = false
})
afterEach(() => server.resetHandlers())

chanRequestRo()

async function moTrang() {
  return renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
}

/** E3 + M1 giả; trả danh sách query string của các lượt M1. */
function mayChu(session: Record<string, unknown>, page: Record<string, unknown> = memberPageGia()): URLSearchParams[] {
  const goi: URLSearchParams[] = []
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(session)),
    http.get(`${RS}/3/members`, ({ request }) => {
      goi.push(new URL(request.url).searchParams)
      return HttpResponse.json(page)
    }),
  )
  return goi
}

/** Máy chủ giả của route tìm; trả thân của từng lượt gọi + URL đầy đủ. */
function mayChuTim(tra: () => Response = () => HttpResponse.json(memberPageGia())): { than: unknown[]; url: string[] } {
  const goi = { than: [] as unknown[], url: [] as string[] }
  server.use(
    http.post(`${RS}/3/members/search`, async ({ request }) => {
      goi.url.push(request.url)
      goi.than.push(await request.json())
      return tra()
    }),
  )
  return goi
}

function tim(chu: string) {
  fireEvent.change(screen.getByTestId("em-tim"), { target: { value: chu } })
  fireEvent.click(screen.getByTestId("em-tim-nut"))
}

const STALE_409 = () =>
  HttpResponse.json(
    { reason_code: "review_session_stale", current_version: 9, detail: "<câu máy chủ>", error_code: "REVIEW_SESSION_STALE" },
    { status: 409 },
  )

describe("S1 — bảng kiểm theo danh sách", () => {
  it("đầu trang, số đạt / tổng, bốn ô đếm, dòng hồ sơ, hai câu cố định", async () => {
    mayChu(sessionDanhSachGia())
    await moTrang()
    expect(await screen.findByTestId("so-dat")).toHaveTextContent("1 / 2")
    expect(screen.getByTestId("lan-xet-qd-cu")).toHaveTextContent("Quyết định cũ: Số 1786 ngày 12/08/2026")
    expect(screen.getByTestId("o-dem-passed")).toHaveTextContent("1")
    expect(screen.getByTestId("o-dem-action_needed")).toHaveTextContent("1")
    expect(screen.getByTestId("em-501")).toHaveTextContent("HS-2026-00131")
    expect(screen.getByTestId("em-501-thieu")).toHaveTextContent("Giấy bắt buộc chờ duyệt")
    expect(screen.getByTestId("em-501-nhom")).toHaveTextContent("Người duyệt giấy")
    expect(screen.getByText(LIST_NO_SEAT_NOTE)).toBeInTheDocument()
    expect(screen.getByText(LIST_NOT_ADMITTED_NOTE)).toBeInTheDocument()
  })

  it("cột 'Kết quả cuối': nhãn của máy chủ và ai quyết; chưa biết ⇒ '—'; màn hẹp gộp vào ô 'Kết quả'", async () => {
    mayChu(
      sessionDanhSachGia(),
      memberPageGia({
        items: [
          memberGia({ outcome: "admitted", outcome_label: "Trúng", decision_source: "admin" }),
          memberGia({ member_id: 502, profile_id: 132, outcome_label: null }),
        ],
      }),
    )
    await moTrang()
    expect((await screen.findByTestId("em-501-cuoi")).textContent).toBe("TrúngAdmin điều chỉnh")
    expect(screen.getByTestId("em-502-cuoi").textContent).toBe("—")
    expect(screen.getByTestId("em-501-ket-qua")).toHaveTextContent("Kết quả cuối: Trúng · Admin điều chỉnh")
  })

  it("lần xét đã huỷ ⇒ không dặn 'chốt … rồi phải kiểm lại'; còn nháp ⇒ có", async () => {
    mayChu(sessionDanhSachGia())
    await moTrang()
    await screen.findByTestId("so-dat")
    expect(screen.getByText(LIST_FREEZE_FIRST_NOTE)).toBeInTheDocument()
    cleanup()
    mayChu(sessionDanhSachGia({ status: "cancelled", available_actions: [], floors: [], cancelled_at: "2026-11-24T03:00:00Z" }))
    await moTrang()
    await screen.findByTestId("so-dat")
    expect(screen.getByText(LIST_NOT_ADMITTED_NOTE)).toBeInTheDocument()
    expect(screen.queryByText(LIST_FREEZE_FIRST_NOTE)).toBeNull()
  })

  it("Ban thư ký xem lần xét còn nháp ⇒ không dặn chốt danh sách, không bảo kiểm lại", async () => {
    mayChu(
      sessionDanhSachGia({
        available_actions: [],
        can_view_runs: false,
        latest_run: runSummaryGia({ scope_kind: "list", rule_outdated: true }),
      }),
    )
    await moTrang()
    await screen.findByTestId("so-dat")
    expect(screen.getByText(LIST_NOT_ADMITTED_NOTE)).toBeInTheDocument()
    expect(screen.queryByText(LIST_FREEZE_FIRST_NOTE)).toBeNull()
    expect(screen.getByTestId("bang-luat-cu")).toHaveTextContent(RUN_RULE_OUTDATED_FACT)
    expect(screen.getByTestId("bang-luat-cu").textContent).not.toMatch(/kiểm hồ sơ lại/)
  })

  it("danh sách không còn em nào ⇒ băng luật cũ chỉ nêu sự thật (nút chạy kiểm đang khoá)", async () => {
    mayChu(
      sessionDanhSachGia({ member_count: 0, latest_run: runSummaryGia({ scope_kind: "list", rule_outdated: true }) }),
      memberPageGia({ member_count: 0, items: [], total: 0, passed_total: null }),
    )
    await moTrang()
    expect((await screen.findByTestId("bang-luat-cu")).textContent).toBe(RUN_RULE_OUTDATED_FACT)
    expect(screen.getByTestId("nut-run_evaluate")).toBeDisabled()
  })

  it("passed_total null ⇒ '—' + băng notice của máy chủ; can_export false ⇒ khoá nút tải, nói vì sao", async () => {
    mayChu(
      sessionDanhSachGia(),
      memberPageGia({
        passed_total: null,
        input_outdated: true,
        notice: "<băng của máy chủ>",
        can_export: false,
        export_blocked_text: "<vì sao chưa tải được>",
      }),
    )
    await moTrang()
    expect(await screen.findByTestId("so-dat")).toHaveTextContent("—")
    expect(screen.getByTestId("ds-em-thong-bao")).toHaveTextContent("<băng của máy chủ>")
    expect(screen.getByTestId("tai-toan-bo")).toBeDisabled()
    expect(screen.getByTestId("tai-bi-khoa")).toHaveTextContent("<vì sao chưa tải được>")
  })

  it("bấm ô 'Cần xử lý' ⇒ M1 gửi result=action_needed, ô được nhấn", async () => {
    const goi = mayChu(sessionDanhSachGia())
    await moTrang()
    await screen.findByTestId("em-501")
    fireEvent.click(screen.getByTestId("o-dem-action_needed"))
    await waitFor(() => expect(goi.at(-1)?.get("result")).toBe("action_needed"))
    expect(goi.at(-1)?.get("page")).toBe("1")
    expect(screen.getByTestId("o-dem-action_needed")).toHaveAttribute("aria-pressed", "true")
  })

  it("tìm, lọc nhóm xử lý, lật trang ⇒ đúng tham số M1; đổi bộ lọc về trang 1", async () => {
    const goi = mayChu(sessionDanhSachGia(), memberPageGia({ total: 120, total_pages: 3 }))
    await moTrang()
    await screen.findByTestId("em-501")
    fireEvent.click(screen.getByTestId("em-trang-sau"))
    await waitFor(() => expect(goi.at(-1)?.get("page")).toBe("2"))
    fireEvent.change(await screen.findByTestId("em-loc-nhom"), { target: { value: "document_reviewer" } })
    await waitFor(() => expect(goi.at(-1)?.get("owner_group")).toBe("document_reviewer"))
    expect(goi.at(-1)?.get("page")).toBe("1")
    const truoc = goi.length
    const post = mayChuTim()
    fireEvent.change(screen.getByTestId("em-tim"), { target: { value: "  00131 " } })
    expect(post.than).toHaveLength(0) // gõ chưa gọi máy chủ
    fireEvent.click(screen.getByTestId("em-tim-nut"))
    // Biến thể phá: gửi `q` bằng GET M1 ⇒ ĐỎ (route tìm không được gọi).
    await waitFor(() => expect(post.than).toEqual([{ q: "00131", owner_group: "document_reviewer", page: 1, page_size: 50 }]))
    expect(post.url).toEqual([`${RS}/3/members/search`])
    expect(goi).toHaveLength(truoc)
    tim("")
    await waitFor(() => expect(goi.length).toBeGreaterThan(truoc)) // xoá chữ tìm ⇒ về lại M1
    expect(goi.every((p) => !p.has("q"))).toBe(true)
  })

  it.each(["000000000001", " 0000 0000 0001 ", "0900.000.001", "+84 900-000-001", "<họ tên> 000000000001"])(
    "chữ tìm giống số CCCD / điện thoại (%s) ⇒ báo ngay, không gửi đi đâu",
    async (chu) => {
      // Biến thể phá: bỏ phép chặn ⇒ có lượt POST ⇒ request rò ⇒ ĐỎ.
      const goi = mayChu(sessionDanhSachGia())
      const post = mayChuTim()
      await moTrang()
      await screen.findByTestId("em-501")
      const truoc = goi.length
      tim(chu)
      const loi = await screen.findByTestId("em-tim-loi")
      expect(loi).toHaveTextContent(SEARCH_PERSONAL_NUMBER)
      // Hàng lọc canh đáy: câu nằm trong cột ô tìm là đẩy ô nhập lệch khỏi nút Tìm ⇒ phải là dòng riêng của hàng.
      expect(loi.parentElement).toBe(screen.getByRole("search"))
      expect([goi.length, post.than.length]).toEqual([truoc, 0])
      fireEvent.change(screen.getByTestId("em-tim"), { target: { value: "an" } })
      expect(screen.queryByTestId("em-tim-loi")).toBeNull()
    },
  )

  it("mã hồ sơ gõ trọn (chín chữ số) vẫn tìm được", async () => {
    mayChu(sessionDanhSachGia())
    const post = mayChuTim()
    await moTrang()
    await screen.findByTestId("em-501")
    tim("HS-2026-00131")
    await waitFor(() => expect(post.than).toHaveLength(1))
    expect(post.than[0]).toMatchObject({ q: "HS-2026-00131" })
  })

  it("đang đóng băng mà tìm ⇒ nói ô tìm tạm không dùng được và cách xem cả danh sách", async () => {
    mayChu(sessionDanhSachGia())
    mayChuTim(() => HttpResponse.json({ detail: "frozen", code: "ADMISSION_FROZEN" }, { status: 503 }))
    await moTrang()
    await screen.findByTestId("em-501")
    tim("an")
    expect(await screen.findByTestId("ds-em-loi")).toHaveTextContent(SEARCH_FROZEN)
    tim("")
    expect(await screen.findByTestId("em-501")).toBeInTheDocument()
  })

  it("kiểm xong ⇒ Ở LẠI trang, tải lại bảng danh sách (không mở trang lượt)", async () => {
    // Biến thể phá: luôn `router.push` khi lượt xong ⇒ ĐỎ.
    const goi = mayChu(sessionDanhSachGia())
    server.use(
      http.post(`${RS}/3/runs`, () =>
        HttpResponse.json(runDanhSachGia({ id: 12 }), {
          status: 202,
          headers: { Location: "/api/admission-config/review-sessions/3/runs/12" },
        }),
      ),
    )
    await moTrang()
    await screen.findByTestId("em-501")
    const truoc = goi.length
    fireEvent.click(screen.getByTestId("nut-run_evaluate"))
    expect(await screen.findByTestId("kiem-xong")).toBeInTheDocument()
    await waitFor(() => expect(goi.length).toBeGreaterThan(truoc))
    expect(push).not.toHaveBeenCalled()
  })

  it("người chỉ xem (can_view_runs false, không thao tác) ⇒ không nút ghi, không liên kết / danh sách lượt", async () => {
    // Biến thể phá: vẽ `ReviewRunsSection` / liên kết lượt bất kể `can_view_runs` ⇒ ĐỎ.
    mayChu(sessionDanhSachGia({ can_view_runs: false, available_actions: [] }))
    await moTrang()
    await screen.findByTestId("em-501")
    expect(screen.queryByTestId("thanh-nut")).toBeNull()
    expect(screen.queryByTestId("luot-kiem")).toBeNull()
    expect(screen.queryByTestId("lan-xet-xem-ket-qua")).toBeNull()
  })

  it("danh sách rỗng ⇒ câu cố định, khoá nút kiểm", async () => {
    mayChu(
      sessionDanhSachGia({ member_count: 0, latest_run: null, latest_done_run_id: null }),
      memberPageGia({ member_count: 0, items: [], run: null, passed_total: null }),
    )
    await moTrang()
    expect(await screen.findByTestId("ds-em-rong")).toHaveTextContent(LIST_MEMBERS_EMPTY)
    expect(screen.getByTestId("nut-run_evaluate")).toBeDisabled()
  })

  it("danh sách rỗng, lần xét đang tải lại ⇒ nút 'Dán danh sách' khoá tạm ⇒ câu rỗng không bảo bấm nó", async () => {
    let treo = false
    mayChu(sessionDanhSachGia(), memberPageGia({ member_count: 0, items: [], run: null, passed_total: null }))
    server.use(
      http.get(`${RS}/3`, async () => {
        if (treo) await delay("infinite")
        return HttpResponse.json(sessionDanhSachGia({ member_count: 0, latest_run: null, latest_done_run_id: null }))
      }),
    )
    await moTrang()
    expect((await screen.findByTestId("ds-em-rong")).textContent).toBe(LIST_MEMBERS_EMPTY)
    treo = true
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(screen.getByTestId("nut-edit_members")).toBeDisabled())
    expect(screen.getByTestId("ds-em-rong").textContent).toBe(LIST_MEMBERS_EMPTY_READONLY)
  })

  it.each([true, false])("máy chủ nói can_open_profile = %s ⇒ có / không có liên kết 'Mở hồ sơ'", async (moDuoc) => {
    // Codex lần 6 Y4: thư ký xem được em ngoài đơn vị nhưng trang hồ sơ trả 404. Biến thể phá: vẽ liên kết vô điều kiện ⇒ ĐỎ.
    mayChu(sessionDanhSachGia({ can_view_runs: false, available_actions: [] }))
    server.use(http.get(`${RS}/3/members/501`, () => HttpResponse.json(memberDetailGia({ can_open_profile: moDuoc }))))
    await moTrang()
    fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
    await screen.findByTestId("khung-muc")
    expect(screen.queryByTestId("khung-mo-ho-so")?.getAttribute("href") ?? null).toBe(moDuoc ? "/admissions/131" : null)
  })

  it("lần xét toàn năm ⇒ không có bảng danh sách, không gọi M1", async () => {
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionGia())))
    await moTrang()
    await screen.findByTestId("lan-xet-tieu-de")
    expect(screen.queryByTestId("bang-kiem-danh-sach")).toBeNull()
    expect(screen.queryByTestId("lan-xet-qd-cu")).toBeNull()
  })
})

describe("S1 — nhận ra số định danh gõ nhầm vào ô tìm", () => {
  it.each(["HS-2026-00131", "hs202600131", "2026-00131", "00131", "", "Nguyễn Văn A", "12345678"])("%s ⇒ tìm được", (chu) => {
    expect(looksLikePersonalNumber(chu)).toBe(false)
  })
  it.each(["000000000", "200000000", "HS-2026-00131 000000000001", "HS-2026-000000000001"])("%s ⇒ chặn", (chu) => {
    expect(looksLikePersonalNumber(chu)).toBe(true)
  })
})

describe("S1 — dán danh sách", () => {
  it("bỏ dòng trắng; xem trước rồi xác nhận gửi id + version của lần xem trước; mở lại hộp thì trống", async () => {
    mayChu(sessionDanhSachGia())
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members/preview`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(memberPreviewGia({ session_version: 6 }))
      }),
      http.post(`${RS}/3/members`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 7 }))
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_members"))
    fireEvent.change(screen.getByTestId("dan-ma"), { target: { value: "000000000001\n\n 000000000002 \n" } })
    fireEvent.click(screen.getByTestId("dan-xem-truoc-nut"))
    expect(await screen.findByTestId("dan-dong-2")).toHaveTextContent("Lưu ý:")
    await waitFor(() => expect(screen.getByTestId("dan-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull())
    expect(than).toEqual([
      { codes: ["000000000001", "000000000002"] },
      { profile_ids: [131, 140], version: 6 },
    ])
    await waitFor(() => expect(screen.getByTestId("nut-edit_members")).toBeEnabled())
    fireEvent.click(screen.getByTestId("nut-edit_members"))
    expect(screen.getByTestId("dan-ma")).toHaveValue("")
  })

  it("còn dòng lỗi ⇒ không xác nhận được; sửa ô dán ⇒ bản xem trước cũ mất", async () => {
    mayChu(sessionDanhSachGia())
    server.use(
      http.post(`${RS}/3/members/preview`, () =>
        HttpResponse.json(
          memberPreviewGia({
            ok_count: 0,
            error_count: 1,
            can_confirm: false,
            rows: [{ line_no: 1, status: "error", error_code: "bad_format", text: "<câu lỗi dòng>", profile: null }],
          }),
        ),
      ),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_members"))
    fireEvent.change(screen.getByTestId("dan-ma"), { target: { value: "12" } })
    fireEvent.click(screen.getByTestId("dan-xem-truoc-nut"))
    expect(await screen.findByTestId("dan-dong-1")).toHaveTextContent("<câu lỗi dòng>")
    expect(screen.getByTestId("dan-xac-nhan")).toBeDisabled()
    fireEvent.change(screen.getByTestId("dan-ma"), { target: { value: "123" } })
    expect(screen.queryByTestId("dan-xem-truoc")).toBeNull()
  })
})

describe("S1 — máy chủ từ chối khi ghi", () => {
  /** Mở hộp dán, xem trước xong, nút xác nhận bấm được. */
  async function danVaXemTruoc() {
    mayChu(sessionDanhSachGia())
    server.use(http.post(`${RS}/3/members/preview`, () => HttpResponse.json(memberPreviewGia())))
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_members"))
    fireEvent.change(screen.getByTestId("dan-ma"), { target: { value: "000000000001\n000000000002" } })
    fireEvent.click(screen.getByTestId("dan-xem-truoc-nut"))
    await screen.findByTestId("dan-dong-2")
    await waitFor(() => expect(screen.getByTestId("dan-xac-nhan")).toBeEnabled())
  }

  async function danVaXacNhan(tra: () => Response) {
    server.use(http.post(`${RS}/3/members`, tra))
    await danVaXemTruoc()
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
  }

  it("mở hộp dán ⇒ đọc lại lần xét: vừa có lựa chọn thì câu báo phải chọn lại hiện ngay", async () => {
    mayChu(sessionDanhSachGia())
    await moTrang()
    const nut = await screen.findByTestId("nut-edit_members")
    mayChu(sessionDanhSachGia({ has_selections: true }))
    fireEvent.click(nut)
    expect(await screen.findByTestId("bao-chon-lai")).toBeInTheDocument()
  })

  it("lựa chọn đầu tiên có sau khi đã xem trước ⇒ chưa gửi, hiện câu báo, giữ bản xem trước; bấm lần nữa mới thêm", async () => {
    // Ghi lựa chọn không tăng `version` ⇒ máy chủ sẽ nhận lệnh thêm em, không từ chối thay được.
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 3 }))
      }),
    )
    await danVaXemTruoc()
    mayChu(sessionDanhSachGia({ has_selections: true }))
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(RESELECT_UNSEEN)
    expect(await screen.findByTestId("bao-chon-lai")).toBeInTheDocument()
    expect(than).toHaveLength(0)
    expect(screen.getByTestId("dan-xem-truoc")).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId("dan-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull())
    expect(than).toHaveLength(1)
  })

  it("lượt đọc lại ngay trước khi thêm bị hỏng ⇒ chưa gửi và nói rõ là chưa ghi", async () => {
    await danVaXemTruoc()
    let lan = 0
    server.use(
      http.get(`${RS}/3`, () => {
        lan += 1
        return lan === 1 ? HttpResponse.json({ detail: "x" }, { status: 429 }) : HttpResponse.json(sessionDanhSachGia())
      }),
    )
    fireEvent.click(screen.getByTestId("dan-xac-nhan")) // gửi `POST members` là đỏ: ca này không khai handler cho nó
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(RECHECK_FAILED)
    expect(screen.getByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
  })

  it("chưa gửi vì vừa có lựa chọn, rồi cả trang tải lỗi ⇒ câu trên trang không bảo bấm nút đang không có; tải lại được thì đủ câu", async () => {
    await danVaXemTruoc()
    let lan = 0
    server.use(
      http.get(`${RS}/3`, () => {
        lan += 1
        return lan === 1 ? HttpResponse.json(sessionDanhSachGia({ has_selections: true })) : HttpResponse.json({ detail: "x" }, { status: 429 })
      }),
    )
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    await screen.findByTestId("lan-xet-loi")
    expect(screen.getByTestId("dan-loi").textContent).toBe(`${NOT_WRITTEN} ${RESELECT_FACT}`)
    mayChu(sessionDanhSachGia({ has_selections: true }))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("bao-chon-lai")).toBeInTheDocument()
    expect(screen.getByTestId("dan-loi")).toHaveTextContent(RESELECT_UNSEEN)
  })

  it("thêm em bị từ chối, máy chủ thôi cho sửa danh sách ⇒ câu từ chối còn trên trang tới khi bấm Đóng", async () => {
    await danVaXacNhan(() => {
      mayChu(sessionDanhSachGia({ status: "locked", available_actions: [] }))
      return HttpResponse.json({ detail: "Admission frozen", code: "ADMISSION_FROZEN" }, { status: 503 })
    })
    const nut = await screen.findByTestId("dan-loi-dong")
    expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull()
    expect(screen.getByTestId("dan-loi")).toHaveTextContent(FROZEN_MESSAGE)
    fireEvent.click(nut)
    expect(screen.queryByTestId("dan-loi")).toBeNull()
  })

  it("máy chủ thôi rồi lại cho sửa danh sách ⇒ hộp hiện lại với câu từ chối, số CCCD đã dán không còn trong bộ nhớ", async () => {
    await danVaXacNhan(() => {
      mayChu(sessionDanhSachGia({ available_actions: [] }))
      return HttpResponse.json({ detail: "Admission frozen", code: "ADMISSION_FROZEN" }, { status: 503 })
    })
    await screen.findByTestId("dan-loi-dong")
    mayChu(sessionDanhSachGia())
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("hop-dan-danh-sach")).toBeInTheDocument()
    expect(screen.getByTestId("dan-loi")).toHaveTextContent(FROZEN_MESSAGE)
    expect(screen.getByTestId("dan-ma")).toHaveValue("")
  })

  /** Bấm xác nhận thêm, máy chủ chưa trả lời mà đã thôi cho sửa danh sách. Trả hàm để máy chủ trả lời lệnh ấy. */
  async function themRoiMatQuyen() {
    let tra: (r: Response) => void = () => undefined
    server.use(http.post(`${RS}/3/members`, () => new Promise<Response>((xong) => (tra = xong))))
    await danVaXemTruoc()
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    await waitFor(() => expect(screen.getByTestId("dan-ma")).toBeDisabled())
    mayChu(sessionDanhSachGia({ available_actions: [] }))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull())
    return () => act(async () => tra(HttpResponse.json({ detail: "Admission frozen", code: "ADMISSION_FROZEN" }, { status: 503 })))
  }

  it("lệnh thêm em còn đang gửi mà máy chủ thôi cho sửa danh sách ⇒ số CCCD đã dán bị xoá ngay, không chờ lệnh ấy xong", async () => {
    const tuChoi = await themRoiMatQuyen()
    // Cho sửa lại lúc lệnh còn treo: hộp dựng từ bản soạn ở màn cha ⇒ thấy được trong ấy còn gì.
    mayChu(sessionDanhSachGia())
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("dan-ma")).toHaveValue("")
    expect(screen.getByTestId("dan-ma")).toBeDisabled()
    await tuChoi()
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(FROZEN_MESSAGE)
  })

  /** Phiên hết hạn mà chưa làm mới được (máy chủ bận) ⇒ ứng dụng giữ trang, trả đúng lỗi 401 cho màn. */
  const KHONG_LAM_MOI_DUOC_PHIEN = http.post(`${API}/api/auth/refresh`, () => HttpResponse.json({ detail: "x" }, { status: 429 }))

  /** Lượt đọc trang kế tiếp trả `tra`, bấm Tải lại, chờ trang vẽ câu lỗi. Trang đọc lại được sau đó thì gọi `dungLai()`. */
  async function trangDocHong(tra: () => Response) {
    server.use(http.get(`${RS}/3`, tra), KHONG_LAM_MOI_DUOC_PHIEN)
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await screen.findByTestId("lan-xet-loi")
    return async () => {
      mayChu(sessionDanhSachGia())
      await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
      fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
      await screen.findByTestId("so-dat")
    }
  }

  it.each([
    ["hết quyền xem", 403],
    ["không còn thấy lần xét", 404],
  ])("trang bị từ chối đọc lúc hộp dán đang mở (%s) ⇒ số CCCD đã dán bị xoá, đọc lại được thì hộp không hiện lại", async (_ten, status) => {
    await danVaXemTruoc()
    const dungLai = await trangDocHong(() => HttpResponse.json({ detail: "x" }, { status }))
    await dungLai()
    expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull()
    fireEvent.click(screen.getByTestId("nut-edit_members"))
    expect(await screen.findByTestId("dan-ma")).toHaveValue("")
  })

  it.each([
    ["máy chủ báo hỏi quá nhiều", () => HttpResponse.json({ detail: "x" }, { status: 429 })],
    ["máy chủ lỗi", () => HttpResponse.json({ detail: "x" }, { status: 500 })],
    ["mất kết nối", () => HttpResponse.error()],
    ["phiên chưa gia hạn được", () => HttpResponse.json({ detail: "x" }, { status: 401 })],
  ])("trang tải hỏng lúc hộp dán đang mở (%s) ⇒ danh sách đã dán còn, đọc lại được thì hộp hiện lại", async (_ten, tra) => {
    await danVaXemTruoc()
    const dungLai = await trangDocHong(tra)
    await dungLai()
    expect(await screen.findByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
  })

  it("lệnh thêm em còn đang gửi mà trang bị từ chối đọc ⇒ số CCCD đã dán bị xoá ngay, câu trả lời của lệnh vẫn hiện", async () => {
    let tra: (r: Response) => void = () => undefined
    server.use(http.post(`${RS}/3/members`, () => new Promise<Response>((xong) => (tra = xong))))
    await danVaXemTruoc()
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    await waitFor(() => expect(screen.getByTestId("dan-ma")).toBeDisabled())
    const dungLai = await trangDocHong(() => HttpResponse.json({ detail: "x" }, { status: 403 }))
    await dungLai()
    expect(await screen.findByTestId("dan-ma")).toHaveValue("")
    await act(async () => tra(HttpResponse.json({ detail: "Admission frozen", code: "ADMISSION_FROZEN" }, { status: 503 })))
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(FROZEN_MESSAGE)
  })

  const HET_QUYEN: [string, () => Response, string][] = [
    [
      "lần xét không còn nháp",
      () =>
        HttpResponse.json(
          { error_code: "REVIEW_SESSION_NOT_DRAFT", reason_code: "review_session_not_draft", detail: "<không còn nháp>" },
          { status: 409 },
        ),
      "<không còn nháp>",
    ],
    ["hết quyền", () => HttpResponse.json({ detail: "x" }, { status: 403 }), FORBIDDEN_MESSAGE],
    ["không còn thấy lần xét", () => HttpResponse.json({ detail: "x" }, { status: 404 }), SESSION_NOT_FOUND_MESSAGE],
  ]

  /** Hộp đã đóng, câu của máy chủ nằm ở thông báo nổi, trang tự đọc lại; mở hộp lại thì ô dán trống. */
  async function hopDongVaXoaSach(cau: string, docTrang: () => number, truoc: number) {
    await waitFor(() => expect(screen.queryByTestId("hop-dan-danh-sach")).toBeNull())
    expect(toast.error).toHaveBeenCalledWith(cau)
    await waitFor(() => expect(docTrang()).toBeGreaterThan(truoc))
    await waitFor(() => expect(screen.getByTestId("nut-edit_members")).toBeEnabled())
    fireEvent.click(screen.getByTestId("nut-edit_members"))
    expect(await screen.findByTestId("dan-ma")).toHaveValue("")
    expect(screen.queryByTestId("dan-loi")).toBeNull()
  }

  /** Đếm lượt đọc trang. */
  function demDocTrang(): () => number {
    let lan = 0
    server.use(
      http.get(`${RS}/3`, () => {
        lan += 1
        return HttpResponse.json(sessionDanhSachGia())
      }),
    )
    return () => lan
  }

  it.each(HET_QUYEN)("xem trước bị từ chối vì %s ⇒ đóng hộp, xoá số CCCD đã dán, trang đọc lại", async (_ten, tra, cau) => {
    await danVaXemTruoc()
    const doc = demDocTrang()
    server.use(http.post(`${RS}/3/members/preview`, tra))
    fireEvent.click(screen.getByTestId("dan-xem-truoc-nut"))
    await hopDongVaXoaSach(cau, doc, 0)
  })

  it.each(HET_QUYEN)("xác nhận thêm bị từ chối vì %s ⇒ đóng hộp, xoá số CCCD đã dán, trang đọc lại", async (_ten, tra, cau) => {
    server.use(http.post(`${RS}/3/members`, tra))
    await danVaXemTruoc()
    const doc = demDocTrang()
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    // lượt đầu là lượt đọc cờ ngay trước khi gửi
    await hopDongVaXoaSach(cau, doc, 1)
  })

  it.each(HET_QUYEN.slice(1))("lượt đọc ngay trước khi thêm bị từ chối vì %s ⇒ chưa gửi, đóng hộp, xoá số CCCD đã dán, trang đọc lại", async (_ten, tra, cau) => {
    await danVaXemTruoc()
    let lan = 0
    server.use(
      http.get(`${RS}/3`, () => {
        lan += 1
        return lan === 1 ? tra() : HttpResponse.json(sessionDanhSachGia())
      }),
    )
    fireEvent.click(screen.getByTestId("dan-xac-nhan")) // gửi `POST members` là đỏ: ca này không khai handler cho nó
    await hopDongVaXoaSach(cau, () => lan, 1)
  })

  it("dấu chống giả mạo của phiên bị từ chối, gia hạn rồi gửi lại vẫn vậy ⇒ không phải mất quyền: hộp và danh sách đã dán còn", async () => {
    await danVaXemTruoc()
    let lan = 0
    server.use(
      http.post(`${RS}/3/members`, () => {
        lan += 1
        return HttpResponse.json({ detail: "x", error_code: "CSRF_TOKEN_INVALID" }, { status: 403 })
      }),
    )
    phien.giaHanDuoc = true
    fireEvent.click(screen.getByTestId("dan-xac-nhan"))
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(SESSION_NOT_RENEWED_MESSAGE)
    expect(lan).toBe(2)
    expect(screen.getByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
    expect(toast.error).not.toHaveBeenCalled()
  })

  it.each([
    ["xem trước", "dan-xem-truoc-nut", `${RS}/3/members/preview`],
    ["xác nhận thêm", "dan-xac-nhan", `${RS}/3/members`],
  ])("%s lúc phiên chưa gia hạn được ⇒ hộp và danh sách đã dán còn, câu lỗi bảo chờ rồi thử lại", async (_ten, nut, duong) => {
    await danVaXemTruoc()
    server.use(http.post(duong, () => HttpResponse.json({ detail: "x" }, { status: 401 })), KHONG_LAM_MOI_DUOC_PHIEN)
    fireEvent.click(screen.getByTestId(nut))
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(SESSION_NOT_RENEWED_MESSAGE)
    expect(screen.getByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
  })

  it("xem trước hỏng vì mất kết nối ⇒ danh sách đã dán còn, câu lỗi bảo bấm đúng nút Xem trước", async () => {
    await danVaXemTruoc()
    server.use(http.post(`${RS}/3/members/preview`, () => HttpResponse.error()))
    const nut = screen.getByTestId("dan-xem-truoc-nut")
    fireEvent.click(nut)
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(readFailedMessage(NETWORK_DOWN, nut.textContent ?? ""))
    expect(screen.getByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
  })

  it("lệnh thêm em bị từ chối sau khi máy chủ đã thôi cho sửa danh sách ⇒ câu từ chối vẫn hiện trên trang", async () => {
    const tuChoi = await themRoiMatQuyen()
    expect(screen.queryByTestId("dan-loi")).toBeNull()
    await tuChoi()
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(FROZEN_MESSAGE)
    expect(screen.getByTestId("dan-loi-dong")).toBeInTheDocument()
  })

  it("M5 409 STALE ⇒ bảo xem trước lại, bản xem trước cũ mất, danh sách đã dán CÒN", async () => {
    await danVaXacNhan(STALE_409)
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent(PREVIEW_STALE)
    expect(screen.queryByTestId("dan-xem-truoc")).toBeNull()
    expect(screen.getByTestId("dan-xac-nhan")).toBeDisabled()
    expect(screen.getByTestId("dan-ma")).toHaveValue("000000000001\n000000000002")
  })

  it("M5 400 review_members_invalid ⇒ hiện từng hồ sơ sai, phải xem trước lại", async () => {
    await danVaXacNhan(() =>
      HttpResponse.json(
        {
          reason_code: "review_members_invalid",
          detail: "<câu máy chủ>",
          rows: [{ line_no: 2, error_code: "already_member", text: "<đã có trong danh sách>" }],
        },
        { status: 400 },
      ),
    )
    expect(await screen.findByTestId("dan-loi")).toHaveTextContent("Hồ sơ thứ 2: <đã có trong danh sách>")
    expect(screen.queryByTestId("dan-xem-truoc")).toBeNull()
  })

  it("M6 409 STALE ⇒ báo ở khung, khung và lý do đang gõ còn nguyên", async () => {
    mayChu(sessionDanhSachGia())
    server.use(
      http.get(`${RS}/3/members/501`, () =>
        HttpResponse.json(memberDetailGia()),
      ),
      http.post(`${RS}/3/members/501/remove`, STALE_409),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
    fireEvent.click(await screen.findByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "<lý do>" } })
    await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("bo-xac-nhan"))
    await waitFor(() => expect(screen.getByTestId("bo-loi")).toHaveTextContent(MEMBER_STALE))
    expect(screen.getByTestId("bo-ly-do")).toHaveValue("<lý do>")
  })

  it("M7 409 người khác vừa đổi ⇒ câu riêng, chữ đang gõ còn, 'Hiện có' là bản mới; xem lại rồi Lưu ⇒ gửi theo bản mới và đóng hộp", async () => {
    mayChu(sessionDanhSachGia())
    const than: Record<string, unknown>[] = []
    server.use(
      http.put(`${RS}/3/old-decision`, async ({ request }) => {
        than.push((await request.json()) as Record<string, unknown>)
        if (than.length > 1) return HttpResponse.json(sessionDanhSachGia())
        // người khác đã lưu số 1800 ⇒ lượt đọc lại E3 sau lỗi trả giá trị ấy
        mayChu(sessionDanhSachGia({ old_decision: { number: "1800", signed_on: "2026-08-20" } }))
        return HttpResponse.json(
          { reason_code: "review_old_decision_changed", detail: "<câu máy chủ>", error_code: "REVIEW_OLD_DECISION_CHANGED" },
          { status: 409 },
        )
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    expect(screen.getByTestId("qd-hien-co")).toHaveTextContent("Hiện có: Số 1786 ngày 12/08/2026")
    fireEvent.change(screen.getByTestId("sua-qd-so"), { target: { value: "1787" } })
    fireEvent.click(screen.getByTestId("qd-luu"))
    const loi = await screen.findByTestId("qd-loi")
    expect(loi).toHaveTextContent(OLD_DECISION_STALE)
    expect(loi).not.toHaveTextContent("<câu máy chủ>")
    expect(screen.getByTestId("sua-qd-so")).toHaveValue("1787")
    await waitFor(() => expect(screen.getByTestId("qd-hien-co")).toHaveTextContent("Hiện có: Số 1800 ngày 20/08/2026"))
    fireEvent.click(await screen.findByTestId("doi-qd-da-xem"))
    await waitFor(() => expect(screen.getByTestId("qd-luu")).toBeEnabled())
    fireEvent.click(screen.getByTestId("qd-luu"))
    await waitFor(() => expect(screen.queryByTestId("hop-quyet-dinh-cu")).toBeNull())
    expect(than.map((t) => [t.number, t.expected_number, t.expected_signed_on])).toEqual([
      ["1787", "1786", "2026-08-12"],
      ["1787", "1800", "2026-08-20"],
    ])
  })

  it("M7 409 rồi trang tải lại lỗi ⇒ câu từ chối ở ngay trang lỗi; tải được thì hộp hiện lại, chữ đã gõ và câu ấy còn", async () => {
    mayChu(sessionDanhSachGia())
    server.use(
      http.put(`${RS}/3/old-decision`, () => {
        server.use(http.get(`${RS}/3`, () => HttpResponse.json({ detail: "x" }, { status: 429 })))
        return HttpResponse.json(
          { reason_code: "review_old_decision_changed", detail: "<câu máy chủ>", error_code: "REVIEW_OLD_DECISION_CHANGED" },
          { status: 409 },
        )
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    fireEvent.change(screen.getByTestId("sua-qd-so"), { target: { value: "1787" } })
    fireEvent.click(screen.getByTestId("qd-luu"))
    await screen.findByTestId("lan-xet-loi")
    expect(screen.getByTestId("qd-loi")).toHaveTextContent(`${OLD_DECISION_FACT} ${RELOAD_FAILED}`)
    mayChu(sessionDanhSachGia({ old_decision: { number: "1800", signed_on: "2026-08-20" } }))
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("hop-quyet-dinh-cu")).toBeInTheDocument()
    expect(screen.getByTestId("qd-loi")).toHaveTextContent(OLD_DECISION_STALE)
    expect(screen.getByTestId("sua-qd-so")).toHaveValue("1787")
    expect(screen.getByTestId("qd-luu")).toBeDisabled()
    expect(screen.getByTestId("doi-qd")).toBeInTheDocument()
  })

  it("M7 409, máy chủ thôi cho sửa ⇒ hộp đóng, câu từ chối còn trên trang tới khi bấm Đóng", async () => {
    mayChu(sessionDanhSachGia())
    server.use(
      http.put(`${RS}/3/old-decision`, () => {
        mayChu(sessionDanhSachGia({ status: "locked", available_actions: [] }))
        return HttpResponse.json(
          { reason_code: "review_old_decision_changed", detail: "<câu máy chủ>", error_code: "REVIEW_OLD_DECISION_CHANGED" },
          { status: 409 },
        )
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    fireEvent.click(screen.getByTestId("qd-luu"))
    const nut = await screen.findByTestId("qd-loi-dong")
    expect(screen.queryByTestId("hop-quyet-dinh-cu")).toBeNull()
    expect(screen.getByTestId("qd-loi")).toHaveTextContent(`${NOT_WRITTEN} ${OLD_DECISION_FACT}`)
    fireEvent.click(nut)
    expect(screen.queryByTestId("qd-loi")).toBeNull()
  })

  it("Quyết định cũ đổi ở nơi khác và E3 đã tải lại ngầm lúc đang gõ ⇒ khoá Lưu tới khi xem lại, không ghi đè im lặng", async () => {
    mayChu(sessionDanhSachGia())
    const than: Record<string, unknown>[] = []
    server.use(
      http.put(`${RS}/3/old-decision`, async ({ request }) => {
        than.push((await request.json()) as Record<string, unknown>)
        return HttpResponse.json(sessionDanhSachGia())
      }),
    )
    const { queryClient } = await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    fireEvent.change(screen.getByTestId("sua-qd-so"), { target: { value: "1787" } })
    mayChu(sessionDanhSachGia({ old_decision: { number: "1800", signed_on: "2026-08-20" } }))
    await act(() => queryClient.invalidateQueries({ queryKey: reviewSessionKeys.detail(3) }))
    await waitFor(() => expect(screen.getByTestId("qd-hien-co")).toHaveTextContent("Hiện có: Số 1800 ngày 20/08/2026"))
    const xem = await screen.findByTestId("doi-qd-da-xem")
    expect(screen.getByTestId("qd-luu")).toBeDisabled()
    expect(screen.getByTestId("sua-qd-so")).toHaveValue("1787")
    expect(than).toHaveLength(0)
    fireEvent.click(xem)
    fireEvent.click(screen.getByTestId("qd-luu"))
    await waitFor(() => expect(screen.queryByTestId("hop-quyet-dinh-cu")).toBeNull())
    expect(than.map((t) => [t.number, t.expected_number, t.expected_signed_on])).toEqual([["1787", "1800", "2026-08-20"]])
  })

  it("Quyết định cũ: bị từ chối vì lý do khác mà giá trị đang lưu cũng đổi ⇒ vẫn phải xem lại mới Lưu được", async () => {
    mayChu(sessionDanhSachGia())
    const than: Record<string, unknown>[] = []
    server.use(
      http.put(`${RS}/3/old-decision`, async ({ request }) => {
        than.push((await request.json()) as Record<string, unknown>)
        mayChu(sessionDanhSachGia({ old_decision: null }))
        return HttpResponse.json({ detail: "Admission frozen", code: "ADMISSION_FROZEN" }, { status: 503 })
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    fireEvent.click(screen.getByTestId("qd-luu"))
    await screen.findByTestId("qd-loi")
    await waitFor(() => expect(screen.getByTestId("qd-hien-co")).toHaveTextContent("Chưa gắn Quyết định cũ"))
    const xem = await screen.findByTestId("doi-qd-da-xem")
    expect(screen.getByTestId("qd-luu")).toBeDisabled()
    fireEvent.click(xem)
    fireEvent.click(screen.getByTestId("qd-luu"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than.map((t) => t.expected_number)).toEqual(["1786", null])
  })

  it("M3 lỗi (thân tệp là JSON lỗi) ⇒ hiện câu lỗi, KHÔNG lưu tệp", async () => {
    mayChu(sessionDanhSachGia())
    server.use(http.get(`${RS}/3/members/export`, () => HttpResponse.json({ detail: "Rate limit exceeded" }, { status: 429 })))
    await moTrang()
    await screen.findByTestId("em-501")
    fireEvent.click(screen.getByTestId("tai-toan-bo"))
    expect(await screen.findByTestId("tai-loi")).toBeInTheDocument()
    expect(downloadBlob).not.toHaveBeenCalled()
  })

  it("bỏ bộ lọc trong lúc tải tệp theo bộ lọc, lỗi về sau ⇒ câu lỗi không gọi tên nút nào, vì nút vừa bấm đã khoá", async () => {
    mayChu(sessionDanhSachGia())
    const giu: { tha?: () => void } = {}
    server.use(
      http.get(`${RS}/3/members/export`, async () => {
        await new Promise<void>((xong) => (giu.tha = xong))
        return HttpResponse.error()
      }),
    )
    await moTrang()
    await screen.findByTestId("em-501")
    fireEvent.click(screen.getByTestId("o-dem-action_needed"))
    await waitFor(() => expect(screen.getByTestId("tai-theo-loc")).toBeEnabled())
    fireEvent.click(screen.getByTestId("tai-theo-loc"))
    fireEvent.click(screen.getByTestId("o-dem-action_needed"))
    await waitFor(() => expect(giu.tha).toBeDefined())
    giu.tha?.()
    const cau = (await screen.findByTestId("tai-loi")).textContent
    expect(cau).toBe(readFailedMessage(NETWORK_DOWN, null))
    for (const nut of [EXPORT_ALL, EXPORT_FILTERED, "bấm"]) expect(cau).not.toContain(nut)
    await waitFor(() => expect(screen.getByTestId("tai-toan-bo")).toBeEnabled())
    expect(screen.getByTestId("tai-toan-bo")).toHaveTextContent(EXPORT_ALL)
    expect(screen.getByTestId("tai-theo-loc")).toHaveTextContent(EXPORT_FILTERED)
    expect(screen.getByTestId("tai-theo-loc")).toBeDisabled()
  })
})

describe("S1 — bỏ em, sửa Quyết định cũ, tải tệp", () => {
  it("bỏ em: lý do trắng ⇒ khoá; gửi lý do đã cắt + version của E3", async () => {
    mayChu(sessionDanhSachGia())
    const than: unknown[] = []
    server.use(
      http.get(`${RS}/3/members/501`, () =>
        HttpResponse.json(memberDetailGia()),
      ),
      http.post(`${RS}/3/members/501/remove`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 3, member_count: 1 }))
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("em-501-chi-tiet"))
    expect(await screen.findByTestId("khung-muc")).toHaveTextContent("Mở hồ sơ để duyệt từng giấy.")
    fireEvent.click(screen.getByTestId("bo-mo"))
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: "   " } })
    expect(screen.getByTestId("bo-xac-nhan")).toBeDisabled()
    fireEvent.change(screen.getByTestId("bo-ly-do"), { target: { value: " <lý do>  " } })
    await waitFor(() => expect(screen.getByTestId("bo-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("bo-xac-nhan"))
    await waitFor(() => expect(screen.queryByTestId("khung-ho-so")).toBeNull())
    expect(than).toEqual([{ reason: "<lý do>", version: 2 }])
  })

  it("sửa Quyết định cũ: gửi đủ bốn trường; chỉ còn một nửa ⇒ khoá nút", async () => {
    mayChu(sessionDanhSachGia())
    const than: unknown[] = []
    server.use(
      http.put(`${RS}/3/old-decision`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia())
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    fireEvent.change(screen.getByTestId("sua-qd-so"), { target: { value: "" } })
    expect(screen.getByTestId("qd-luu")).toBeDisabled()
    fireEvent.change(screen.getByTestId("sua-qd-so"), { target: { value: "1787" } })
    await waitFor(() => expect(screen.getByTestId("qd-luu")).toBeEnabled())
    fireEvent.click(screen.getByTestId("qd-luu"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      number: "1787",
      signed_on: "2026-08-12",
      expected_number: "1786",
      expected_signed_on: "2026-08-12",
    })
  })

  it("tải toàn bộ ⇒ M3 không tham số; theo bộ lọc ⇒ mang đúng bộ lọc", async () => {
    mayChu(sessionDanhSachGia())
    const goi: string[] = []
    server.use(
      http.get(`${RS}/3/members/export`, ({ request }) => {
        goi.push(new URL(request.url).search)
        return new HttpResponse("tep-gia", {
          headers: { "Content-Disposition": 'attachment; filename="kiem-ho-so-lan-xet-3-nam-2026.xlsx"' },
        })
      }),
    )
    await moTrang()
    await screen.findByTestId("em-501")
    expect(screen.getByTestId("tai-theo-loc")).toBeDisabled()
    fireEvent.click(screen.getByTestId("tai-toan-bo"))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect(downloadBlob).toHaveBeenLastCalledWith(expect.anything(), "kiem-ho-so-lan-xet-3-nam-2026.xlsx")
    fireEvent.click(screen.getByTestId("o-dem-action_needed"))
    await waitFor(() => expect(screen.getByTestId("tai-theo-loc")).toBeEnabled())
    fireEvent.click(screen.getByTestId("tai-theo-loc"))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(2))
    expect(goi).toEqual(["", "?result=action_needed"])
  })

  it("đang tìm ⇒ tệp KHÔNG theo ô tìm và màn nói rõ; chỉ có chữ tìm thì nút 'theo bộ lọc' vẫn khoá", async () => {
    // Biến thể phá: đưa `q` vào tham số tải ⇒ ĐỎ.
    mayChu(sessionDanhSachGia())
    mayChuTim()
    const goi: string[] = []
    server.use(
      http.get(`${RS}/3/members/export`, ({ request }) => {
        goi.push(new URL(request.url).search)
        return new HttpResponse("tep-gia")
      }),
    )
    await moTrang()
    await screen.findByTestId("em-501")
    expect(screen.queryByTestId("tai-khong-theo-tim")).toBeNull()
    tim("an")
    expect(await screen.findByTestId("tai-khong-theo-tim")).toHaveTextContent(EXPORT_IGNORES_SEARCH)
    expect(screen.getByTestId("tai-theo-loc")).toBeDisabled()
    fireEvent.click(screen.getByTestId("o-dem-action_needed"))
    await waitFor(() => expect(screen.getByTestId("tai-theo-loc")).toBeEnabled())
    fireEvent.click(screen.getByTestId("tai-theo-loc"))
    await waitFor(() => expect(goi).toEqual(["?result=action_needed"]))
  })
})
