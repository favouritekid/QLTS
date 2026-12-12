/**
 * Gói 403 chuông + lịch hẹn (quyết định owner 08-12) — TẦNG KHUNG: đo ĐƯỜNG NỐI THẬT, không đo từng thành phần.
 *
 * Hai tệp `an-chuong-theo-quyen.test.tsx` và `an-lich-hen-theo-quyen.test.tsx` vẽ TỪNG nơi gọi một mình. Tệp này vẽ đúng thứ
 * `app/(dashboard)/layout.tsx` vẽ — `DashboardLayout` (thanh bên + thanh đầu có chuông và ô lịch hẹn + thanh dưới di động + bong
 * bóng trợ lý) cùng `SocketHandler` — rồi ĐẾM request tới máy chủ giả theo ba người dùng. Bắt được cái mà ca từng-thành-phần không
 * bắt: một nơi gọi MỚI thêm vào khung mà quên cổng, hoặc dây nối `SocketHandler` ⇄ cổng menu đứt.
 *
 *  - Cộng tác viên (menu `/ctv`, `/admin/system-config`; không có `/notifications`, `/leads`): MỌI request `/api/notifications*`
 *    và `/api/leads/my/appointments` = 0; không chuông, không ô lịch hẹn, không bong bóng;
 *  - Kế toán (có `/notifications`, không `/leads`): lịch hẹn = 0; thông báo > 0 ở cả bốn nơi, có chuông;
 *  - Cán bộ (đủ cả hai): mọi thứ có (đối chứng — chứng minh sửa không giấu nhầm tính năng của người được dùng, và chứng minh khung
 *    + `SocketHandler` nạp lười thật sự chạy nên các số 0 ở trên không xanh vì cây hỏng).
 *
 * `next/dynamic` được giả thành "nạp ngay khi mount" (không `Suspense`, không SSR) để các thành phần nạp lười của khung — bong bóng
 * trợ lý, `SocketHandler` — chạy THẬT. Hộp tìm nhanh (`CommandPalette`) giả rỗng: không thuộc phạm vi ca.
 */
import { createElement, useEffect, useState, type ComponentType } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"

import Layout from "@/app/(dashboard)/layout"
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

// `next/dynamic` ⇒ nạp ngay khi mount rồi vẽ thành phần thật (xem đầu tệp). `createElement` thay JSX: nhà máy vi.mock chạy trước các
// import của tệp, không dựa vào biến JSX của tệp.
vi.mock("next/dynamic", () => ({
  default: (loader: () => Promise<{ default: ComponentType<Record<string, unknown>> }>) =>
    function KhungNapNgay(props: Record<string, unknown>) {
      const [Thanh, datThanh] = useState<ComponentType<Record<string, unknown>> | null>(null)
      useEffect(() => {
        let conSong = true
        void loader().then((m) => {
          if (conSong) datThanh(() => m.default)
        })
        return () => {
          conSong = false
        }
      }, [])
      return Thanh ? createElement(Thanh, props) : null
    },
}))

vi.mock("@/components/common/CommandPalette", () => ({ CommandPalette: () => null }))

// Băng cảnh báo bảo mật không thuộc phạm vi (bản thật đọc kho phiên + localStorage); `bumpSuspiciousLoginBanner` do `SocketHandler` dùng.
vi.mock("@/components/layouts/SecurityBanner", () => ({
  SecurityBanner: () => null,
  useShouldShowSecurityBanner: () => false,
  SECURITY_BANNER_HEIGHT: 44,
  bumpSuspiciousLoginBanner: () => undefined,
}))

// Làm mới token chủ động không thuộc phạm vi (để chạy là phát `POST /api/auth/refresh` thật lúc mount).
vi.mock("@/hooks/useProactiveTokenRefresh", () => ({
  useProactiveTokenRefresh: () => undefined,
}))

// Ổ cắm socket giả, KHÔNG kết nối: `SocketHandler` chỉ cần đăng ký / gỡ nhận sự kiện.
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

interface DemKhung {
  /** `GET /api/notifications?page_size=10` — chuông. */
  chuong: number
  /** `GET /api/notifications?page_size=1` — huy hiệu thanh bên + thanh dưới. */
  huyHieu: number
  /** `GET /api/notifications` với cỡ trang khác — khung không dựng; phải luôn 0. */
  khac: number
  /** `GET /api/notifications/preferences` — `SocketHandler`. */
  tuyChon: number
  /** `GET /api/leads/my/appointments` — ô lịch hẹn + bong bóng. */
  lichHen: number
}

function mocMayChuKhung(): DemKhung {
  const dem: DemKhung = { chuong: 0, huyHieu: 0, khac: 0, tuyChon: 0, lichHen: 0 }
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
    http.get(`${API}/api/leads/my/appointments`, () => {
      dem.lichHen += 1
      return HttpResponse.json(LICH_HEN)
    }),
    http.get(`${API}/api/finance/dashboard`, () => HttpResponse.json(TAI_CHINH)),
  )
  return dem
}

const tongThongBao = (d: DemKhung) => d.chuong + d.huyHieu + d.khac + d.tuyChon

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

/** Vẽ ĐÚNG khung của `app/(dashboard)/layout.tsx` cho một người dùng, với API menu trả `menu`. */
function moKhung(vai: string, menu: PhanHoiMenu) {
  datNguoiTrongKho(nguoiThu(7, vai))
  mocMenuMayChu(menu)
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 5 } } })
  render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <Layout>
          <div data-testid="noi-dung-trang">nội dung trang</div>
        </Layout>
        <DoMenu />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return qc
}

/** Mốc dương: menu `ready`, khung đã vẽ, mọi truy vấn xử lý xong, rồi thêm một nhịp cho các phần nạp lười (bong bóng, `SocketHandler`). */
async function choKhungSan(qc: QueryClient) {
  await waitFor(() => expect(trangThaiMenu()).toBe("ready"))
  expect(screen.getByTestId("noi-dung-trang")).toBeInTheDocument()
  await choTruyVanXong(qc, waitFor)
  await choNhip(150)
}

const nutChuong = () => screen.queryByRole("button", { name: "Thông báo" })
const oLichHen = () => screen.queryByRole("button", { name: /^Lịch hẹn/ })
const bongBongTroLy = () => screen.queryByRole("button", { name: /Trợ lý nhắc hẹn/ })

beforeAll(async () => {
  // Nạp sẵn hai mô-đun lười để `next/dynamic` giả giải xong trong vài vi nhịp: không thì ca đầu tiên có thể kiểm "0 request" khi
  // `SocketHandler` / bong bóng còn đang được biên dịch — xanh vì CHƯA kịp gọi chứ không vì cổng.
  await import("@/components/layouts/SocketHandler")
  await import("@/components/leads/AppointmentAssistant")
})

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
// G9 — khung dashboard theo ba người dùng
// ---------------------------------------------------------------------------------------------------------------------------------

describe("G9 — khung dashboard thật (DashboardLayout + SocketHandler) theo từng người dùng", () => {
  it("G9 Cộng tác viên (menu /ctv, /admin/system-config) ⇒ 0 request thông báo, 0 request lịch hẹn, không chuông / ô lịch hẹn / bong bóng", async () => {
    const dem = mocMayChuKhung()
    const qc = moKhung("collaborator", { kieu: "ok", hrefs: ["/ctv", "/admin/system-config"] })
    await choKhungSan(qc)
    // Mốc dương: đúng là menu của CTV (không phải menu rỗng / chưa về).
    expect(hrefsMenu()).toContain("/ctv")
    expect(hrefsMenu()).not.toContain("/notifications")
    expect(hrefsMenu()).not.toContain("/leads")

    expect(tongThongBao(dem)).toBe(0)
    expect(dem.lichHen).toBe(0)
    expect(nutChuong()).toBeNull()
    expect(oLichHen()).toBeNull()
    expect(bongBongTroLy()).toBeNull()
  })

  it("G9 Kế toán (có /notifications, không /leads) ⇒ lịch hẹn 0 request và không vẽ; thông báo CÓ ở cả bốn nơi, có chuông", async () => {
    const dem = mocMayChuKhung()
    const qc = moKhung("accountant", { kieu: "ok", bo: ["/leads"] })
    await choKhungSan(qc)
    expect(hrefsMenu()).toContain("/notifications")
    expect(hrefsMenu()).not.toContain("/leads")

    expect(await screen.findByRole("button", { name: "Thông báo" })).toBeInTheDocument()
    await waitFor(() => {
      expect(dem.chuong).toBeGreaterThanOrEqual(1)
      expect(dem.huyHieu).toBeGreaterThanOrEqual(1)
      expect(dem.tuyChon).toBeGreaterThanOrEqual(1)
    })
    expect(dem.lichHen).toBe(0)
    expect(oLichHen()).toBeNull()
    expect(bongBongTroLy()).toBeNull()
  })

  it("G9 đối chứng Cán bộ (đủ /notifications và /leads) ⇒ chuông, ô lịch hẹn, bong bóng đều CÓ và mọi request đều chạy", async () => {
    const dem = mocMayChuKhung()
    const qc = moKhung("officer", { kieu: "ok" })
    await choKhungSan(qc)
    expect(hrefsMenu()).toContain("/notifications")
    expect(hrefsMenu()).toContain("/leads")

    expect(await screen.findByRole("button", { name: "Thông báo" })).toBeInTheDocument()
    expect(await screen.findByRole("button", { name: /^Lịch hẹn/ })).toBeInTheDocument()
    expect(await screen.findByRole("button", { name: /Trợ lý nhắc hẹn/ })).toBeInTheDocument()
    await waitFor(() => {
      expect(dem.chuong).toBeGreaterThanOrEqual(1)
      expect(dem.huyHieu).toBeGreaterThanOrEqual(1)
      expect(dem.tuyChon).toBeGreaterThanOrEqual(1)
      expect(dem.lichHen).toBeGreaterThanOrEqual(1)
    })
  })
})
