/**
 * Gói 403 lịch hẹn (quyết định owner 08-12) — ô "Nhịp hẹn" trên thanh đầu trang và bong bóng "Trợ lý nhắc hẹn" đi theo quyền menu.
 *
 * Bối cảnh: máy chủ chỉ cho `GET /api/leads/my/appointments` những vai được `GET /api/leads` (Admin, Quản lý, Cán bộ); Kế toán,
 * user, Cộng tác viên bị Casbin từ chối ⇒ trước gói này mỗi trang tải xong để lại một 403 (rồi mới ẩn nhờ `isForbiddenError`).
 * Luật mới: quyền hiện ô lịch hẹn "mượn" cổng menu của mục "Danh sách lead" (`/leads`) — người không có mục ấy (hoặc menu chưa
 * sẵn sàng / lỗi, kể cả 403 buộc đổi mật khẩu) thì KHÔNG vẽ và KHÔNG gọi API lịch hẹn. Cổng mượn chỉ đúng khi hai quyền máy chủ
 * đi cùng nhau: ca khoá phía máy chủ ở `Backend_FastAPI/tests/unit/test_casbin_phase3_routes.py`.
 *
 * Giữ nguyên đường dự phòng: vai tuỳ biến có menu `/leads` mà máy chủ vẫn trả 403 lịch hẹn ⇒ vẫn ẩn (`isForbiddenError`).
 *
 * Đo ở tầng hook THẬT, mỗi ca MỘT nơi dùng, để gỡ cổng của nơi nào thì đúng ca của nơi ấy đỏ:
 *  - G5 ô lịch hẹn trên thanh đầu (`AppointmentReminder`);
 *  - G6 bong bóng trợ lý (`AppointmentAssistant`) — vẽ MỘT MÌNH: hai nơi dùng CHUNG khoá truy vấn, vẽ chung thì chặn ở một nơi che
 *    mất lỗi của nơi kia;
 *  - G7 menu đang tải / lỗi ⇒ cả hai cùng im;
 *  - G5c đường dự phòng 403.
 *
 * Mỗi ca "vắng" chỉ kiểm SAU một mốc dương (menu đã `ready`, mọi truy vấn xử lý xong) và đi kèm ca đối chứng "có". Dữ liệu giả.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  API,
  choNhip,
  choTruyVanXong,
  datNguoiTrongKho,
  mocCoMenu,
  mocMenuMayChu,
  nguoiThu,
  type PhanHoiMenu,
} from "@/test/navigation-test-helpers"
import { useAuthStore } from "@/lib/stores/auth.store"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { TooltipProvider } from "@/components/ui/tooltip"
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { AppointmentAssistant } from "@/components/leads/AppointmentAssistant"
import { AppointmentReminder } from "@/components/leads/AppointmentReminder"

// ---------------------------------------------------------------------------------------------------------------------------------
// Giả lập (hàm thường, KHÔNG vi.fn — cấu hình `mockReset: true` xoá cài đặt của vi.fn giữa các ca)
// ---------------------------------------------------------------------------------------------------------------------------------

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({
    push: () => undefined,
    replace: () => undefined,
    back: () => undefined,
    forward: () => undefined,
    refresh: () => undefined,
    prefetch: () => Promise.resolve(),
  }),
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: useAuthStore((s) => s.user) }) }))

chanRequestRo()

// ---------------------------------------------------------------------------------------------------------------------------------
// Dữ liệu giả + máy chủ giả CÓ BỘ ĐẾM
// ---------------------------------------------------------------------------------------------------------------------------------

const LICH_HEN = {
  server_time: "2026-12-06T01:00:00Z",
  scope: "own",
  overdue_count: 0,
  upcoming_count: 1,
  appointments: [
    {
      lead_id: 41,
      lead_name: "Lead thử 41",
      phone: "0900000041",
      source: "website",
      scheduled_at: "2026-12-06T03:00:00Z",
      is_overdue: false,
      degree_level: null,
      major: null,
      officer_name: null,
    },
  ],
}

/** Máy chủ giả cho `GET /api/leads/my/appointments`: `ma` ⇒ trả lỗi mã ấy; không có ⇒ 200. Trả bộ đếm số request. */
function mocLichHen(ma?: number): { lichHen: number } {
  const dem = { lichHen: 0 }
  server.use(
    http.get(`${API}/api/leads/my/appointments`, () => {
      dem.lichHen += 1
      if (ma !== undefined) return HttpResponse.json({ detail: `lỗi giả ${ma}` }, { status: ma })
      return HttpResponse.json(LICH_HEN)
    }),
  )
  return dem
}

// ---------------------------------------------------------------------------------------------------------------------------------
// Dựng cây + mốc
// ---------------------------------------------------------------------------------------------------------------------------------

/** Đo chuỗi lọc THẬT ngay trong cây: trạng thái quyền menu + các href đang hiện. */
function DoMenu() {
  const { navigation, permission } = useVisibleNavigation()
  const hrefs = flattenNavigation(navigation)
    .map((i) => i.href ?? "")
    .filter((h) => h !== "")
  return <div hidden data-testid="do-menu" data-trang-thai={permission.status} data-hrefs={hrefs.join(" ")} />
}

const trangThaiMenu = () => screen.getByTestId("do-menu").getAttribute("data-trang-thai")
const hrefsMenu = () => (screen.getByTestId("do-menu").getAttribute("data-hrefs") ?? "").split(" ")

/** Số mục menu KHÁC `/leads` đang hiện — mốc dương "menu đã về và còn mục khác", để "vắng /leads" không xanh vì menu rỗng. */
const soMucKhac = () => hrefsMenu().filter((h) => h !== "" && h !== "/leads").length

function moTrang(vai: string, ve: () => ReactNode, ...luot: PhanHoiMenu[]) {
  datNguoiTrongKho(nguoiThu(7, vai))
  const may = mocMenuMayChu(...luot)
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 5 } } })
  const { unmount } = render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        {ve()}
        <DoMenu />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { qc, may, unmount }
}

/** Mốc dương: menu đã về đúng trạng thái `trangThai` + mọi truy vấn đã xử lý xong (không còn gì đang bay). */
async function choMenu(qc: QueryClient, trangThai: "ready" | "error" | "password_change_required") {
  await waitFor(() => expect(trangThaiMenu()).toBe(trangThai))
  await choTruyVanXong(qc, waitFor)
}

const oLichHen = () => screen.queryByRole("button", { name: /^Lịch hẹn/ })
const bongBongTroLy = () => screen.queryByRole("button", { name: /Trợ lý nhắc hẹn/ })

/** Cả hai nơi dùng lịch hẹn trong MỘT cây — cho ca đo "menu chưa sẵn sàng / lỗi". */
const veCaHaiNoi = () => (
  <>
    <AppointmentReminder />
    <AppointmentAssistant />
  </>
)

beforeEach(() => {
  mocCoMenu()
  localStorage.clear()
})

afterEach(() => {
  datNguoiTrongKho(null)
  localStorage.clear()
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G5 — ô lịch hẹn trên thanh đầu
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G5 — ô 'Nhịp hẹn' trên thanh đầu trang", () => {
  it("G5 máy chủ bỏ /leads ⇒ KHÔNG vẽ ô lịch hẹn và 0 request lịch hẹn", async () => {
    const dem = mocLichHen()
    const { qc } = moTrang("officer", () => <AppointmentReminder />, { kieu: "ok", bo: ["/leads"] })
    await choMenu(qc, "ready")
    // Mốc dương: menu đã về VÀ đúng là không có mục này (không phải "chưa về").
    expect(hrefsMenu()).not.toContain("/leads")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(oLichHen()).toBeNull()
    expect(dem.lichHen).toBe(0)
  })

  it("G5 đối chứng: máy chủ trả /leads ⇒ CÓ ô lịch hẹn và có request lịch hẹn", async () => {
    const dem = mocLichHen()
    const { qc } = moTrang("officer", () => <AppointmentReminder />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/leads")

    expect(await screen.findByRole("button", { name: /^Lịch hẹn/ })).toBeInTheDocument()
    await waitFor(() => expect(dem.lichHen).toBeGreaterThanOrEqual(1))
  })

  it("G5c đường dự phòng giữ nguyên: menu có /leads mà máy chủ lịch hẹn trả 403 ⇒ vẫn ẩn (vai tuỳ biến lệch quyền)", async () => {
    const dem = mocLichHen(403)
    const { qc } = moTrang("officer", veCaHaiNoi, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/leads")
    await waitFor(() => expect(dem.lichHen).toBeGreaterThanOrEqual(1))
    await choTruyVanXong(qc, waitFor)
    await choNhip()

    expect(oLichHen()).toBeNull()
    expect(bongBongTroLy()).toBeNull()
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G6 — bong bóng trợ lý
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G6 — bong bóng 'Trợ lý nhắc hẹn' (vẽ MỘT MÌNH, không kèm ô trên thanh đầu)", () => {
  it("G6 máy chủ bỏ /leads ⇒ KHÔNG vẽ bong bóng và 0 request lịch hẹn", async () => {
    const dem = mocLichHen()
    const { qc } = moTrang("officer", () => <AppointmentAssistant />, { kieu: "ok", bo: ["/leads"] })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).not.toContain("/leads")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(bongBongTroLy()).toBeNull()
    expect(dem.lichHen).toBe(0)
  })

  it("G6 đối chứng: máy chủ trả /leads ⇒ CÓ bong bóng và có request lịch hẹn", async () => {
    const dem = mocLichHen()
    const { qc } = moTrang("officer", () => <AppointmentAssistant />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/leads")

    expect(await screen.findByRole("button", { name: /Trợ lý nhắc hẹn/ })).toBeInTheDocument()
    await waitFor(() => expect(dem.lichHen).toBeGreaterThanOrEqual(1))
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G7 — menu chưa sẵn sàng / lỗi ⇒ đóng an toàn
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G7 — menu chưa sẵn sàng hoặc lỗi ⇒ không ô lịch hẹn, không bong bóng, không request lịch hẹn", () => {
  it("G7a đang tải menu (máy chủ chưa trả) ⇒ cả hai nơi im; menu về đủ ⇒ mới vẽ và gọi (đối chứng)", async () => {
    const dem = mocLichHen()
    const { may } = moTrang("officer", veCaHaiNoi, { kieu: "treo" })
    await waitFor(() => expect(may.so()).toBe(1))
    await choNhip(100)

    expect(trangThaiMenu()).toBe("loading")
    expect(oLichHen()).toBeNull()
    expect(bongBongTroLy()).toBeNull()
    expect(dem.lichHen).toBe(0)

    // Đối chứng: cùng cây, menu về đủ ⇒ cả hai thật sự chạy (không phải cây hỏng nên im).
    may.tha()
    await waitFor(() => expect(trangThaiMenu()).toBe("ready"))
    expect(await screen.findByRole("button", { name: /^Lịch hẹn/ })).toBeInTheDocument()
    expect(await screen.findByRole("button", { name: /Trợ lý nhắc hẹn/ })).toBeInTheDocument()
    await waitFor(() => expect(dem.lichHen).toBeGreaterThanOrEqual(1))
  })

  it("G7b menu lỗi 404 ⇒ cả hai nơi im", async () => {
    const dem = mocLichHen()
    const { qc, may } = moTrang("officer", veCaHaiNoi, { kieu: "ma", ma: 404 })
    await choMenu(qc, "error")
    expect(may.so()).toBeGreaterThanOrEqual(1)
    await choNhip()

    expect(oLichHen()).toBeNull()
    expect(bongBongTroLy()).toBeNull()
    expect(dem.lichHen).toBe(0)
  })

  it("G7d chế độ buộc đổi mật khẩu (menu trả 403 PASSWORD_CHANGE_REQUIRED) ⇒ menu ở trạng thái 'password_change_required', cả hai nơi im", async () => {
    // Đang ở trang có form đổi mật khẩu (`/settings`) thì `client.ts` chỉ từ chối lời gọi, không chuyển trang (F131) — như
    // F-L2-20 ở `useNavigationPermissions.test.tsx`. Từ gói câu menu (#785), 403 mã này cho trạng thái RIÊNG
    // `password_change_required` (không còn là `error`); cửa `useNavPathGate` chỉ mở ở `ready` nên vẫn phải im.
    window.history.pushState({}, "", "/settings")
    try {
      const dem = mocLichHen()
      const { qc, may } = moTrang("officer", veCaHaiNoi, {
        kieu: "ma",
        ma: 403,
        than: { detail: { code: "PASSWORD_CHANGE_REQUIRED" } },
      })
      await choMenu(qc, "password_change_required")
      expect(may.so()).toBeGreaterThanOrEqual(1)
      await choNhip()

      expect(oLichHen()).toBeNull()
      expect(bongBongTroLy()).toBeNull()
      expect(dem.lichHen).toBe(0)
      expect(window.location.pathname).toBe("/settings")
    } finally {
      window.history.pushState({}, "", "/")
    }
  })
})
