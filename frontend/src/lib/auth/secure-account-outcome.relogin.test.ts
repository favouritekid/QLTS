// src/lib/auth/secure-account-outcome.relogin.test.ts
/**
 * Gói socket việc 1 lượt 2 (owner 12-12-2026) — nhánh `relogin` của hai màn hình "Bảo mật tài khoản" (Cài đặt › Bảo mật,
 * Lịch sử đăng nhập). Hai màn hình gọi CÙNG MỘT hàm `startSecureAccountRelogin()` — chỗ nối được khoá tĩnh ở
 * `secure-account-outcome.test.ts` ("call site ở hai màn hình"). Ở đây đo HÀNH VI của hàm ấy, không dựng component trang:
 * dựng `SecurityClient` / `LoginHistoryClient` thật kéo theo React Query, hộp thoại Radix, hook phiên, máy chủ giả — nặng
 * và giòn, trong khi mọi việc của nhánh `relogin` (dọn, hẹn giờ, quyết lại) nằm trong hàm này.
 *
 * Bất biến:
 *  (c) request bị chặn NGAY sau khi nhận kết quả;
 *  (d) không rời trang trước hết 2 s — câu báo (state cục bộ của trang, bước dọn không chạm tới) còn đọc được;
 *  (a) không có lần đăng nhập mới ⇒ hết 2 s điều hướng `/login?force_login=true` ĐÚNG MỘT lần;
 *  (b) tab khác đăng nhập trong 2 s ⇒ tải lại `/` đúng một lần, KHÔNG `force_login` (sẽ xoá cookie của phiên mới);
 *  (e) socket báo thu hồi đúng lúc màn hình nhận kết quả (backend thu hồi MỌI phiên ⇒ `SocketHandler` cũng gọi hàm dùng
 *      chung, trễ 1,5 s) ⇒ hai hẹn giờ, đúng MỘT lần `force_login`, không lần nào tải lại `/`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  getAuthGeneration,
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  readLoginEpoch,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags"
import { clearAuthAndScheduleForceLogin } from "@/lib/auth/delayed-force-login"
import { useAuthStore } from "@/lib/stores/auth.store"
import { SECURE_ACCOUNT_RELOGIN_DELAY_MS, startSecureAccountRelogin } from "./secure-account-outcome"

const NGUOI_A = { id: 25, username: "officer1", role: "officer" }
const ID_NGUOI_KHAC = 99
/** Độ trễ của `SocketHandler` cho `force_logout_*` (`FORCE_LOGOUT_REDIRECT_DELAY_MS`) — viết số để không kéo component vào đây. */
const TRE_SOCKET_MS = 1500

/** Mọi lần rời trang, theo mọi lối (`href`, `assign`, `replace`, `reload`). */
const dieuHuong: string[] = []
let originalLocation: Location

function caiLocationGia() {
  originalLocation = window.location
  const gia = {
    origin: "https://qlts.example",
    pathname: "/settings/security",
    search: "",
    assign: (url: string) => {
      dieuHuong.push(url)
    },
    replace: (url: string) => {
      dieuHuong.push(url)
    },
    reload: () => {
      dieuHuong.push("<reload>")
    },
    get href() {
      return dieuHuong.at(-1) ?? "https://qlts.example/settings/security"
    },
    set href(value: string) {
      dieuHuong.push(value)
    },
  }
  Object.defineProperty(window, "location", { value: gia, writable: true, configurable: true })
}

/** Tab của A như thật: có kỷ nguyên đăng nhập A, store có A, cờ chặn tắt. Trả kỷ nguyên A. */
function moTabNguoiA(): string | null {
  const kyNguyenA = writeNewLoginEpoch(NGUOI_A.id)
  expect(kyNguyenA, "tiền đề: có kỷ nguyên đăng nhập A trong localStorage").not.toBeNull()
  useAuthStore.setState({ user: NGUOI_A as never, isAuthenticated: true })
  return kyNguyenA
}

beforeEach(() => {
  dieuHuong.length = 0
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  window.localStorage.removeItem(LOGIN_EPOCH_KEY)
  caiLocationGia()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  Object.defineProperty(window, "location", { value: originalLocation, writable: true, configurable: true })
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  window.localStorage.removeItem(LOGIN_EPOCH_KEY)
})

describe("startSecureAccountRelogin — nhánh `relogin` của hai màn hình Bảo mật tài khoản", () => {
  it("độ trễ của nhánh relogin vẫn là 2 s như trước", () => {
    expect(SECURE_ACCOUNT_RELOGIN_DELAY_MS).toBe(2000)
  })

  it("(c) chặn request NGAY khi nhận kết quả, chưa rời trang", () => {
    moTabNguoiA()
    expect(isApiLoggedOut(), "tiền đề: trước khi nhận kết quả, request còn được đi").toBe(false)

    startSecureAccountRelogin()

    expect(isApiLoggedOut()).toBe(true)
    expect(dieuHuong, "tiền đề: chưa rời trang ngay").toHaveLength(0)
  })

  it("(d) không rời trang trước khi hết 2 s (câu báo còn đọc được)", () => {
    moTabNguoiA()
    startSecureAccountRelogin()

    vi.advanceTimersByTime(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)

    expect(dieuHuong).toHaveLength(0)
  })

  it("(a) không có lần đăng nhập mới ⇒ hết 2 s điều hướng ĐÚNG MỘT lần tới /login?force_login=true", () => {
    moTabNguoiA()
    startSecureAccountRelogin()

    vi.advanceTimersByTime(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual(["/login?force_login=true"])
  })

  it.each<[string, number]>([
    ["CÙNG tài khoản", NGUOI_A.id],
    ["tài khoản KHÁC", ID_NGUOI_KHAC],
  ])(
    "(b) tab khác đăng nhập %s trong 2 s ⇒ tải lại / đúng một lần, KHÔNG force_login",
    (_ten, idNguoiDangNhap) => {
      const kyNguyenA = moTabNguoiA()
      startSecureAccountRelogin()
      vi.advanceTimersByTime(SECURE_ACCOUNT_RELOGIN_DELAY_MS / 2)
      const theHeTruoc = getAuthGeneration()

      const kyNguyenB = writeNewLoginEpoch(idNguoiDangNhap)

      expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập B").toBe(kyNguyenB)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab chưa xử lý sự kiện storage — thế hệ chưa đổi").toBe(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request vẫn bật").toBe(true)
      expect(dieuHuong, "tiền đề: chưa rời trang trước hạn").toHaveLength(0)

      vi.advanceTimersByTime(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

      expect(dieuHuong).toEqual(["/"])
    },
  )

  it("(e) socket báo thu hồi đúng lúc màn hình nhận kết quả ⇒ đúng MỘT lần force_login, không lần nào tải lại /", () => {
    moTabNguoiA()

    // Backend phát lệnh thu hồi (socket) TRƯỚC khi trả kết quả HTTP ⇒ `SocketHandler.logoutRevokedSession()`
    // (`force_logout_batch` thu hồi tất cả) gọi hàm dùng chung trước, rồi màn hình mới nhận kết quả.
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    startSecureAccountRelogin()

    expect(isApiLoggedOut(), "tiền đề: cờ chặn request bật").toBe(true)
    expect(dieuHuong, "tiền đề: chưa rời trang ngay").toHaveLength(0)

    vi.advanceTimersByTime(SECURE_ACCOUNT_RELOGIN_DELAY_MS + TRE_SOCKET_MS)

    expect(dieuHuong).toEqual(["/login?force_login=true"])
  })
})
