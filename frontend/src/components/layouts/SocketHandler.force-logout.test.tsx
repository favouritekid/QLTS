// src/components/layouts/SocketHandler.force-logout.test.tsx
/**
 * F127 (gói C, hướng A) — thu hồi phiên qua socket phải đăng xuất THẬT.
 *
 * 🔴 VÌ SAO TỆP NÀY DÙNG STORE THẬT
 * `SocketHandler.test.tsx` và `SocketHandler.safe-link.test.tsx` mock
 * `auth.store` bằng một selector trả `logout: vi.fn()` — ở đó không thể quan
 * sát store có thực sự trống không, cũng không thấy cờ `apiLoggedOut`. Đo tại
 * 3ff8b7eb: hai tệp đó có 0 ca `force_logout`. Tệp này dùng `useAuthStore`
 * thật và `isApiLoggedOut()` thật.
 *
 * Bất biến nghiệm thu, đo ĐÚNG LÚC điều hướng (location giả ghi lại trạng thái
 * tại thời điểm `href` được gán), không phải sau:
 *  1. đích là `/login?force_login=true` — `/login` trần để proxy thấy
 *     `access_token` còn hạn và đẩy ngược về dashboard (triệu chứng F127);
 *  2. store đã trống VÀ cờ chặn request đã bật — ngay khi nhận sự kiện, không
 *     đợi hết thời gian hiện toast.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from "vitest"
import { render, act } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

vi.mock("@/hooks/useNotifications", () => ({
  useAddNotification: () => () => undefined,
  useMarkAsRead: () => ({ mutate: () => undefined }),
}))

vi.mock("@/hooks/useNotificationPreferences", () => ({
  useNotificationPreferences: () => ({ data: undefined }),
}))

// Refresh chủ động không thuộc phạm vi ở đây; để nó chạy là để timer giả của
// tệp này kích hoạt một luồng mạng không ai canh.
vi.mock("@/hooks/useProactiveTokenRefresh", () => ({
  useProactiveTokenRefresh: () => undefined,
}))

vi.mock("@/components/layouts/SecurityBanner", () => ({
  bumpSuspiciousLoginBanner: () => undefined,
}))

const goiToast: Array<{ loai: string; tieuDe: unknown }> = []

vi.mock("sonner", () => ({
  toast: {
    success: (tieuDe: unknown) => goiToast.push({ loai: "success", tieuDe }),
    error: (tieuDe: unknown) => goiToast.push({ loai: "error", tieuDe }),
    info: (tieuDe: unknown) => goiToast.push({ loai: "info", tieuDe }),
    warning: (tieuDe: unknown) => goiToast.push({ loai: "warning", tieuDe }),
  },
}))

type BoNhanSuKien = (...args: unknown[]) => void
const socketStub = {
  handlers: new Map<string, BoNhanSuKien[]>(),
  emitted: [] as Array<[string, unknown]>,
  on(event: string, handler: BoNhanSuKien) {
    const list = this.handlers.get(event) ?? []
    list.push(handler)
    this.handlers.set(event, list)
  },
  off(event: string, handler: BoNhanSuKien) {
    const list = this.handlers.get(event) ?? []
    this.handlers.set(
      event,
      list.filter((h) => h !== handler),
    )
  },
  onAny: () => undefined,
  offAny: () => undefined,
  emit(event: string, payload: unknown) {
    this.emitted.push([event, payload])
  },
  fire(event: string, ...args: unknown[]) {
    for (const handler of [...(this.handlers.get(event) ?? [])]) handler(...args)
  },
  reset() {
    this.handlers.clear()
    this.emitted = []
  },
  get connected() {
    return true
  },
}

vi.mock("@/lib/socket/client", () => ({
  socketService: {
    getSocket: () => socketStub,
    connect: () => undefined,
    disconnect: () => undefined,
    isConnected: () => true,
  },
}))

// Import SAU mocks.
import { SocketHandler, FORCE_LOGOUT_REDIRECT_DELAY_MS } from "./SocketHandler"
import { useAuthStore } from "@/lib/stores/auth.store"
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags"

/** Trạng thái chụp lại ĐÚNG LÚC trang gán `window.location.href`. */
type LuotDieuHuong = {
  href: string
  userLucDo: unknown
  daChanRequestLucDo: boolean
}

const dieuHuong: LuotDieuHuong[] = []
let originalLocation: Location

function caiLocationGia() {
  originalLocation = window.location
  const gia = {
    origin: "https://qlts.example",
    pathname: "/admissions/611",
    search: "",
    assign: () => undefined,
    replace: () => undefined,
    reload: () => undefined,
    get href() {
      return dieuHuong.at(-1)?.href ?? "https://qlts.example/admissions/611"
    },
    set href(value: string) {
      dieuHuong.push({
        href: value,
        userLucDo: useAuthStore.getState().user,
        daChanRequestLucDo: isApiLoggedOut(),
      })
    },
  }
  Object.defineProperty(window, "location", {
    value: gia,
    writable: true,
    configurable: true,
  })
}

function dangNhapVoi(user: { id: number; username: string; role: string }) {
  useAuthStore.setState({ user: user as never, isAuthenticated: true })
}

async function renderVaKetNoi() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <SocketHandler />
    </QueryClientProvider>,
  )
  await act(async () => {
    socketStub.fire("connect")
    await Promise.resolve()
  })
  // Listener chỉ được gắn khi socket đã "connected" — chắc chắn trước khi phát.
  expect(socketStub.handlers.get("force_logout_batch")?.length ?? 0).toBe(1)
}

async function phat(event: string, payload: unknown) {
  await act(async () => {
    socketStub.fire(event, payload)
    await Promise.resolve()
  })
}

async function choQua(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms)
    await Promise.resolve()
  })
}

beforeEach(() => {
  socketStub.reset()
  goiToast.length = 0
  dieuHuong.length = 0
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  caiLocationGia()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  Object.defineProperty(window, "location", {
    value: originalLocation,
    writable: true,
    configurable: true,
  })
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
})

const THU_HOI: Array<[string, string, unknown]> = [
  ["force_logout_batch có mục tiêu", "force_logout_batch", { revoked_jtis: ["jti-1"] }],
  ["force_logout_batch thu hồi tất cả (revoked_jtis rỗng)", "force_logout_batch", { revoked_jtis: [] }],
  ["force_logout_all (tương thích)", "force_logout_all", { reason: "password_changed" }],
]

describe("SocketHandler · thu hồi phiên ⇒ đăng xuất thật (F127 hướng A)", () => {
  it.each(THU_HOI)(
    "%s: dọn state + chặn request NGAY, chưa điều hướng trong lúc hiện toast",
    async (_ten, event, payload) => {
      dangNhapVoi({ id: 25, username: "officer1", role: "officer" })
      await renderVaKetNoi()

      await phat(event, payload)

      expect(useAuthStore.getState().user).toBeNull()
      expect(useAuthStore.getState().isAuthenticated).toBe(false)
      expect(isApiLoggedOut()).toBe(true)
      // Toast phải kịp hiện: chưa rời trang ngay.
      expect(dieuHuong).toHaveLength(0)
      expect(socketStub.emitted.map(([e]) => e)).toContain("logout_confirmed")
    },
  )

  it.each(THU_HOI)(
    "%s: điều hướng ĐÚNG MỘT lần tới /login?force_login=true, lúc đó store trống + đã chặn request",
    async (_ten, event, payload) => {
      dangNhapVoi({ id: 25, username: "officer1", role: "officer" })
      await renderVaKetNoi()

      await phat(event, payload)
      await choQua(FORCE_LOGOUT_REDIRECT_DELAY_MS)

      expect(dieuHuong).toHaveLength(1)
      const [luot] = dieuHuong
      // So NGUYÊN chuỗi: `/login` trần, hoặc thêm `reason` mà mất
      // `force_login`, đều là đúng triệu chứng F127.
      expect(luot.href).toBe("/login?force_login=true")
      expect(luot.userLucDo).toBeNull()
      expect(luot.daChanRequestLucDo).toBe(true)
    },
  )
})
