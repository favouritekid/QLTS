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
}

const kho = vi.hoisted(() => {
  type H = (...args: unknown[]) => void
  const sockets: SocketGia[] = []
  function tao(): SocketGia {
    const own = new Map<string, H[]>()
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
      onAny: vi.fn(),
      offAny: vi.fn(),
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

// Import SAU mocks.
import { SocketHandler, SOCKET_TRACK_INTERVAL_MS } from "./SocketHandler"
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

/** Bắt tay thành công; `SocketHandler` nhận đối tượng ở nhịp theo dõi kế tiếp. */
async function noiDuoc(s: SocketGia) {
  await act(async () => {
    s.active = true
    s.connected = true
    s.fire("connect")
    await Promise.resolve()
  })
  await tua(SOCKET_TRACK_INTERVAL_MS)
}

async function phat(s: SocketGia, event: string, ...args: unknown[]) {
  await act(async () => {
    s.fire(event, ...args)
    await Promise.resolve()
  })
}

function moTab() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SocketHandler />
    </QueryClientProvider>,
  )
}

/** Tab mở, ứng dụng tự dựng A, A bắt tay thành công, listener nghiệp vụ đã gắn ở A. */
async function moTabDaNoiA(): Promise<SocketGia> {
  moTab()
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
async function doiPhienCungNguoiRoiNoiB(): Promise<{ a: SocketGia; b: SocketGia }> {
  const a = await moTabDaNoiA()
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
   * nhất: dịch vụ thay đối tượng NGOÀI React (như đường `server_shutdown` dựng socket mới, NỢ-SK-1) và B nối được TRƯỚC nhịp
   * theo dõi kế tiếp ⇒ trạng thái "đã kết nối" trước và sau đều đúng, không qua lúc "chưa kết nối". Gọi tay dịch vụ là CỐ Ý:
   * đây không phải ca quyết định (ca ấy ở khối trên, ứng dụng tự dựng B).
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
    await tua(SOCKET_TRACK_INTERVAL_MS)

    await phat(b, "suspicious_login", { login_history_id: 3 })

    expect(banner.bump).toHaveBeenCalledTimes(1)
  })
})

describe("Q-4 — những lối KHÔNG được dựng socket", () => {
  it("Q4-kn: tab khác đăng nhập NGƯỜI KHÁC ⇒ KHÔNG dựng socket nào cho người mới trước khi trang tải lại", async () => {
    await moTabDaNoiA()

    await tabKhacDangNhap(NGUOI_KHAC)
    expect(dieuHuong, "tiền đề: nhánh người khác của listener đã chạy (tải lại về /)").toEqual(["/"])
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
