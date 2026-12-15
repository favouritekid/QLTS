/**
 * Gói 403 chuông (quyết định owner 08-12) — chuông thông báo và MỌI truy vấn thông báo đi theo quyền menu.
 *
 * Bối cảnh: máy chủ từ chối `GET /api/notifications` với Cộng tác viên (vai chỉ có `/api/ctv/*` + `/api/profile` — xem ghi chú R126
 * ở `lib/config/navigation.ts`), mà giao diện vẫn gọi vô điều kiện từ chuông, thanh bên, thanh dưới và (tuỳ chọn thông báo)
 * `SocketHandler` ⇒ mỗi trang tải xong để lại 403 trong nhật ký. Luật ở đây: người KHÔNG có mục "Thông báo của tôi"
 * (`/notifications`) trong menu máy chủ thì không có chuông và KHÔNG request nào tới `/api/notifications*`; menu chưa sẵn sàng /
 * lỗi ⇒ cũng không (đóng an toàn).
 *
 * Quyền thật vẫn do Casbin ở máy chủ giữ — đây chỉ là bớt hỏi thừa, KHÔNG phải rào bảo mật. Giao diện không tự kiểm `user.role`:
 * câu hỏi "được vào hộp thông báo không" đi qua đúng cổng menu (`useNavPathGate` / danh sách đã lọc của `useVisibleNavigation`).
 *
 * Đo ở tầng hook THẬT, mỗi ca MỘT nơi gọi, để gỡ cổng của nơi nào thì đúng ca của nơi ấy đỏ:
 *  - G1 chuông (`NotificationDropdown`, khoá danh sách `page_size=10`);
 *  - G2 thanh bên (`AppSidebar`, khoá huy hiệu `page_size=1`);
 *  - G3 thanh dưới di động (`MobileBottomNav`, CÙNG khoá huy hiệu với thanh bên — chỉ vẽ một mình để chặn ở thanh bên không
 *    che mất lỗi của thanh dưới);
 *  - G4 `SocketHandler` (`/api/notifications/preferences`);
 *  - G7 menu đang tải / lỗi (kể cả 403 buộc đổi mật khẩu) ⇒ cả bốn nơi cùng im.
 *
 * Mỗi ca "vắng" chỉ kiểm SAU một mốc dương (menu đã `ready`, mọi truy vấn xử lý xong) và đi kèm ca đối chứng "có" — không có
 * mốc dương thì "0 request" xanh chỉ vì chưa kịp gọi. Dữ liệu giả, không PII thật.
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
import { useUIStore } from "@/lib/stores/ui.store"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { TooltipProvider } from "@/components/ui/tooltip"
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { NotificationDropdown } from "@/components/notifications/NotificationDropdown"

import { AppSidebar } from "./dashboard/AppSidebar"
import { MobileBottomNav } from "./dashboard/MobileBottomNav"
import { SocketHandler } from "./SocketHandler"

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

// Làm mới token chủ động không thuộc phạm vi (để chạy là phát `POST /api/auth/refresh` thật lúc mount — luồng mạng không ai canh ở đây).
vi.mock("@/hooks/useProactiveTokenRefresh", () => ({
  useProactiveTokenRefresh: () => undefined,
}))

// Ổ cắm socket giả, KHÔNG kết nối (`connected: false`): `SocketHandler` chỉ cần đăng ký / gỡ nhận sự kiện; mục đo ở đây là các truy
// vấn nó dựng lúc mount, không phải sự kiện socket.
const socketGia = {
  connected: false,
  on: () => undefined,
  off: () => undefined,
  onAny: () => undefined,
  offAny: () => undefined,
  emit: () => undefined,
}
vi.mock("@/lib/socket/client", () => ({
  socketService: {
    getSocket: () => socketGia,
    connect: () => undefined,
    disconnect: () => undefined,
    isConnected: () => false,
  },
  // Q-1 lần 4: `SocketHandler` đăng ký listener qua façade `socket` (sổ của dịch vụ) — ở đây không gắn đi đâu cả.
  socket: {
    on: () => undefined,
    off: () => undefined,
    onAny: () => undefined,
    offAny: () => undefined,
    emit: () => undefined,
  },
}))

chanRequestRo()

// ---------------------------------------------------------------------------------------------------------------------------------
// Dữ liệu giả + máy chủ giả CÓ BỘ ĐẾM
// ---------------------------------------------------------------------------------------------------------------------------------

const THONG_BAO = {
  total_count: 1,
  unread_count: 1,
  notifications: [
    {
      id: 901,
      user_id: 7,
      type: "info",
      title: "Thông báo thử 901",
      message: "Nội dung giả",
      link: null,
      data: null,
      is_read: false,
      created_at: "2026-12-01T01:00:00Z",
      read_at: null,
    },
  ],
}

const TUY_CHON_THONG_BAO = { in_app_enabled: true, sound_enabled: false, browser_enabled: false }

/** Thẻ tài chính — thanh bên của vai có mục tài chính gọi API này; cần handler để không thành request rò. */
const TAI_CHINH = {
  pending_fees_count: 5,
  pending_fees_amount: "0",
  pending_payments_count: 17,
  overdue_invoices_count: 23,
  overdue_amount: "0",
  today_collections: "0",
  monthly_collections: "0",
  period_collections: "0",
  period_start: "2026-11-30",
  period_end: "2026-12-06",
  pending_overpayments_count: 0,
  pending_refunds_count: 0,
  outstanding_total: "0",
}

interface DemThongBao {
  /** `GET /api/notifications?page_size=10` — khoá của chuông. */
  chuong: number
  /** `GET /api/notifications?page_size=1` — khoá huy hiệu của thanh bên + thanh dưới. */
  huyHieu: number
  /** `GET /api/notifications` với cỡ trang khác — không nơi nào của bộ ca này dựng; phải luôn 0. */
  khac: number
  /** `GET /api/notifications/preferences` — của `SocketHandler`. */
  tuyChon: number
}

/** Máy chủ giả cho hai họ đường `/api/notifications*`, tách theo `page_size` để biết NƠI NÀO đã gọi. */
function mocThongBao(): DemThongBao {
  const dem: DemThongBao = { chuong: 0, huyHieu: 0, khac: 0, tuyChon: 0 }
  server.use(
    http.get(`${API}/api/notifications/preferences`, () => {
      dem.tuyChon += 1
      return HttpResponse.json(TUY_CHON_THONG_BAO)
    }),
    http.get(`${API}/api/notifications`, ({ request }) => {
      const coTrang = new URL(request.url).searchParams.get("page_size")
      if (coTrang === "10") dem.chuong += 1
      else if (coTrang === "1") dem.huyHieu += 1
      else dem.khac += 1
      return HttpResponse.json(THONG_BAO)
    }),
    http.get(`${API}/api/finance/dashboard`, () => HttpResponse.json(TAI_CHINH)),
  )
  return dem
}

const tongRequest = (d: DemThongBao) => d.chuong + d.huyHieu + d.khac + d.tuyChon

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

/** Số mục menu KHÁC `/notifications` đang hiện — mốc dương "menu đã về và còn mục khác", để "vắng /notifications" không xanh vì menu rỗng. */
const soMucKhac = () => hrefsMenu().filter((h) => h !== "" && h !== "/notifications").length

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

const nutChuong = () => screen.queryByRole("button", { name: "Thông báo" })

/** Cả bốn nơi gọi `/api/notifications*` trong MỘT cây — cho ca đo "menu chưa sẵn sàng / lỗi". */
const veCaBonNoi = () => (
  <>
    <NotificationDropdown />
    <AppSidebar />
    <MobileBottomNav />
    <SocketHandler />
  </>
)

beforeEach(() => {
  mocCoMenu()
  localStorage.clear()
  useUIStore.setState({ isSidebarCollapsed: false })
})

afterEach(() => {
  datNguoiTrongKho(null)
  localStorage.clear()
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G1 — chuông
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G1 — chuông thông báo", () => {
  it("G1 máy chủ bỏ /notifications ⇒ KHÔNG có nút chuông và 0 request danh sách chuông", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <NotificationDropdown />, { kieu: "ok", bo: ["/notifications"] })
    await choMenu(qc, "ready")
    // Mốc dương: menu đã về VÀ đúng là không có mục này (không phải "chưa về").
    expect(hrefsMenu()).not.toContain("/notifications")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(nutChuong()).toBeNull()
    expect(tongRequest(dem)).toBe(0)
  })

  it("G1 đối chứng: máy chủ trả /notifications ⇒ CÓ nút chuông và có request danh sách chuông", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <NotificationDropdown />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/notifications")

    expect(await screen.findByRole("button", { name: "Thông báo" })).toBeInTheDocument()
    await waitFor(() => expect(dem.chuong).toBeGreaterThanOrEqual(1))
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G2 — thanh bên · G3 — thanh dưới di động
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G2 — huy hiệu thông báo ở thanh bên", () => {
  it("G2 máy chủ bỏ /notifications ⇒ 0 request huy hiệu", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <AppSidebar />, { kieu: "ok", bo: ["/notifications"] })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).not.toContain("/notifications")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(tongRequest(dem)).toBe(0)
  })

  it("G2 đối chứng: máy chủ trả /notifications ⇒ có request huy hiệu", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <AppSidebar />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/notifications")

    await waitFor(() => expect(dem.huyHieu).toBeGreaterThanOrEqual(1))
  })
})

describe("G3 — huy hiệu thông báo ở thanh dưới di động (vẽ RIÊNG, không kèm thanh bên)", () => {
  beforeEach(() => {
    // Thanh dưới chỉ vẽ khi thanh bên thu gọn.
    useUIStore.setState({ isSidebarCollapsed: true })
  })

  it("G3 máy chủ bỏ /notifications ⇒ 0 request huy hiệu", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <MobileBottomNav />, { kieu: "ok", bo: ["/notifications"] })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).not.toContain("/notifications")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(tongRequest(dem)).toBe(0)
  })

  it("G3 đối chứng: máy chủ trả /notifications ⇒ có request huy hiệu", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <MobileBottomNav />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/notifications")

    await waitFor(() => expect(dem.huyHieu).toBeGreaterThanOrEqual(1))
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G4 — tuỳ chọn thông báo của SocketHandler
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G4 — tuỳ chọn thông báo (`/api/notifications/preferences`) của SocketHandler", () => {
  it("G4 máy chủ bỏ /notifications ⇒ 0 request tuỳ chọn", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <SocketHandler />, { kieu: "ok", bo: ["/notifications"] })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).not.toContain("/notifications")
    expect(soMucKhac()).toBeGreaterThan(0)
    await choNhip()

    expect(tongRequest(dem)).toBe(0)
  })

  it("G4 đối chứng: máy chủ trả /notifications ⇒ có request tuỳ chọn", async () => {
    const dem = mocThongBao()
    const { qc } = moTrang("officer", () => <SocketHandler />, { kieu: "ok" })
    await choMenu(qc, "ready")
    expect(hrefsMenu()).toContain("/notifications")

    await waitFor(() => expect(dem.tuyChon).toBeGreaterThanOrEqual(1))
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// G7 — menu chưa sẵn sàng / lỗi ⇒ đóng an toàn
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G7 — menu chưa sẵn sàng hoặc lỗi ⇒ không chuông, không request thông báo nào", () => {
  it("G7a đang tải menu (máy chủ chưa trả) ⇒ cả bốn nơi im; menu về đủ ⇒ mới gọi (đối chứng)", async () => {
    const dem = mocThongBao()
    const { may } = moTrang("officer", veCaBonNoi, { kieu: "treo" })
    await waitFor(() => expect(may.so()).toBe(1))
    await choNhip(100)

    expect(trangThaiMenu()).toBe("loading")
    expect(nutChuong()).toBeNull()
    expect(tongRequest(dem)).toBe(0)

    // Đối chứng: cùng cây, menu về đủ ⇒ chuông + các truy vấn thật sự chạy (không phải cây hỏng nên im).
    may.tha()
    await waitFor(() => expect(trangThaiMenu()).toBe("ready"))
    expect(await screen.findByRole("button", { name: "Thông báo" })).toBeInTheDocument()
    await waitFor(() => {
      expect(dem.chuong).toBeGreaterThanOrEqual(1)
      expect(dem.huyHieu).toBeGreaterThanOrEqual(1)
      expect(dem.tuyChon).toBeGreaterThanOrEqual(1)
    })
  })

  it("G7b menu lỗi 404 ⇒ cả bốn nơi im", async () => {
    const dem = mocThongBao()
    const { qc, may } = moTrang("officer", veCaBonNoi, { kieu: "ma", ma: 404 })
    await choMenu(qc, "error")
    expect(may.so()).toBeGreaterThanOrEqual(1)
    await choNhip()

    expect(nutChuong()).toBeNull()
    expect(tongRequest(dem)).toBe(0)
  })

  it("G7c menu lỗi mạng ⇒ cả bốn nơi im", async () => {
    const dem = mocThongBao()
    const { qc, may } = moTrang("officer", veCaBonNoi, { kieu: "mang-dut" })
    await choMenu(qc, "error")
    expect(may.so()).toBeGreaterThanOrEqual(1)
    await choNhip()

    expect(nutChuong()).toBeNull()
    expect(tongRequest(dem)).toBe(0)
  })

  it("G7d chế độ buộc đổi mật khẩu (menu trả 403 PASSWORD_CHANGE_REQUIRED) ⇒ menu ở trạng thái 'password_change_required', cả bốn nơi im", async () => {
    // Đang ở trang có form đổi mật khẩu (`/settings`) thì `client.ts` chỉ từ chối lời gọi, không chuyển trang (F131) — như
    // F-L2-20 ở `useNavigationPermissions.test.tsx`. Từ gói câu menu (#785), 403 mã này cho trạng thái RIÊNG
    // `password_change_required` (không còn là `error`); cửa `useNavPathGate` chỉ mở ở `ready` nên vẫn phải im.
    window.history.pushState({}, "", "/settings")
    try {
      const dem = mocThongBao()
      const { qc, may } = moTrang("officer", veCaBonNoi, {
        kieu: "ma",
        ma: 403,
        than: { detail: { code: "PASSWORD_CHANGE_REQUIRED" } },
      })
      await choMenu(qc, "password_change_required")
      expect(may.so()).toBeGreaterThanOrEqual(1)
      await choNhip()

      expect(nutChuong()).toBeNull()
      expect(tongRequest(dem)).toBe(0)
      expect(window.location.pathname).toBe("/settings")
    } finally {
      window.history.pushState({}, "", "/")
    }
  })
})
