// src/lib/auth/secure-account-outcome.relogin.test.ts
/**
 * Gói socket việc 1 lượt 2 + lượt 3 (owner 12-12-2026) — nhánh `relogin` của hai màn hình "Bảo mật tài khoản" (Cài đặt ›
 * Bảo mật, Lịch sử đăng nhập). Hai màn hình gọi CÙNG MỘT hàm `startSecureAccountRelogin(sentStamp)` — chỗ nối được khoá
 * tĩnh ở `secure-account-outcome.test.ts` ("call site ở hai màn hình"); trang thật được dựng ở
 * `app/(dashboard)/settings/security/_components/SecurityClient.relogin.test.tsx`. Ở đây đo HÀNH VI của hàm dùng chung.
 *
 * `sentStamp` là dấu phiên chụp NGAY TRƯỚC khi gửi yêu cầu (`sendSecureAccountRequest`) — mỗi ca chụp nó bằng
 * `captureSessionStamp()` ở đúng chỗ "gửi" của kịch bản.
 *
 * Bất biến (lượt 2):
 *  (c) request bị chặn NGAY sau khi nhận kết quả;
 *  (d) không rời trang trước hết 2 s;
 *  (a) không có lần đăng nhập mới ⇒ hết 2 s điều hướng `/login?force_login=true` ĐÚNG MỘT lần;
 *  (b) tab khác đăng nhập trong 2 s ⇒ tải lại `/` đúng một lần, KHÔNG `force_login` (sẽ xoá cookie của phiên mới);
 *  (e) socket đã dọn TRƯỚC khi phản hồi về (máy chủ phát thu hồi trước khi trả HTTP) ⇒ màn hình không dọn lần hai ⇒ đúng
 *      MỘT `force_login`, ngay tại hạn 1,5 s của socket.
 * Lượt 3:
 *  (A1) tab khác đăng nhập B TRONG LÚC chờ phản hồi (trước khi màn hình nhận kết quả) ⇒ không dọn, tải lại `/`, không
 *       bao giờ `force_login` (Codex Q-1 CHẶN);
 *  (A2) chính tab đã mở phiên mới sau lúc gửi ⇒ không làm gì;
 *  (B-nap) lần đăng nhập ở tab khác giữ khoá quá nắp hoãn ⇒ tải lại `/`, KHÔNG `force_login`;
 *  (B-bo) khoá bị bỏ rơi (không ai gỡ) ⇒ hết hạn khoá mới `force_login`, không sớm hơn.
 * Ca thứ tự ngược của B (cookie B có, khoá đang giữ, kỷ nguyên B chưa ghi) chạy qua trang thật (`SecurityClient`) và qua
 * socket (`SocketHandler.force-logout.test.tsx`).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  captureSessionStamp,
  getAuthGeneration,
  isApiLoggedOut,
  markAuthenticatedSession,
  readLoginEpoch,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags"
import { acquireLoginHold, LOGIN_HOLD_TTL_MS } from "@/lib/api/refresh-coordination/login-hold"
import { installWebLocks, removeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness"
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state"
import {
  clearAuthAndScheduleForceLogin,
  LOGIN_PENDING_DEFER_CAP_MS,
  LOGIN_PENDING_RECHECK_MS,
} from "@/lib/auth/delayed-force-login"
import { useAuthStore } from "@/lib/stores/auth.store"
import { SECURE_ACCOUNT_RELOGIN_DELAY_MS, startSecureAccountRelogin } from "./secure-account-outcome"

const NGUOI_A = { id: 25, username: "officer1", role: "officer" }
const ID_NGUOI_KHAC = 99
/** Độ trễ của `SocketHandler` cho `force_logout_*` (`FORCE_LOGOUT_REDIRECT_DELAY_MS`) — viết số để không kéo component vào đây. */
const TRE_SOCKET_MS = 1500
const FORCE_LOGIN = "/login?force_login=true"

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

/** Cho đồng hồ giả chạy `ms`, kèm mọi việc bất đồng bộ của hẹn giờ (bước hỏi khoá đăng nhập là `async`). */
async function troi(ms: number) {
  await vi.advanceTimersByTimeAsync(ms)
}

beforeEach(() => {
  dieuHuong.length = 0
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  window.localStorage.clear()
  caiLocationGia()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
  Object.defineProperty(window, "location", { value: originalLocation, writable: true, configurable: true })
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false })
  window.localStorage.clear()
  removeWebLocks()
})

describe("startSecureAccountRelogin — nhánh `relogin` của hai màn hình Bảo mật tài khoản", () => {
  it("độ trễ của nhánh relogin vẫn là 2 s như trước", () => {
    expect(SECURE_ACCOUNT_RELOGIN_DELAY_MS).toBe(2000)
  })

  it("(c) chặn request NGAY khi nhận kết quả, chưa rời trang", () => {
    moTabNguoiA()
    const dauLucGui = captureSessionStamp()
    expect(isApiLoggedOut(), "tiền đề: trước khi nhận kết quả, request còn được đi").toBe(false)

    startSecureAccountRelogin(dauLucGui)

    expect(isApiLoggedOut()).toBe(true)
    expect(dieuHuong, "tiền đề: chưa rời trang ngay").toHaveLength(0)
  })

  it("(d) không rời trang trước khi hết 2 s (câu báo còn đọc được)", async () => {
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)

    expect(dieuHuong).toHaveLength(0)
  })

  it("(a) không có lần đăng nhập mới ⇒ hết 2 s điều hướng ĐÚNG MỘT lần tới /login?force_login=true", async () => {
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual([FORCE_LOGIN])
  })

  it.each<[string, number]>([
    ["CÙNG tài khoản", NGUOI_A.id],
    ["tài khoản KHÁC", ID_NGUOI_KHAC],
  ])(
    "(b) tab khác đăng nhập %s trong 2 s ⇒ tải lại / đúng một lần, KHÔNG force_login",
    async (_ten, idNguoiDangNhap) => {
      const kyNguyenA = moTabNguoiA()
      startSecureAccountRelogin(captureSessionStamp())
      await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS / 2)
      const theHeTruoc = getAuthGeneration()

      const kyNguyenB = writeNewLoginEpoch(idNguoiDangNhap)

      expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của lần đăng nhập B").toBe(kyNguyenB)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab chưa xử lý sự kiện storage — thế hệ chưa đổi").toBe(theHeTruoc)
      expect(isApiLoggedOut(), "tiền đề: cờ chặn request vẫn bật").toBe(true)
      expect(dieuHuong, "tiền đề: chưa rời trang trước hạn").toHaveLength(0)

      await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

      expect(dieuHuong).toEqual(["/"])
    },
  )

  it("(e) socket đã dọn TRƯỚC khi phản hồi về ⇒ đúng MỘT force_login, ngay tại hạn 1,5 s của socket", async () => {
    moTabNguoiA()
    // Màn hình chụp dấu lúc GỬI; máy chủ phát thu hồi (socket) TRƯỚC khi trả kết quả HTTP ⇒
    // `SocketHandler.logoutRevokedSession()` gọi hàm dùng chung trước, rồi màn hình mới nhận kết quả.
    const dauLucGui = captureSessionStamp()
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    startSecureAccountRelogin(dauLucGui)

    expect(isApiLoggedOut(), "tiền đề: cờ chặn request bật").toBe(true)
    expect(dieuHuong, "tiền đề: chưa rời trang ngay").toHaveLength(0)

    await troi(TRE_SOCKET_MS - 1)
    expect(dieuHuong, "trước hạn của socket: chưa rời trang").toHaveLength(0)

    await troi(1)
    // Màn hình KHÔNG dọn lần hai (lần dọn thứ hai sẽ đẩy hẹn giờ của socket vào luật 3 và dời `force_login` sang 2 s).
    expect(dieuHuong, "tại hạn của socket: đúng một force_login").toEqual([FORCE_LOGIN])

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)
    expect(dieuHuong, "qua hạn 2 s của màn hình: không thêm lần rời trang nào").toEqual([FORCE_LOGIN])
  })

  it.each<[string, number]>([
    ["CÙNG tài khoản", NGUOI_A.id],
    ["tài khoản KHÁC", ID_NGUOI_KHAC],
  ])(
    "(A1) tab khác đăng nhập %s TRONG LÚC chờ phản hồi ⇒ không dọn, tải lại / ngay, không bao giờ force_login",
    async (_ten, idNguoiDangNhap) => {
      const kyNguyenA = moTabNguoiA()
      const dauLucGui = captureSessionStamp()
      const theHeLucGui = getAuthGeneration()

      // Thứ tự ngược mà Codex Q-1 chỉ ra: B đăng nhập xong (kỷ nguyên B đã ghi) TRƯỚC khi màn hình của A nhận kết quả.
      const kyNguyenB = writeNewLoginEpoch(idNguoiDangNhap)
      expect(kyNguyenB, "tiền đề: kỷ nguyên B khác kỷ nguyên A").not.toBe(kyNguyenA)
      expect(getAuthGeneration(), "tiền đề: tab chưa xử lý sự kiện storage — thế hệ như lúc gửi").toBe(theHeLucGui)

      startSecureAccountRelogin(dauLucGui)
      await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS * 2)

      // Không dọn (cookie và tab là của B) và chỉ tải lại `/` — không lần nào `force_login` (xoá cookie của B).
      expect(isApiLoggedOut(), "màn hình của A không được dọn tab đang mang cookie của B").toBe(false)
      expect(dieuHuong).toEqual(["/"])
    },
  )

  it("(A2) chính tab đã mở phiên mới sau lúc gửi (dọn rồi đăng nhập lại) ⇒ không dọn, không rời trang", async () => {
    moTabNguoiA()
    const dauLucGui = captureSessionStamp()

    // Socket dọn phiên A, rồi người dùng đăng nhập lại ngay trong tab (đúng thứ tự của `login-exchange.ts`: ghi kỷ nguyên
    // mới, rồi `markAuthenticatedSession()`), tất cả TRƯỚC khi phản hồi của A về.
    clearClientAuthState()
    writeNewLoginEpoch(NGUOI_A.id)
    markAuthenticatedSession()
    expect(isApiLoggedOut(), "tiền đề: phiên mới đã mở cờ").toBe(false)

    startSecureAccountRelogin(dauLucGui)
    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS * 2)

    expect(isApiLoggedOut(), "phiên mới của tab không bị dọn").toBe(false)
    expect(dieuHuong).toHaveLength(0)
  })
})

/**
 * B (Codex Q-1 PHẢI-ĐO): lúc hẹn giờ chạy, đang có lần đăng nhập giữ khoá đăng nhập dùng chung ⇒ hoãn, quyết lại mỗi
 * `LOGIN_PENDING_RECHECK_MS`, tối đa `LOGIN_PENDING_DEFER_CAP_MS` tính từ lần hoãn đầu. Kho nhật ký: `localStorage` + Web
 * Locks giả (ô "có Web Locks, không IndexedDB" của ma trận — chạy được dưới đồng hồ giả). Khoá là khoá THẬT
 * (`acquireLoginHold`).
 */
describe("startSecureAccountRelogin — đang có lần đăng nhập giữ khoá (B)", () => {
  beforeEach(() => {
    removeIdb()
    installWebLocks()
  })

  it("(B-nap) khoá còn giữ tới nắp hoãn (các lần đăng nhập nối nhau) ⇒ tải lại /, KHÔNG force_login", async () => {
    expect(LOGIN_PENDING_DEFER_CAP_MS, "tiền đề: nắp = hạn khoá đăng nhập").toBe(LOGIN_HOLD_TTL_MS)
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())

    const lan1 = await acquireLoginHold()
    expect(lan1.status, "tiền đề: tab khác giữ khoá đăng nhập").toBe("held")
    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)
    expect(dieuHuong, "tới hạn 2 s mà khoá còn: hoãn").toHaveLength(0)

    // Gần hết hạn khoá thứ nhất: lần đăng nhập ấy bỏ dở, một lần khác giành khoá ngay — khoá chưa lúc nào trống.
    await troi(LOGIN_HOLD_TTL_MS - SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1000)
    expect(dieuHuong, "tiền đề: suốt quãng khoá còn, chưa rời trang").toHaveLength(0)
    if (lan1.status === "held") await lan1.hold.release()
    const lan2 = await acquireLoginHold()
    expect(lan2.status, "tiền đề: lần đăng nhập kế tiếp giữ khoá").toBe("held")

    await troi(1000 + SECURE_ACCOUNT_RELOGIN_DELAY_MS + LOGIN_PENDING_RECHECK_MS)

    expect(dieuHuong).toEqual(["/"])
    if (lan2.status === "held") await lan2.hold.release()
  })

  it("(B-bo) khoá bị bỏ rơi ⇒ chỉ force_login khi khoá HẾT HẠN, không sớm hơn", async () => {
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())
    const boRoi = await acquireLoginHold()
    expect(boRoi.status, "tiền đề: một lần đăng nhập giữ khoá rồi bỏ rơi (không commit, không release)").toBe("held")

    await troi(LOGIN_HOLD_TTL_MS - LOGIN_PENDING_RECHECK_MS)
    expect(dieuHuong, "khoá còn hạn: chưa force_login").toHaveLength(0)

    await troi(LOGIN_PENDING_RECHECK_MS * 2)
    expect(dieuHuong).toEqual([FORCE_LOGIN])
  })
})
