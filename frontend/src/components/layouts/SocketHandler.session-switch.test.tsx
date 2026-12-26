// src/components/layouts/SocketHandler.session-switch.test.tsx
/**
 * Q-4 (Codex rà phần chênh lần 3, 12-12-2026) — socket đi theo PHIÊN đăng
 * nhập, không chỉ theo `isAuthenticated`.
 *
 * Lỗi được khoá: tab khác đăng nhập CÙNG người dùng ⇒ listener `storage` sang
 * thế hệ phiên mới, `isAuthenticated` không đổi. Bản trước, effect kết nối chỉ
 * phụ thuộc `isAuthenticated` nên socket A (dấu phiên CŨ) ở lại; helper của
 * dịch vụ bỏ qua mọi sự kiện của nó ⇒ máy chủ cắt là realtime mất tới khi tải
 * lại trang. Ca X2 (`client.realtime-suspended.test.ts`) xanh vì chính bài test
 * tự gọi `disconnect(); connect()`.
 *
 * Ca QUYẾT ĐỊNH ở đây đi qua:
 *  - listener `storage` THẬT (`installLoginEpochListener`, đúng như
 *    `app/providers.tsx` cài);
 *  - `SocketHandler` THẬT (testing-library), `socketService` THẬT;
 *  - kho xác thực THẬT, `isAuthenticated` BẬT suốt ca.
 * Chỉ `io()` của socket.io-client là giả: mỗi lần gọi một đối tượng RIÊNG, sổ
 * handler riêng. Ca KHÔNG gọi tay `disconnect()` / `connect()` — ứng dụng tự
 * dựng B. Độ trễ ngẫu nhiên 0–5 s trước khi nối: đồng hồ giả, tua đủ 5 s.
 *
 * Mỗi ca canh MỘT bất biến.
 *
 * Lượt 4 (Codex rà phần chênh lần 4, 12-12-2026 — Q-1 dashboard, Q-2, Q-5): listener nghiệp vụ (`SocketHandler`, dashboard)
 * thuộc về SỔ của dịch vụ, không thuộc về một đối tượng socket. Thêm ca Q1-dash-* (dashboard THẬT — `useDashboardStats` — cùng
 * `SocketHandler` THẬT), Q2-som (sự kiện tới NGAY khi B nối, không chờ nhịp nào) và Q5-null (dịch vụ bỏ A mà chưa có B).
 * `SocketHandler` không còn nhịp theo dõi 500 ms; các tiền đề vẫn chờ `NHIP_CHO_MS` sau khi nối (xem hằng ấy).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest"
import type { Mock } from "vitest"
import { render, act, cleanup } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { chanRequestRo } from "@/test/review-sessions-msw"

// Chặn request rò (gói P6, nợ 14). Tệp này giả hook thông báo, refresh chủ động, banner, toast, `io()` và chuỗi kiểm phiên sau cắt
// tạm; không mong request nào — request lạ là lỗi.
chanRequestRo()

/** Socket giả: đủ phần `SocketService` + `SocketHandler` dùng, cộng `fire` để test phát sự kiện. */
interface SocketGia {
  connected: boolean
  active: boolean
  id: string
  io: { opts: Record<string, unknown> }
  on: Mock
  off: Mock
  emit: Mock
  onAny: Mock
  offAny: Mock
  connect: Mock
  disconnect: Mock
  fire: (event: string, ...args: unknown[]) => void
  /** Số handler đang gắn cho `event` trên CHÍNH đối tượng này. */
  soHandler: (event: string) => number
  /**
   * Q-5 lần 4: tổng listener NGHIỆP VỤ còn trên CHÍNH đối tượng này — mọi handler theo tên sự kiện TRỪ handler NỘI BỘ của
   * `SocketService` (`setupEventListeners`), cộng mọi listener `onAny`.
   */
  soHandlerNghiepVu: () => number
}

const kho = vi.hoisted(() => {
  type H = (...args: unknown[]) => void
  // Handler NỘI BỘ của `SocketService` (`setupEventListeners` trong `lib/socket/client.ts`) — không phải listener nghiệp vụ.
  const NOI_BO = new Set([
    "connect",
    "password_change_required",
    "realtime_suspended",
    "disconnect",
    "connect_error",
    "server_shutdown",
  ])
  const sockets: SocketGia[] = []
  function tao(): SocketGia {
    const own = new Map<string, H[]>()
    const anyOwn: H[] = []
    const s: SocketGia = {
      connected: false,
      // socket.io: `io()` tự mở ⇒ `active` true ngay (đang bắt tay).
      active: true,
      id: `socket-gia-${sockets.length + 1}`,
      io: { opts: {} as Record<string, unknown> },
      on: vi.fn((event: string, h: H) => {
        own.set(event, [...(own.get(event) ?? []), h])
      }),
      off: vi.fn((event: string, h?: H) => {
        if (!h) own.delete(event)
        else own.set(event, (own.get(event) ?? []).filter((x) => x !== h))
      }),
      emit: vi.fn(),
      onAny: vi.fn((h: H) => {
        anyOwn.push(h)
      }),
      offAny: vi.fn((h?: H) => {
        if (!h) anyOwn.length = 0
        else if (anyOwn.includes(h)) anyOwn.splice(anyOwn.indexOf(h), 1)
      }),
      connect: vi.fn(() => {
        s.active = true
      }),
      disconnect: vi.fn(() => {
        s.active = false
        s.connected = false
      }),
      fire(event: string, ...args: unknown[]) {
        for (const h of [...(own.get(event) ?? [])]) h(...args)
      },
      soHandler(event: string) {
        return own.get(event)?.length ?? 0
      },
      soHandlerNghiepVu() {
        let n = anyOwn.length
        for (const [event, list] of own) if (!NOI_BO.has(event)) n += list.length
        return n
      },
    }
    sockets.push(s)
    return s
  }
  return { sockets, tao }
})
vi.mock("socket.io-client", () => ({ io: vi.fn(() => kho.tao()) }))

// Hàm / đối tượng giả phải CỐ ĐỊNH giữa các lần vẽ (như hook thật trả callback ổn định). Trả đối tượng MỚI mỗi lần vẽ
// làm effect listener nghiệp vụ chạy lại ở MỌI lần vẽ ⇒ nó luôn bám socket hiện tại dù phụ thuộc sai, và che mất bản
// phá "listener theo boolean" (sk5-m2: CI run đầu xanh Q4-dt vì đúng lý do này).
const thongBaoGia = vi.hoisted(() => ({
  them: () => undefined,
  danhDauDoc: { mutate: () => undefined },
}))
// Nút trong thông báo chuyển trang bằng bộ chuyển trang của Next; tệp này không đo việc ấy nên giả rỗng.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }))

vi.mock("@/hooks/useNotifications", () => ({
  useAddNotification: () => thongBaoGia.them,
  useMarkAsRead: () => thongBaoGia.danhDauDoc,
}))

vi.mock("@/hooks/useNotificationPreferences", () => ({
  useNotificationPreferences: () => ({ data: undefined }),
}))

// Gói 403 chuông (owner 08-12): cổng menu "được vào Thông báo của tôi không" — tệp này đo vòng đời socket, không đo cổng ⇒ giả cổng MỞ.
vi.mock("@/components/notifications/NotificationDropdown", () => ({
  useNotificationsAccess: () => true,
}))

// Refresh chủ động không thuộc phạm vi (để chạy là phát `POST /api/auth/refresh` thật lúc mount).
vi.mock("@/hooks/useProactiveTokenRefresh", () => ({
  useProactiveTokenRefresh: () => undefined,
}))

// Sự kiện nghiệp vụ dùng để đo "listener gắn ở đâu, xử lý mấy lần": `suspicious_login` ⇒ `bumpSuspiciousLoginBanner()` đúng một
// lần mỗi sự kiện (cùng cách `SocketHandler.test.tsx` đo).
const banner = vi.hoisted(() => ({ bump: vi.fn() }))
vi.mock("@/components/layouts/SecurityBanner", () => ({
  bumpSuspiciousLoginBanner: () => banner.bump(),
}))

vi.mock("sonner", () => ({
  toast: {
    success: () => undefined,
    error: () => undefined,
    info: () => undefined,
    warning: () => undefined,
  },
}))

// R15: lần cắt tạm ĐÃ XÁC NHẬN khởi động chuỗi kiểm phiên — chuỗi ấy gọi `api` thật (ngoài phạm vi, có tệp riêng
// `client.realtime-verify.test.ts`). Thay riêng hàm khởi động bằng hàm rỗng; mọi thứ khác của module giữ nguyên.
vi.mock("@/lib/socket/session-verify-chain", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/socket/session-verify-chain")>()
  return { ...actual, startSessionVerifyChain: () => undefined }
})

// Q-1 lần 4: `useDashboardStats` THẬT đọc khoảng ngày từ context của trang dashboard — ngoài phạm vi tệp này; giả một khoảng cố
// định (cùng cách `hooks/useDashboardStats.test.tsx`). Hook được gọi với `enabled: false` ⇒ không truy vấn nào chạy, không request.
vi.mock("@/contexts/DashboardDateContext", () => ({
  useDashboardDate: () => ({ startDate: "2026-12-01", endDate: "2026-12-07" }),
}))

// Import SAU mocks.
import { SocketHandler } from "./SocketHandler"
import { useDashboardStats } from "@/hooks/useDashboardStats"
import { socketService } from "@/lib/socket/client"
import { installLoginEpochListener } from "@/lib/auth/login-epoch-listener"
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state"
import { SESSION_SWITCH_COVER_ATTR } from "@/lib/auth/session-switch-cover"
import { useAuthStore } from "@/lib/stores/auth.store"
import {
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  markAuthenticatedSession,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags"

/** Người dùng của tab đang mở (dữ liệu giả). */
const NGUOI_DUNG = 25
/** Một người KHÁC đăng nhập ở tab khác (dữ liệu giả). */
const NGUOI_KHAC = 99
/** `SocketHandler` hẹn `connect()` sau `Math.random() * 5000` ms. */
const TRE_KET_NOI_TOI_DA_MS = 5000
/**
 * Lượt 4: `SocketHandler` không còn nhịp theo dõi 500 ms (listener nghiệp vụ thuộc sổ của dịch vụ). Các TIỀN ĐỀ vẫn chờ chừng
 * ấy sau khi nối — đủ cho cả bản phá "quay về gắn vào đối tượng đã phát hiện theo nhịp" (`sk6-m7`) dựng được tiền đề, để nó
 * chỉ đỏ ở ca QUYẾT ĐỊNH (Q2-som — sự kiện tới ngay khi nối, KHÔNG chờ gì), không đỏ vì tiền đề.
 */
const NHIP_CHO_MS = 500
/** Khoá truy vấn mà listener thống kê của dashboard làm mới (`useDashboardStats`). */
const KHOA_THONG_KE = JSON.stringify(["officer"])

const viTriGoc = window.location
/** Mọi lần điều hướng: `assign(url)` ghi "assign:<url>", gán `href` ghi nguyên giá trị. */
const dieuHuong: string[] = []
const locationGia = {
  origin: "http://localhost:3000",
  pathname: "/leads",
  search: "",
  assign: (url: string) => {
    dieuHuong.push(`assign:${url}`)
  },
  replace: () => undefined,
  reload: () => undefined,
  get href() {
    return "http://localhost:3000/leads"
  },
  set href(value: string) {
    dieuHuong.push(value)
  },
}

let goListener: () => void = () => undefined

function goLopChe() {
  document.documentElement
    .querySelectorAll(`[${SESSION_SWITCH_COVER_ATTR}]`)
    .forEach((n) => n.remove())
  document.body.style.visibility = ""
  document.body.removeAttribute("aria-hidden")
  document.body.removeAttribute("inert")
}

function soLanIo(): number {
  return kho.sockets.length
}

function socketThu(i: number): SocketGia {
  const s = kho.sockets[i]
  expect(s, `chưa có socket thứ ${i + 1}`).toBeDefined()
  return s
}

async function tua(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms)
    await Promise.resolve()
  })
}

/** Bắt tay thành công, rồi chờ `NHIP_CHO_MS` (tiền đề — xem hằng ấy). */
async function noiDuoc(s: SocketGia) {
  await act(async () => {
    s.active = true
    s.connected = true
    s.fire("connect")
    await Promise.resolve()
  })
  await tua(NHIP_CHO_MS)
}

async function phat(s: SocketGia, event: string, ...args: unknown[]) {
  await act(async () => {
    s.fire(event, ...args)
    await Promise.resolve()
  })
}

/** Dashboard THẬT tối giản: chỉ gọi `useDashboardStats` (truy vấn tắt) — để listener thống kê của nó được đăng ký như trang thật. */
function BangThongKe() {
  useDashboardStats({ enabled: false })
  return null
}

/** QueryClient của tab đang vẽ — dựng mới mỗi ca (`beforeEach`), CHUNG cho `SocketHandler` và dashboard như layout thật. */
let queryClient: QueryClient

function cay(co: { socketHandler: boolean; dashboard: boolean }) {
  return (
    <QueryClientProvider client={queryClient}>
      {co.dashboard ? <BangThongKe /> : null}
      {co.socketHandler ? <SocketHandler /> : null}
    </QueryClientProvider>
  )
}

function moTab(co: { dashboard: boolean } = { dashboard: false }) {
  return render(cay({ socketHandler: true, dashboard: co.dashboard }))
}

/** Đếm lần làm mới nhóm truy vấn thống kê `["officer"]` (khoá ĐÚNG như vậy — `SocketHandler` không làm mới khoá này). */
function demLamMoiThongKe(spy: { mock: { calls: unknown[][] } }): number {
  return spy.mock.calls.filter(
    ([tuyChon]) => JSON.stringify((tuyChon as { queryKey?: unknown } | undefined)?.queryKey) === KHOA_THONG_KE,
  ).length
}

/** Tab mở, ứng dụng tự dựng A, A bắt tay thành công, listener nghiệp vụ đã gắn ở A. */
async function moTabDaNoiA(co: { dashboard: boolean } = { dashboard: false }): Promise<SocketGia> {
  moTab(co)
  await tua(TRE_KET_NOI_TOI_DA_MS)
  expect(soLanIo(), "tiền đề: tab dựng đúng MỘT socket A").toBe(1)
  const a = socketThu(0)
  await noiDuoc(a)
  expect(a.soHandler("suspicious_login"), "tiền đề: listener nghiệp vụ gắn ở A").toBe(1)
  return a
}

/** Tab KHÁC đăng nhập xong: kỷ nguyên mới trong `localStorage` ⇒ sự kiện `storage` THẬT tới listener đã cài. */
async function tabKhacDangNhap(userId: number) {
  const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY)
  writeNewLoginEpoch(userId)
  const sau = window.localStorage.getItem(LOGIN_EPOCH_KEY)
  await act(async () => {
    window.dispatchEvent(
      new StorageEvent("storage", { key: LOGIN_EPOCH_KEY, oldValue: truoc, newValue: sau }),
    )
    await Promise.resolve()
  })
}

/**
 * Dựng cảnh của ca quyết định: A đang nối ⇒ tab khác đăng nhập CÙNG người ⇒ ứng dụng TỰ dựng B (không gọi tay
 * `connect()` / `disconnect()`) ⇒ B bắt tay thành công.
 */
async function doiPhienCungNguoiRoiNoiB(
  co: { dashboard: boolean } = { dashboard: false },
): Promise<{ a: SocketGia; b: SocketGia }> {
  const a = await moTabDaNoiA(co)
  await tabKhacDangNhap(NGUOI_DUNG)
  await tua(TRE_KET_NOI_TOI_DA_MS)
  expect(soLanIo(), "tiền đề: ứng dụng phải TỰ dựng socket B cho phiên mới").toBe(2)
  const b = socketThu(1)
  await noiDuoc(b)
  expect(useAuthStore.getState().isAuthenticated, "tiền đề: isAuthenticated BẬT suốt ca").toBe(true)
  return { a, b }
}

beforeEach(() => {
  kho.sockets.length = 0
  dieuHuong.length = 0
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  goLopChe()
  window.localStorage.clear()
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  })
  setApiLoggedOut(false)
  // Lần đăng nhập của CHÍNH tab này: kỷ nguyên E1 của người 25, thế hệ mới, cờ chặn tắt.
  writeNewLoginEpoch(NGUOI_DUNG)
  markAuthenticatedSession()
  useAuthStore.setState({
    user: { id: NGUOI_DUNG, username: "officer25", role: "officer" } as never,
    isAuthenticated: true,
  })
  vi.useFakeTimers()
  goListener = installLoginEpochListener()
})

afterEach(() => {
  // Gỡ `SocketHandler` khi đồng hồ còn giả: cleanup của effect huỷ hẹn giờ giả và ngắt socket của dịch vụ.
  cleanup()
  goListener()
  socketService.disconnect()
  vi.useRealTimers()
  setApiLoggedOut(false)
  goLopChe()
  useAuthStore.setState({ user: null, isAuthenticated: false })
  window.localStorage.clear()
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: viTriGoc,
  })
})

describe("Q-4 — tab khác đăng nhập CÙNG người dùng: socket đi theo PHIÊN (ca quyết định)", () => {
  it("Q4-i: ứng dụng tự dựng ĐÚNG MỘT socket B cho phiên mới — không thêm socket nào sau đó", async () => {
    const { b } = await doiPhienCungNguoiRoiNoiB()

    await tua(60_000)

    expect(soLanIo()).toBe(2)
    expect(socketService.getSocket() as unknown).toBe(b)
  })

  it("Q4-i-b: socket A của phiên cũ bị ngắt và KHÔNG còn listener nghiệp vụ nào trên A", async () => {
    const { a } = await doiPhienCungNguoiRoiNoiB()

    expect(a.disconnect).toHaveBeenCalled()
    expect(a.soHandler("suspicious_login")).toBe(0)
  })

  it("Q4-ii: một sự kiện nghiệp vụ phát trên B được xử lý đúng MỘT lần", async () => {
    const { b } = await doiPhienCungNguoiRoiNoiB()

    await phat(b, "suspicious_login", { login_history_id: 1 })

    expect(banner.bump).toHaveBeenCalledTimes(1)
  })

  it("Q4-iii: B nhận realtime_suspended rồi bị máy chủ cắt ⇒ B TỰ phục hồi (R10 nối lại CHÍNH B), API mở, không điều hướng, sự kiện trên B lại được xử lý", async () => {
    const { b } = await doiPhienCungNguoiRoiNoiB()

    await act(async () => {
      b.fire("realtime_suspended", { reason: "redis_unavailable" })
      b.active = false
      b.connected = false
      b.fire("disconnect", "io server disconnect")
      await Promise.resolve()
    })
    expect(b.connect).not.toHaveBeenCalled()
    await tua(1000)
    expect(b.connect).toHaveBeenCalledTimes(1)
    await noiDuoc(b)
    await phat(b, "suspicious_login", { login_history_id: 2 })

    expect(soLanIo()).toBe(2)
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toEqual([])
    expect(banner.bump).toHaveBeenCalledTimes(1)
  })

  it("Q4-iv-a: lần cắt 'io server disconnect' MUỘN của A ⇒ B vẫn là socket của tab, không bị ngắt; API mở; không điều hướng", async () => {
    const { a, b } = await doiPhienCungNguoiRoiNoiB()

    await phat(a, "disconnect", "io server disconnect")
    await tua(60_000)

    expect(socketService.getSocket() as unknown).toBe(b)
    expect(b.disconnect).not.toHaveBeenCalled()
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toEqual([])
  })

  it("Q4-iv-b: server_shutdown MUỘN của A ⇒ không dựng socket nào thêm, B không bị ngắt; API mở; không điều hướng", async () => {
    const { a, b } = await doiPhienCungNguoiRoiNoiB()

    await phat(a, "server_shutdown", { message: "restart" })
    await tua(2 * 60_000)

    expect(soLanIo()).toBe(2)
    expect(socketService.getSocket() as unknown).toBe(b)
    expect(b.disconnect).not.toHaveBeenCalled()
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toEqual([])
  })
})

describe("Q-4 — listener nghiệp vụ nhận ra ĐỐI TƯỢNG socket đổi", () => {
  /**
   * Codex: "Nếu chỉ thay `this.socket`, tab có thể hiện đã kết nối trong khi listener vẫn gắn ở A." Ca này dựng đúng ca xấu
   * nhất: dịch vụ thay đối tượng NGOÀI React (như đường `server_shutdown` dựng socket mới, NỢ-SK-1) và B nối được ngay trong
   * cùng một nhịp ⇒ trạng thái "đã kết nối" trước và sau đều đúng, không qua lúc "chưa kết nối". Gọi tay dịch vụ là CỐ Ý:
   * đây không phải ca quyết định (ca ấy ở khối trên, ứng dụng tự dựng B). Lượt 4: không còn nhịp theo dõi — sổ listener của dịch
   * vụ gắn vào B ngay sau `io()`; ca giữ nguyên kỳ vọng, chỉ đổi hằng chờ (`NHIP_CHO_MS`).
   */
  it("Q4-dt: dịch vụ thay A bằng B trong CÙNG một nhịp, B nối được ⇒ sự kiện nghiệp vụ trên B được xử lý đúng MỘT lần", async () => {
    await moTabDaNoiA()
    await act(async () => {
      socketService.disconnect()
      socketService.connect()
      const moi = socketThu(1)
      moi.active = true
      moi.connected = true
      moi.fire("connect")
      await Promise.resolve()
    })
    const b = socketThu(1)
    await tua(NHIP_CHO_MS)

    await phat(b, "suspicious_login", { login_history_id: 3 })

    expect(banner.bump).toHaveBeenCalledTimes(1)
  })
})

describe("Q-4 — những lối KHÔNG được dựng socket", () => {
  it("Q4-kn: tab khác đăng nhập NGƯỜI KHÁC ⇒ KHÔNG dựng socket nào cho người mới trước khi trang tải lại", async () => {
    await moTabDaNoiA()

    await tabKhacDangNhap(NGUOI_KHAC)
    // Việc 1 lượt 2 (SW2): nhánh người khác nay tải lại tới trang kiểm phiên, không `/`.
    expect(dieuHuong, "tiền đề: nhánh người khác của listener đã chạy (tải lại tới trang kiểm phiên)").toEqual([
      "/login?force_login=true",
    ])
    await tua(10 * TRE_KET_NOI_TOI_DA_MS)

    expect(soLanIo()).toBe(1)
  })

  it("Q4-dx: đăng xuất trong tab (clearClientAuthState) ⇒ A bị ngắt, không dựng socket nào nữa", async () => {
    const a = await moTabDaNoiA()

    await act(async () => {
      clearClientAuthState()
      await Promise.resolve()
    })
    await tua(10 * TRE_KET_NOI_TOI_DA_MS)

    expect(a.disconnect).toHaveBeenCalled()
    expect(soLanIo()).toBe(1)
  })

  it("Q4-cdn: chưa đăng nhập ⇒ không dựng socket nào", async () => {
    useAuthStore.setState({ user: null, isAuthenticated: false })

    moTab()
    await tua(10 * TRE_KET_NOI_TOI_DA_MS)

    expect(soLanIo()).toBe(0)
  })
})

/** Payload `lead_assigned` giả (dữ liệu bịa) — đủ trường `SocketHandler` đọc. */
const LEAD_ASSIGNED = { lead_id: 1, lead_name: "Thí sinh giả", assignment_type: "manual", message: "giả" }

/**
 * Cảnh Q1-dash-a / Q1-dash-gate: dashboard đang mở, một socket A của phiên CŨ còn là socket của dịch vụ, `SocketHandler` CHƯA
 * mount. Từ lượt 4 ứng dụng không còn đường nào dựng A như thế (dashboard thôi gọi `connect()` — 1c, ca Q1-dash-a0), nên A được
 * dựng TAY bằng `socketService.connect()` — CỐ Ý, chỉ làm tiền đề (đúng trạng thái Codex mô tả: dashboard bản cũ đã mở A); thứ
 * được đo là việc ứng dụng làm SAU đó. Rồi tab khác đăng nhập CÙNG người (sự kiện `storage` THẬT) ⇒ dấu gốc của A thành cũ.
 */
async function dashboardGiuSocketPhienCu() {
  const ve = render(cay({ socketHandler: false, dashboard: true }))
  await act(async () => {
    socketService.connect()
    await Promise.resolve()
  })
  expect(soLanIo(), "tiền đề: A đã được dựng").toBe(1)
  const a = socketThu(0)
  await noiDuoc(a)
  await tabKhacDangNhap(NGUOI_DUNG)
  expect(socketService.getSocket() as unknown, "tiền đề: A (phiên cũ) vẫn là socket của dịch vụ").toBe(a)
  return { ve, a }
}

/** Layout dashboard vẽ xong ⇒ `SocketHandler` mount (dashboard giữ nguyên, không vẽ lại từ đầu). */
async function moSocketHandler(ve: ReturnType<typeof render>) {
  ve.rerender(cay({ socketHandler: true, dashboard: true }))
  await tua(TRE_KET_NOI_TOI_DA_MS)
}

describe("Q-1 lần 4 — dashboard: listener thống kê thuộc SỔ của dịch vụ; socket phiên cũ có sẵn bị THAY, không nối lại", () => {
  it("Q1-dash-a0: chỉ mở dashboard (chưa có SocketHandler) ⇒ KHÔNG dựng socket nào — dashboard không tự mở socket (1c)", async () => {
    render(cay({ socketHandler: false, dashboard: true }))
    await tua(10 * TRE_KET_NOI_TOI_DA_MS)

    expect(soLanIo()).toBe(0)
  })

  it("Q1-dash-a: phiên đổi rồi SocketHandler mount ⇒ ứng dụng dựng ĐÚNG MỘT socket B, và B là socket của dịch vụ", async () => {
    const { ve } = await dashboardGiuSocketPhienCu()

    await moSocketHandler(ve)
    expect(soLanIo()).toBe(2)
    const b = socketThu(1)
    await noiDuoc(b)
    await tua(60_000)

    expect(soLanIo()).toBe(2)
    expect(socketService.getSocket() as unknown).toBe(b)
  })

  it("Q1-dash-a2: socket A của phiên cũ bị ngắt", async () => {
    const { ve, a } = await dashboardGiuSocketPhienCu()

    await moSocketHandler(ve)

    expect(a.disconnect).toHaveBeenCalled()
  })

  it("Q1-dash-a2b: socket A của phiên cũ KHÔNG BAO GIỜ được nối lại", async () => {
    const { ve, a } = await dashboardGiuSocketPhienCu()

    await moSocketHandler(ve)
    await tua(2 * 60_000)

    expect(a.connect).not.toHaveBeenCalled()
  })

  it("Q1-dash-a3: B mang dấu phiên MỚI ⇒ lead_assigned trên B làm mới nhóm thống kê đúng MỘT lần", async () => {
    const { ve } = await dashboardGiuSocketPhienCu()
    await moSocketHandler(ve)
    expect(soLanIo(), "tiền đề: ứng dụng dựng B").toBe(2)
    const b = socketThu(1)
    await noiDuoc(b)
    const lamMoi = vi.spyOn(queryClient, "invalidateQueries")

    await phat(b, "lead_assigned", LEAD_ASSIGNED)

    expect(demLamMoiThongKe(lamMoi)).toBe(1)
  })

  it("Q1-dash-gate: A phiên cũ còn là socket của dịch vụ (SocketHandler chưa mount) ⇒ lead_assigned trên A KHÔNG làm mới thống kê", async () => {
    const { a } = await dashboardGiuSocketPhienCu()
    expect(a.soHandler("lead_assigned"), "tiền đề: listener thống kê của dashboard đang gắn ở A — chỉ cổng phiên chặn được").toBe(1)
    const lamMoi = vi.spyOn(queryClient, "invalidateQueries")

    await phat(a, "lead_assigned", LEAD_ASSIGNED)

    expect(demLamMoiThongKe(lamMoi)).toBe(0)
  })

  it("Q1-dash-b: dashboard mở, ứng dụng tự dựng B cho phiên mới ⇒ lead_assigned trên B làm mới nhóm thống kê đúng MỘT lần", async () => {
    const { b } = await doiPhienCungNguoiRoiNoiB({ dashboard: true })
    const lamMoi = vi.spyOn(queryClient, "invalidateQueries")

    await phat(b, "lead_assigned", LEAD_ASSIGNED)

    expect(demLamMoiThongKe(lamMoi)).toBe(1)
  })

  /**
   * Đường thật hay gặp nhất của Q-1: người dùng đang ở trang khác (A đã nối), rồi vào trang dashboard ⇒ dashboard mount khi
   * ĐÃ có socket. Bản cũ gắn listener thẳng vào đối tượng A lúc mount ⇒ phiên đổi, B thay A, dashboard điếc.
   */
  it("Q1-dash-d: dashboard mở SAU khi A đã nối, rồi phiên đổi ⇒ lead_assigned trên B làm mới nhóm thống kê đúng MỘT lần", async () => {
    const ve = moTab()
    await tua(TRE_KET_NOI_TOI_DA_MS)
    expect(soLanIo(), "tiền đề: tab dựng đúng MỘT socket A").toBe(1)
    const a = socketThu(0)
    await noiDuoc(a)
    ve.rerender(cay({ socketHandler: true, dashboard: true }))
    expect(a.soHandler("lead_assigned"), "tiền đề: listener thống kê gắn NGAY vào A đang nối (cùng listener của SocketHandler)").toBe(2)
    await tabKhacDangNhap(NGUOI_DUNG)
    await tua(TRE_KET_NOI_TOI_DA_MS)
    expect(soLanIo(), "tiền đề: ứng dụng tự dựng B").toBe(2)
    const b = socketThu(1)
    await noiDuoc(b)
    const lamMoi = vi.spyOn(queryClient, "invalidateQueries")

    await phat(b, "lead_assigned", LEAD_ASSIGNED)

    expect(demLamMoiThongKe(lamMoi)).toBe(1)
  })

  it("Q1-dash-c: lead_assigned MUỘN trên A (phiên cũ) sau khi B thay ⇒ KHÔNG làm mới nhóm thống kê", async () => {
    const { a } = await doiPhienCungNguoiRoiNoiB({ dashboard: true })
    const lamMoi = vi.spyOn(queryClient, "invalidateQueries")

    await phat(a, "lead_assigned", LEAD_ASSIGNED)

    expect(demLamMoiThongKe(lamMoi)).toBe(0)
  })
})

describe("Q-2 lần 4 — sự kiện tới NGAY khi B nối", () => {
  it("Q2-som: B bắt tay xong và phát sự kiện nghiệp vụ trong CÙNG nhịp (không chờ gì) ⇒ xử lý đúng MỘT lần", async () => {
    await moTabDaNoiA()
    await tabKhacDangNhap(NGUOI_DUNG)
    await tua(TRE_KET_NOI_TOI_DA_MS)
    expect(soLanIo(), "tiền đề: ứng dụng tự dựng B").toBe(2)
    const b = socketThu(1)

    await act(async () => {
      b.active = true
      b.connected = true
      b.fire("connect")
      b.fire("suspicious_login", { login_history_id: 4 })
      await Promise.resolve()
    })

    expect(banner.bump).toHaveBeenCalledTimes(1)
  })
})

describe("Q-5 lần 4 — dịch vụ bỏ A mà CHƯA có B", () => {
  it("Q5-null: server_shutdown trên A ⇒ sau một nhịp KHÔNG còn listener nghiệp vụ nào (SocketHandler lẫn dashboard) trên A", async () => {
    const a = await moTabDaNoiA({ dashboard: true })
    expect(a.soHandler("lead_assigned"), "tiền đề: listener của SocketHandler VÀ của dashboard cùng gắn ở A").toBe(2)

    await phat(a, "server_shutdown", { message: "restart" })
    await tua(NHIP_CHO_MS)
    expect(socketService.getSocket(), "tiền đề: dịch vụ đã bỏ A").toBeNull()
    expect(soLanIo(), "tiền đề: chưa dựng socket nào thay A").toBe(1)

    expect(a.soHandlerNghiepVu()).toBe(0)
  })
})
