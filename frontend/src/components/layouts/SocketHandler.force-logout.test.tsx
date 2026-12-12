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
 *  1. đích KHÔNG phải `/login` trần — proxy thấy `access_token` còn hạn và đẩy
 *     ngược về dashboard (triệu chứng F127). Lượt 5 (gói socket việc 1, owner
 *     chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): đích là route kiểm
 *     phiên (`SESSION_CHECK_PATH`) — máy chủ gọi `/users/me` bằng cookie lúc ấy;
 *     cookie đã thu hồi ⇒ `/session-refresh` ⇒ lối xoá cookie hiện có (đo ở
 *     `lib/auth/session-check-path.wiring.test.ts`). Trước lượt 5:
 *     `/login?force_login=true` (và `/` khi có lần đăng nhập khác) — mọi ca đổi
 *     lời khẳng định sang `SESSION_CHECK_PATH`;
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
import {
  getAuthGeneration,
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  markAuthenticatedSession,
  readLoginEpoch,
  readLoginEpochState,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags"
import { handleLoginEpochStorageEvent } from "@/lib/auth/login-epoch-listener"
import { LOGIN_PENDING_RECHECK_MS } from "@/lib/auth/delayed-force-login"
import { SESSION_CHECK_PATH } from "@/lib/auth/session-check-path"
import { acquireLoginHold } from "@/lib/api/refresh-coordination/login-hold"
import { resetJournalStorageForTest } from "@/lib/api/refresh-coordination/storage"
import { installWebLocks, removeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness"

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

/**
 * Lượt 3 (B): bước rời trang của hẹn giờ nay hỏi khoá đăng nhập (bất đồng bộ) trước khi điều hướng ⇒ cho đồng hồ chạy
 * kèm mọi việc bất đồng bộ giữa các hẹn giờ (`advanceTimersByTimeAsync`), không chỉ một nhịp vi tác vụ như trước.
 */
async function choQua(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  socketStub.reset()
  goiToast.length = 0
  dieuHuong.length = 0
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  // Việc 1 (12-12-2026): kỷ nguyên đăng nhập nằm ở `localStorage`, setup chung KHÔNG dọn giữa các ca ⇒ mỗi ca bắt đầu
  // KHÔNG có kỷ nguyên (như các ca cũ vẫn giả định); ca nào cần kỷ nguyên A tự ghi.
  window.localStorage.removeItem(LOGIN_EPOCH_KEY)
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
  window.localStorage.removeItem(LOGIN_EPOCH_KEY)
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
    "%s: điều hướng ĐÚNG MỘT lần tới route kiểm phiên, lúc đó store trống + đã chặn request",
    async (_ten, event, payload) => {
      dangNhapVoi({ id: 25, username: "officer1", role: "officer" })
      await renderVaKetNoi()

      await phat(event, payload)
      await choQua(FORCE_LOGOUT_REDIRECT_DELAY_MS)

      expect(dieuHuong).toHaveLength(1)
      const [luot] = dieuHuong
      // So NGUYÊN chuỗi: `/login` trần là đúng triệu chứng F127; lượt 5 —
      // không còn `force_login`, máy chủ kiểm cookie ở route kiểm phiên.
      expect(luot.href).toBe(SESSION_CHECK_PATH)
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

  it("chính người bị khoá: dọn state ngay, rồi tới route kiểm phiên", async () => {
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
    expect(dieuHuong[0].href).toBe(SESSION_CHECK_PATH)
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
    expect(dieuHuong[0].href).toBe(SESSION_CHECK_PATH)
    // Đúng MỘT toast khoá — của tab đích.
    expect(goiToast.filter((t) => t.loai === "error")).toHaveLength(1)
  })
})

/**
 * Việc 1 của gói socket (Codex rà mở rộng, owner chốt 12-12-2026) — lệnh đăng xuất chạy TRỄ không được xoá phiên MỚI.
 *
 * `logoutRevokedSession` dọn phiên A ngay rồi hẹn giờ điều hướng `/login?force_login=true`; nhánh `force_login` của
 * proxy xoá cả access lẫn refresh token đang nằm trong cookie. Nếu trong quãng chờ đã có lần đăng nhập B (tab khác, hoặc
 * chính tab này) thì cookie là của B ⇒ KHÔNG được `force_login`. Bản vá: chụp dấu phiên NGAY SAU bước dọn; lúc hẹn giờ
 * chạy quyết theo bốn luật (lượt 2, owner 12-12-2026 — `decideDelayedForceLogin`, `lib/auth/delayed-force-login.ts`):
 *  1. cờ chặn request đã tắt (phiên sống lại trong CHÍNH tab) ⇒ không làm gì;
 *  2. kỷ nguyên đăng nhập chứng minh có lần đăng nhập KHÁC ⇒ tải lại toàn trang về `/` (owner chọn "tự tải lại về trang
 *     chủ": tab nhận phiên B, không xoá cookie của B);
 *  3. thế hệ đổi mà không có bằng chứng ấy (lần dọn mới hơn trong chính tab) ⇒ không làm gì;
 *  4. còn lại ⇒ `force_login`.
 * Lượt 5 (owner 12-12-2026): luật 2 và luật 4 cùng một đích — route kiểm phiên (`SESSION_CHECK_PATH`); hẹn giờ không còn
 * lối xoá cookie. Ca DX-B-* và DX-dang-dang-nhap: `["/"]` ⇒ `[SESSION_CHECK_PATH]`; DX-doi-chung, DX-hai-su-kien:
 * `/login?force_login=true` ⇒ `SESSION_CHECK_PATH`. Các ca "không điều hướng gì cả" (DX-cung-tab, DX-co-tat) giữ nguyên —
 * owner: "đã đăng nhập lại ngay trong tab và hẹn giờ phải tự bỏ, vẫn giữ nguyên trang họ đang dùng".
 *
 * Owner đòi chạy đủ HAI độ trễ: 1,5 s (`force_logout_*`, bảng `THU_HOI`) và 3 s (`user_deactivated` của CHÍNH người đang
 * đăng nhập). Mỗi ca canh MỘT bất biến; tiền đề trong ca ghim đúng biến số được đổi (thế hệ / kỷ nguyên / cờ chặn) để ca
 * không xanh vì lý do khác. Kịch bản của mọi ca diễn ra ở GIỮA quãng trễ — trước hạn chót của hẹn giờ.
 */
describe("SocketHandler · lệnh đăng xuất chạy trễ không xoá phiên mới (gói socket, việc 1)", () => {
  type LuotThuHoi = { ten: string; treMs: number; suKien: string; payload: unknown }
  /** `treDau` / `treSau`: độ trễ của lệnh CŨ (sự kiện đầu) / lệnh MỚI (sự kiện sau) — để kiểm tại hạn của TỪNG lệnh. */
  type HaiSuKien = { ten: string; dau: [string, unknown]; sau: [string, unknown]; treDau: number; treSau: number }

  const NGUOI_A = { id: 25, username: "officer1", role: "officer" }
  /** Tài khoản KHÁC đăng nhập ở tab khác (DX-B-khac). */
  const ID_NGUOI_KHAC = 99

  const khoaChinhNguoiA = {
    user_id: NGUOI_A.id,
    username: NGUOI_A.username,
    old_status: "active",
    reason: "Account deactivated by administrator",
    actor_id: 1,
  }

  const LUOT_THU_HOI: LuotThuHoi[] = [
    ...THU_HOI.map(
      ([ten, suKien, payload]): LuotThuHoi => ({
        ten: `${ten} · trễ 1,5 s`,
        treMs: FORCE_LOGOUT_REDIRECT_DELAY_MS,
        suKien,
        payload,
      }),
    ),
    {
      ten: "user_deactivated của chính người đang đăng nhập · trễ 3 s",
      treMs: USER_DEACTIVATED_REDIRECT_DELAY_MS,
      suKien: "user_deactivated",
      payload: khoaChinhNguoiA,
    },
  ]

  /**
   * Hai sự kiện thu hồi liên tiếp. Ở 3 s KHÔNG dùng hai `user_deactivated`: phép lọc theo tài khoản (giữ nguyên) đọc
   * store, mà store đã trống sau lần dọn thứ nhất ⇒ sự kiện thứ hai bị lọc, không có hẹn giờ thứ hai để canh. Cặp dưới
   * đây là đúng việc khoá tài khoản ở backend: báo `user_deactivated` và thu hồi MỌI phiên (`force_logout_batch` rỗng).
   */
  const HAI_SU_KIEN: HaiSuKien[] = [
    ...THU_HOI.map(
      ([ten, suKien, payload]): HaiSuKien => ({
        ten: `${ten} ×2 · trễ 1,5 s`,
        dau: [suKien, payload],
        sau: [suKien, payload],
        treDau: FORCE_LOGOUT_REDIRECT_DELAY_MS,
        treSau: FORCE_LOGOUT_REDIRECT_DELAY_MS,
      }),
    ),
    {
      ten: "user_deactivated (trễ 3 s) rồi force_logout_batch thu hồi tất cả (trễ 1,5 s)",
      dau: ["user_deactivated", khoaChinhNguoiA],
      sau: ["force_logout_batch", { revoked_jtis: [] }],
      treDau: USER_DEACTIVATED_REDIRECT_DELAY_MS,
      treSau: FORCE_LOGOUT_REDIRECT_DELAY_MS,
    },
  ]

  /**
   * Dựng tab của A như thật (CÓ kỷ nguyên đăng nhập A), nối socket, phát sự kiện thu hồi, kiểm tiền đề rồi chờ tới GIỮA
   * quãng trễ. Trả kỷ nguyên A.
   */
  async function thuHoiRoiChoGiuaHan(luot: LuotThuHoi): Promise<string | null> {
    const kyNguyenA = writeNewLoginEpoch(NGUOI_A.id)
    expect(kyNguyenA, "tiền đề: có kỷ nguyên đăng nhập A trong localStorage").not.toBeNull()
    dangNhapVoi(NGUOI_A)
    await renderVaKetNoi()

    await phat(luot.suKien, luot.payload)

    expect(isApiLoggedOut(), "tiền đề: cờ chặn request bật NGAY khi nhận sự kiện thu hồi").toBe(true)
    expect(dieuHuong, "tiền đề: chưa điều hướng ngay khi nhận sự kiện").toHaveLength(0)

    await choQua(Math.floor(luot.treMs / 2))
    expect(dieuHuong, "tiền đề: tới giữa quãng trễ vẫn chưa điều hướng (kịch bản diễn ra TRƯỚC hạn chót)").toHaveLength(0)
    return kyNguyenA
  }

  it.each(LUOT_THU_HOI)(
    "$ten · DX-B-cung: tab khác đăng nhập B CÙNG tài khoản, tab này CHƯA xử lý `storage` ⇒ tới route kiểm phiên đúng một lần",
    async (luot) => {
      const kyNguyenA = await thuHoiRoiChoGiuaHan(luot)
      const theHeTruoc = getAuthGeneration()

      const kyNguyenB = writeNewLoginEpoch(NGUOI_A.id)

      expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập B").toBe(kyNguyenB)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab CHƯA xử lý sự kiện storage — thế hệ chưa đổi").toBe(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request vẫn bật").toBe(true)

      await choQua(luot.treMs)

      // Đúng MỘT lần rời trang, tới route kiểm phiên (máy chủ thấy cookie của B, tab nhận phiên B).
      expect(dieuHuong.map((l) => l.href)).toEqual([SESSION_CHECK_PATH])
    },
  )

  it.each(LUOT_THU_HOI)(
    "$ten · DX-B-khac: tab khác đăng nhập B KHÁC tài khoản, tab này CHƯA xử lý `storage` ⇒ tới route kiểm phiên đúng một lần",
    async (luot) => {
      const kyNguyenA = await thuHoiRoiChoGiuaHan(luot)
      const theHeTruoc = getAuthGeneration()

      const kyNguyenB = writeNewLoginEpoch(ID_NGUOI_KHAC)

      const hienTai = readLoginEpochState()
      expect(hienTai.known && hienTai.epoch, "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập B").toBe(kyNguyenB)
      expect(hienTai.known && hienTai.userId, "tiền đề: lần đăng nhập B là của tài khoản KHÁC").toBe(ID_NGUOI_KHAC)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab CHƯA xử lý sự kiện storage — thế hệ chưa đổi").toBe(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request vẫn bật").toBe(true)

      await choQua(luot.treMs)

      // Đúng MỘT lần rời trang, tới route kiểm phiên (máy chủ thấy cookie của B, tab nhận phiên B).
      expect(dieuHuong.map((l) => l.href)).toEqual([SESSION_CHECK_PATH])
    },
  )

  it.each(LUOT_THU_HOI)(
    "$ten · DX-B-storage: tab khác đăng nhập B CÙNG tài khoản, tab này ĐÃ xử lý `storage` ⇒ tới route kiểm phiên đúng một lần",
    async (luot) => {
      const kyNguyenA = await thuHoiRoiChoGiuaHan(luot)

      const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY)
      const kyNguyenB = writeNewLoginEpoch(NGUOI_A.id)
      const sau = window.localStorage.getItem(LOGIN_EPOCH_KEY)
      const theHeTruoc = getAuthGeneration()
      // Khung này không cài listener `storage` (không dựng `providers.tsx`) ⇒ gọi thẳng đúng hàm listener sẽ gọi.
      await act(async () => {
        handleLoginEpochStorageEvent(
          new StorageEvent("storage", { key: LOGIN_EPOCH_KEY, oldValue: truoc, newValue: sau }),
        )
        await Promise.resolve()
      })

      expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập B").toBe(kyNguyenB)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab ĐÃ xử lý sự kiện storage — thế hệ đã đổi").toBeGreaterThan(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request vẫn bật").toBe(true)
      // Store đã trống sau bước dọn ⇒ listener không coi là "đổi người", không tự tải lại trang.
      expect(dieuHuong, "tiền đề: listener kỷ nguyên không tự điều hướng").toHaveLength(0)

      await choQua(luot.treMs)

      // Lần rời trang duy nhất là của hẹn giờ (listener đã được ghim 0 lần ở trên), tới route kiểm phiên.
      expect(dieuHuong.map((l) => l.href)).toEqual([SESSION_CHECK_PATH])
    },
  )

  it.each(LUOT_THU_HOI)(
    "$ten · DX-cung-tab: đăng nhập lại TRONG chính tab (kỷ nguyên mới + `markAuthenticatedSession`) ⇒ không điều hướng gì cả",
    async (luot) => {
      const kyNguyenA = await thuHoiRoiChoGiuaHan(luot)
      const theHeTruoc = getAuthGeneration()

      // Đúng đường đăng nhập thật trong tab (`lib/auth/login-exchange.ts`): bước `commit` ghi kỷ nguyên MỚI của lần đăng
      // nhập này, rồi `markAuthenticatedSession()` sang thế hệ mới VÀ tắt cờ chặn. Đồng hồ giả đứng yên giữa hai bước.
      const kyNguyenMoi = writeNewLoginEpoch(NGUOI_A.id)
      await act(async () => {
        markAuthenticatedSession()
        await Promise.resolve()
      })

      expect(kyNguyenMoi, "tiền đề: lần đăng nhập trong tab đã ghi kỷ nguyên mới").not.toBeNull()
      expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập trong tab").toBe(kyNguyenMoi)
      expect(kyNguyenMoi, "tiền đề: kỷ nguyên mới khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: thế hệ đã đổi").toBeGreaterThan(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request đã tắt").toBe(false)

      await choQua(luot.treMs)

      // Không rời trang (cắt ngang người vừa đăng nhập) — owner lượt 5: "vẫn giữ nguyên trang họ đang dùng".
      expect(dieuHuong).toHaveLength(0)
    },
  )

  it.each(LUOT_THU_HOI)(
    "$ten · DX-co-tat: chỉ tắt cờ chặn (thế hệ, kỷ nguyên giữ nguyên) ⇒ không điều hướng gì cả",
    async (luot) => {
      await thuHoiRoiChoGiuaHan(luot)
      const theHeTruoc = getAuthGeneration()
      const kyNguyenTruoc = readLoginEpoch()

      setApiLoggedOut(false)

      expect(getAuthGeneration(), "tiền đề: thế hệ KHÔNG đổi").toBe(theHeTruoc)
      expect(readLoginEpoch(), "tiền đề: kỷ nguyên KHÔNG đổi").toBe(kyNguyenTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request đã tắt").toBe(false)

      await choQua(luot.treMs)

      expect(dieuHuong).toHaveLength(0)
    },
  )

  it.each(LUOT_THU_HOI)(
    "$ten · DX-doi-chung: không có lần đăng nhập mới ⇒ qua hạn điều hướng ĐÚNG MỘT lần tới route kiểm phiên",
    async (luot) => {
      // Cùng khung với các ca trên (kỷ nguyên A, kiểm tại giữa quãng trễ) — chứng minh các ca "0 lần điều hướng" ở trên
      // xanh vì kịch bản đăng nhập mới, không vì khung tự làm dấu phiên thành cũ.
      await thuHoiRoiChoGiuaHan(luot)

      await choQua(luot.treMs)

      expect(dieuHuong).toHaveLength(1)
      expect(dieuHuong[0].href).toBe(SESSION_CHECK_PATH)
    },
  )

  it.each(HAI_SU_KIEN)(
    "$ten · DX-hai-su-kien: hai sự kiện thu hồi liên tiếp, không đăng nhập mới ⇒ rời trang ĐÚNG MỘT lần, ngay tại hạn của lệnh MỚI; hạn của lệnh CŨ không thêm gì",
    async ({ dau, sau, treDau, treSau }) => {
      // Lượt 3 (E — Codex Q-4): kiểm TẠI hạn của từng lệnh. Chỉ đếm tổng sau cả hai hạn thì bản lỗi "chỉ hẹn giờ CŨ điều
      // hướng" (rời trang ở 3 s thay vì 1,5 s) vẫn ra tổng bằng một. Hai lệnh cùng độ trễ thì hai hạn trùng nhau — ở đó chỉ
      // kiểm được "đúng một lần tại hạn chung".
      expect(treDau, "tiền đề: lệnh MỚI không hết hạn sau lệnh CŨ").toBeGreaterThanOrEqual(treSau)
      expect(writeNewLoginEpoch(NGUOI_A.id), "tiền đề: có kỷ nguyên đăng nhập A trong localStorage").not.toBeNull()
      dangNhapVoi(NGUOI_A)
      await renderVaKetNoi()

      // Hai sự kiện tới trong CÙNG một nhịp, trước khi React vẽ lại: sau lần dọn thứ nhất `isAuthenticated` tắt và effect
      // gỡ mọi listener nghiệp vụ, nên phát lần lượt qua `phat` thì sự kiện thứ hai không tới handler nào.
      await act(async () => {
        socketStub.fire(dau[0], dau[1])
        socketStub.fire(sau[0], sau[1])
        await Promise.resolve()
      })

      expect(
        goiToast.filter((t) => t.loai === "error"),
        "tiền đề: CẢ HAI handler đã chạy (mỗi handler một toast lỗi)",
      ).toHaveLength(2)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request bật NGAY").toBe(true)
      expect(dieuHuong, "tiền đề: chưa điều hướng ngay khi nhận sự kiện").toHaveLength(0)

      await choQua(treSau - 1)
      expect(dieuHuong, "trước hạn của lệnh MỚI: chưa rời trang").toHaveLength(0)

      await choQua(1)
      expect(
        dieuHuong.map((l) => l.href),
        "tại hạn của lệnh MỚI: đúng một lần rời trang (hẹn giờ của lệnh mới điều hướng)",
      ).toEqual([SESSION_CHECK_PATH])

      await choQua(treDau - treSau + 1)
      // Hẹn giờ của lần dọn thứ nhất rơi vào luật 3 (lần dọn mới hơn đã tiếp quản) ⇒ không làm gì — không rời trang lần hai.
      expect(dieuHuong.map((l) => l.href), "qua hạn của lệnh CŨ: không thêm lần rời trang nào").toEqual([
        SESSION_CHECK_PATH,
      ])
    },
  )

  /**
   * Lượt 3 (B — Codex Q-1 PHẢI-ĐO): thứ tự ngược ở lối socket. Tab B đã nhận cookie B (phản hồi đăng nhập về) nhưng CHƯA
   * ghi kỷ nguyên B — bước ghi nằm trong `commit()` của khoá đăng nhập, còn chờ mutex. Hẹn giờ A chạy đúng lúc này: kỷ
   * nguyên chưa đổi nên bốn luật không thấy B ⇒ thiếu bước hỏi khoá là `force_login` xoá cookie của B. Khoá đăng nhập
   * THẬT (`acquireLoginHold`) trên kho nhật ký `localStorage` + Web Locks giả (chạy được dưới đồng hồ giả).
   */
  describe("DX-dang-dang-nhap: khoá đăng nhập đang giữ, kỷ nguyên B chưa ghi (B)", () => {
    beforeEach(() => {
      removeIdb()
      installWebLocks()
    })

    afterEach(async () => {
      removeWebLocks()
      await resetJournalStorageForTest()
    })

    it.each(LUOT_THU_HOI)(
      "$ten · tới hạn khi khoá còn giữ ⇒ chưa rời trang; ghi kỷ nguyên B xong ⇒ tới route kiểm phiên đúng một lần",
      async (luot) => {
        const kyNguyenA = await thuHoiRoiChoGiuaHan(luot)

        const giu = await acquireLoginHold()
        expect(giu.status, "tiền đề: tab B đang đăng nhập — giữ khoá").toBe("held")

        await choQua(luot.treMs)
        expect(readLoginEpoch(), "tiền đề: kỷ nguyên B CHƯA ghi — vẫn là A").toBe(kyNguyenA)
        expect(dieuHuong, "qua hạn mà khoá còn giữ: chưa rời trang").toHaveLength(0)

        if (giu.status === "held") {
          await act(async () => {
            await giu.hold.commit(ID_NGUOI_KHAC)
          })
        }
        expect(readLoginEpoch(), "tiền đề: kỷ nguyên B đã ghi").not.toBe(kyNguyenA)

        await choQua(LOGIN_PENDING_RECHECK_MS)

        expect(dieuHuong.map((l) => l.href)).toEqual([SESSION_CHECK_PATH])
      },
    )
  })
})
