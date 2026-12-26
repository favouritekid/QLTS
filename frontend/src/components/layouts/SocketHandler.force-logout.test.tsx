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

import { chanRequestRo } from "@/test/review-sessions-msw"

// Chặn request rò (gói P6, nợ 14). Tệp này giả hook thông báo, refresh chủ động, banner, toast và socket; kho xác thực là kho THẬT
// nhưng `clearClientAuthState` chỉ dọn state + đặt cờ chặn request (không gọi mạng). Không mong request nào — request lạ là lỗi.
chanRequestRo()

// Nút trong thông báo chuyển trang bằng bộ chuyển trang của Next; tệp này không đo việc ấy nên giả rỗng.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }))

vi.mock("@/hooks/useNotifications", () => ({
  useAddNotification: () => () => undefined,
  useMarkAsRead: () => ({ mutate: () => undefined }),
}))

vi.mock("@/hooks/useNotificationPreferences", () => ({
  useNotificationPreferences: () => ({ data: undefined }),
}))

// Gói 403 chuông (owner 08-12): cổng menu "được vào Thông báo của tôi không" của `SocketHandler` — tệp này đo đăng xuất khi phiên bị
// thu hồi, không đo cổng ⇒ giả cổng MỞ (cổng có test riêng: `an-chuong-theo-quyen.test.tsx`).
vi.mock("@/components/notifications/NotificationDropdown", () => ({
  useNotificationsAccess: () => true,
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
  // Q-1 lần 4: `SocketHandler` đăng ký listener (và gửi `logout_confirmed`) qua façade `socket` của dịch vụ. Tệp này đo HANDLER,
  // không đo sổ listener (có tệp riêng) ⇒ façade chuyển thẳng tới socket giả.
  socket: {
    on: (event: string, handler: BoNhanSuKien) => socketStub.on(event, handler),
    off: (event: string, handler: BoNhanSuKien) => socketStub.off(event, handler),
    onAny: () => socketStub.onAny(),
    offAny: () => socketStub.offAny(),
    emit: (event: string, payload?: unknown) => socketStub.emit(event, payload),
  },
}))

// Import SAU mocks.
import {
  SocketHandler,
  FORCE_LOGOUT_REDIRECT_DELAY_MS,
  USER_DEACTIVATED_REDIRECT_DELAY_MS,
} from "./SocketHandler"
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

describe("SocketHandler · `user_deactivated` chỉ tác động lên ĐÚNG tài khoản bị khoá (Nợ 30)", () => {
  /**
   * Backend phát sự kiện này tới `role_admin` + `user_room_{target}`
   * (`notification_dispatcher.rooms_for_user`). Không lọc `user_id` thì MỌI
   * admin đang online bị đăng xuất mỗi khi một tài khoản bất kỳ bị khoá.
   */
  it("admin KHÔNG phải người bị khoá: giữ nguyên phiên, không toast khoá, không điều hướng", async () => {
    dangNhapVoi({ id: 1, username: "admin", role: "admin" })
    await renderVaKetNoi()

    await phat("user_deactivated", {
      user_id: 7,
      username: "officer7",
      old_status: "active",
      reason: "Account deactivated by administrator",
      actor_id: 2,
    })

    // Đo ngay — một bản vá đặt `clearClientAuthState()` TRƯỚC phép lọc sẽ lộ ở đây.
    expect(useAuthStore.getState().user).toMatchObject({ id: 1 })
    expect(isApiLoggedOut()).toBe(false)

    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + FORCE_LOGOUT_REDIRECT_DELAY_MS)

    expect(useAuthStore.getState().user).toMatchObject({ id: 1 })
    expect(useAuthStore.getState().isAuthenticated).toBe(true)
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toHaveLength(0)
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(0)
  })

  it("admin cũng là người THỰC HIỆN khoá: vẫn giữ phiên", async () => {
    dangNhapVoi({ id: 1, username: "admin", role: "admin" })
    await renderVaKetNoi()

    await phat("user_deactivated", {
      user_id: 7,
      username: "officer7",
      old_status: "active",
      reason: "Account deactivated by administrator",
      actor_id: 1,
    })
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + FORCE_LOGOUT_REDIRECT_DELAY_MS)

    expect(useAuthStore.getState().user).toMatchObject({ id: 1 })
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toHaveLength(0)
  })

  it("chính người bị khoá: dọn state ngay, rồi /login?force_login=true", async () => {
    dangNhapVoi({ id: 7, username: "officer7", role: "officer" })
    await renderVaKetNoi()

    await phat("user_deactivated", {
      user_id: 7,
      username: "officer7",
      old_status: "active",
      reason: "Account deactivated by administrator",
      actor_id: 1,
    })

    expect(useAuthStore.getState().user).toBeNull()
    expect(isApiLoggedOut()).toBe(true)
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(1)
    expect(dieuHuong).toHaveLength(0)

    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS)

    expect(dieuHuong).toHaveLength(1)
    expect(dieuHuong[0].href).toBe("/login?force_login=true")
    expect(dieuHuong[0].userLucDo).toBeNull()
    expect(dieuHuong[0].daChanRequestLucDo).toBe(true)
  })
})

/**
 * Gói C R17 (owner 27-11-2026, Codex C2) — ca BIÊN của phép lọc `user_id`.
 *
 * Giữ so sánh NGHIÊM NGẶT (`===`): hợp đồng backend phát `user_id` là số
 * nguyên (`routers/admin/users.py` gán `_updated_user_id`), nên chuỗi `"42"`
 * không phải payload hợp lệ — ép kiểu cho khớp là mở rộng hợp đồng một cách
 * lặng lẽ, và mở đường cho một payload lệch kiểu đăng xuất nhầm người.
 */
describe("SocketHandler · `user_deactivated` — ca biên của phép lọc (R17)", () => {
  const thongBaoKhoa = (userId: unknown) => ({
    user_id: userId,
    username: "officer42",
    old_status: "active",
    reason: "Account deactivated by administrator",
    actor_id: 1,
  })

  it("user_id là CHUỖI \"42\", store giữ số 42 ⇒ KHÔNG làm gì", async () => {
    dangNhapVoi({ id: 42, username: "officer42", role: "officer" })
    await renderVaKetNoi()

    await phat("user_deactivated", thongBaoKhoa("42"))
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + FORCE_LOGOUT_REDIRECT_DELAY_MS)

    expect(useAuthStore.getState().user).toMatchObject({ id: 42 })
    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toHaveLength(0)
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(0)
  })

  it.each<[string, unknown]>([
    ["user_id số", 7],
    ["user_id null", null],
    ["thiếu user_id", undefined],
  ])("store KHÔNG có user (null) ⇒ không làm gì với %s", async (_label, userId) => {
    // Đăng nhập để listener được gắn, rồi xoá user khỏi store nhưng giữ cờ
    // `isAuthenticated` — đúng trạng thái "đang chuyển tiếp" mà phép lọc phải
    // chịu được: `null == null` mà lọt thì ai cũng bị đăng xuất.
    dangNhapVoi({ id: 7, username: "officer7", role: "officer" })
    await renderVaKetNoi()
    act(() => {
      useAuthStore.setState({ user: null })
    })

    await phat("user_deactivated", thongBaoKhoa(userId))
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + FORCE_LOGOUT_REDIRECT_DELAY_MS)

    expect(isApiLoggedOut()).toBe(false)
    expect(dieuHuong).toHaveLength(0)
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(0)
  })

  /**
   * Hai tab = hai bản module ĐỘC LẬP (`vi.resetModules()`, cùng khuôn với
   * `refresh.cross-tab.test.ts`): mỗi tab một `auth.store` riêng, cùng nghe
   * một socket (sự kiện tới cả `role_admin` lẫn `user_room_{target}`).
   *
   * ⚠️ Cờ chặn request nằm trên `window` — chung cho mọi bản module trong một
   * jsdom — nên ca này chỉ đo được STORE và SỐ LẦN điều hướng của từng tab,
   * không đo được cờ của riêng tab admin.
   */
  it("hai tab độc lập (admin 1, người bị khoá 7) ⇒ CHỈ tab của người bị khoá hành động", async () => {
    vi.resetModules()
    const tabAdmin = await import("@/lib/stores/auth.store")
    const tabAdminHandler = await import("./SocketHandler")
    vi.resetModules()
    const tabDich = await import("@/lib/stores/auth.store")
    const tabDichHandler = await import("./SocketHandler")
    // Hai bản store phải là HAI đối tượng — nếu không, ca này xanh vì lý do sai.
    expect(tabAdmin.useAuthStore).not.toBe(tabDich.useAuthStore)
    expect(tabAdminHandler.SocketHandler).not.toBe(tabDichHandler.SocketHandler)

    tabAdmin.useAuthStore.setState({
      user: { id: 1, username: "admin", role: "admin" } as never,
      isAuthenticated: true,
    })
    tabDich.useAuthStore.setState({
      user: { id: 7, username: "officer7", role: "officer" } as never,
      isAuthenticated: true,
    })

    const moTab = (Comp: () => null) =>
      render(
        <QueryClientProvider client={new QueryClient()}>
          <Comp />
        </QueryClientProvider>,
      )
    moTab(tabAdminHandler.SocketHandler)
    moTab(tabDichHandler.SocketHandler)
    await act(async () => {
      socketStub.fire("connect")
      await Promise.resolve()
    })
    expect(socketStub.handlers.get("user_deactivated")?.length ?? 0).toBe(2)

    await phat("user_deactivated", thongBaoKhoa(7))

    // Ngay khi nhận: tab admin giữ nguyên, tab đích đã dọn.
    expect(tabAdmin.useAuthStore.getState().user).toMatchObject({ id: 1 })
    expect(tabDich.useAuthStore.getState().user).toBeNull()

    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + FORCE_LOGOUT_REDIRECT_DELAY_MS)

    expect(tabAdmin.useAuthStore.getState().user).toMatchObject({ id: 1 })
    expect(tabAdmin.useAuthStore.getState().isAuthenticated).toBe(true)
    // Đúng MỘT lần điều hướng — của tab đích.
    expect(dieuHuong).toHaveLength(1)
    expect(dieuHuong[0].href).toBe("/login?force_login=true")
    // Đúng MỘT toast khoá — của tab đích.
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(1)
  })
})
