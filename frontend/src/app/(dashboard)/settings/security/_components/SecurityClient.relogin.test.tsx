/**
 * Gói socket việc 1 lượt 3 (owner 12-12-2026) — dựng `SecurityClient` THẬT (Codex Q-3 / Q-1 / Q-4).
 *
 * Giả: lớp mạng (`api`), router, hook phiên, banner, và bốn khối con của trang (danh sách đăng nhập đáng ngờ, phiên, lịch
 * sử, hộp thoại xác nhận) — thay bằng nút trần gọi ĐÚNG prop mà trang truyền xuống. THẬT: toàn bộ state / hẹn giờ của
 * trang, React Query, `sendSecureAccountRequest` + `startSecureAccountRelogin` + lối đăng xuất trễ dùng chung, cờ chặn
 * request, kỷ nguyên đăng nhập, khoá đăng nhập.
 *
 * Bất biến (mỗi ca một):
 *  D    hẹn giờ tự xoá của câu báo TRƯỚC không được xoá câu "đang chuyển đến trang đăng nhập": request bị chặn ngay, câu
 *       còn trên DOM ở 1.999 ms, đúng đích ở 2.000 ms;
 *  A    tab khác đăng nhập B TRONG LÚC trang chờ phản hồi ⇒ trang không xoá phiên của B (không dọn, không force_login);
 *  B    thứ tự ngược: tới hạn 2 s khi lần đăng nhập B còn giữ khoá (kỷ nguyên B chưa ghi) ⇒ không force_login; ghi xong ⇒ `/`;
 *  G    máy chủ GIỮ phiên (`relogin_required = false`) ⇒ trang tự tới form đổi mật khẩu sau 2 s (lối tới form khi socket
 *       báo `password_change_required` TRƯỚC phản hồi — socket hoãn, xem `lib/socket/client.secure-account-order.test.ts`).
 * Lượt 4 (owner 12-12-2026, Codex rà phần chênh lần 8):
 *  T4   socket báo thu hồi TRƯỚC phản hồi HTTP (máy chủ phát thu hồi trước khi trả): request bị chặn từ lúc socket báo; câu
 *       relogin còn trên DOM ở 1.999 ms tính từ lúc nó xuất hiện, rời trang đúng 2.000 ms, đúng một lần;
 *  G2   (T3) máy chủ GIỮ phiên, nhưng trong 2 s chờ tab mở phiên B ⇒ hẹn giờ của trang KHÔNG đưa B tới form.
 * Lượt 5 (owner chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): đích rời trang của hẹn giờ là route kiểm phiên
 * (`SESSION_CHECK_PATH`). Ca đổi lời khẳng định: D, T4 `[/login?force_login=true]` ⇒ `[SESSION_CHECK_PATH]`; A, B `["/"]` ⇒
 * `[SESSION_CHECK_PATH]` (A vẫn: không dọn). Ca mới (T4 — "Cho HTTP về sau hạn socket 1,5 giây. Khi A vẫn cần đăng xuất,
 * câu báo phải hiện đủ hai giây tính từ lúc xuất hiện, kể cả khi phản hồi của thao tác trước về muộn."):
 *  T4b         phản hồi HTTP về SAU hạn 1,5 s của socket ⇒ câu relogin còn ở 1.999 ms sau lúc xuất hiện, rời trang đúng
 *              2.000 ms, đúng một lần;
 *  T4-la-toi   phản hồi "Là tôi" (xác nhận đăng nhập) của thao tác TRƯỚC về muộn, sau câu relogin ⇒ không ghi đè câu relogin;
 *  T4-chua-ro  (SỬA a) phản hồi về trước hạn socket, rồi tab khác đăng nhập ⇒ lối "đã có lần đăng nhập khác" của hẹn giờ
 *              socket cũng chờ đủ 2 s từ lúc câu báo xuất hiện.
 * Biến thể phá dự kiến: tệp dự đoán lượt 5.
 */
import { act, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const apiGet = vi.hoisted(() => vi.fn())
const apiPost = vi.hoisted(() => vi.fn())
const routerPush = vi.hoisted(() => ({ urls: [] as string[] }))

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: (url: string) => {
      routerPush.urls.push(url)
    },
    replace: () => undefined,
    refresh: () => undefined,
  }),
}))

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerSuspiciousLoginBanner: () => undefined,
}))

vi.mock("@/lib/api/client", () => ({
  api: {
    get: (...args: unknown[]) => apiGet(...args),
    post: (...args: unknown[]) => apiPost(...args),
  },
}))

vi.mock("@/hooks/useSessions", () => ({
  useSessions: () => ({ data: { sessions: [] } }),
  useRevokeSession: () => ({ mutateAsync: async () => undefined, isPending: false }),
  useRevokeAllOtherSessions: () => ({ mutateAsync: async () => undefined, isPending: false }),
}))

vi.mock("./SuspiciousLoginsSection", () => ({
  SuspiciousLoginsSection: ({
    items,
    onConfirm,
    onSecure,
  }: {
    items: Array<{ id: number }>
    onConfirm: (id: number) => void
    onSecure: (id: number) => void
  }) => (
    <div>
      {items.map((item) => (
        <div key={item.id}>
          <button onClick={() => onConfirm(item.id)}>{`xac-nhan-${item.id}`}</button>
          <button onClick={() => onSecure(item.id)}>{`bao-mat-${item.id}`}</button>
        </div>
      ))}
    </div>
  ),
}))

vi.mock("./ActiveSessionsSection", () => ({ ActiveSessionsSection: () => null }))
vi.mock("./LoginHistorySection", () => ({ LoginHistorySection: () => null }))
vi.mock("./SecureAccountDialog", () => ({
  SecureAccountDialog: ({ open, onConfirm }: { open: boolean; onConfirm: () => void }) =>
    open ? <button onClick={onConfirm}>dong-y-bao-mat</button> : null,
}))

// Import SAU mocks.
import { SecurityClient } from "./SecurityClient"
import { API_ENDPOINTS } from "@/lib/api/endpoints"
import { isApiLoggedOut, readLoginEpoch, setApiLoggedOut, writeNewLoginEpoch } from "@/lib/api/session-flags"
import { acquireLoginHold } from "@/lib/api/refresh-coordination/login-hold"
import { resetJournalStorageForTest } from "@/lib/api/refresh-coordination/storage"
import { installWebLocks, removeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness"
import { clearAuthAndScheduleForceLogin, LOGIN_PENDING_RECHECK_MS } from "@/lib/auth/delayed-force-login"
import { SECURE_ACCOUNT_RELOGIN_DELAY_MS } from "@/lib/auth/secure-account-outcome"
import { SESSION_CHECK_PATH } from "@/lib/auth/session-check-path"
import { useAuthStore } from "@/lib/stores/auth.store"
import type { SecureAccountResponse } from "@/types/security"

const ID_NGUOI_A = 25
const ID_NGUOI_KHAC = 99
const ID_DANG_NHAP_DANG_NGO = 11
const CAU_XAC_NHAN = "Đã xác nhận đăng nhập."
const CAU_RELOGIN = /Mọi phiên \(3\) đã bị thu hồi/
const PHAN_HOI_RELOGIN: SecureAccountResponse = { message: "x", sessions_revoked: 3, relogin_required: true }
const CAU_GIU_PHIEN = /2 phiên đã bị thu hồi/
const PHAN_HOI_GIU_PHIEN: SecureAccountResponse = { message: "x", sessions_revoked: 2, relogin_required: false }
/**
 * Độ trễ của `SocketHandler` cho `force_logout_*` (`FORCE_LOGOUT_REDIRECT_DELAY_MS`) — viết số để không kéo component
 * (và cả lớp socket) vào ca trang. Lối socket gọi đúng `clearAuthAndScheduleForceLogin(1500)` (`logoutRevokedSession`).
 */
const TRE_SOCKET_MS = 1500

/** Mọi lần rời trang kiểu tải toàn trang (`href`, `assign`, `replace`). */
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

/** Phản hồi mạng mà ca tự quyết lúc nào trả về. */
function treo<T>() {
  let tra!: (value: T) => void
  const promise = new Promise<T>((r) => (tra = r))
  return { promise, tra }
}

type PhanHoiXacNhan = { data: { message: string; device_trusted: boolean } }

/** `post` giả: xác nhận đăng nhập trả theo `xacNhan` (mặc định trả ngay); "Bảo mật tài khoản" trả theo `baoMat`. */
function caiApi(
  baoMat: () => Promise<{ data: SecureAccountResponse }>,
  xacNhan: () => Promise<PhanHoiXacNhan> = () => Promise.resolve({ data: { message: "ok", device_trusted: false } }),
) {
  apiGet.mockImplementation(async () => ({
    data: { items: [{ id: ID_DANG_NHAP_DANG_NGO, is_suspicious: true, user_response: null }], total: 1 },
  }))
  apiPost.mockImplementation((url: string) => {
    if (url === API_ENDPOINTS.SECURITY.CONFIRM_LOGIN) return xacNhan()
    if (url === API_ENDPOINTS.SECURITY.SECURE_ACCOUNT) return baoMat()
    return Promise.reject(new Error(`request lạ: ${url}`))
  })
}

/** Cho đồng hồ giả chạy `ms` kèm mọi việc bất đồng bộ (React Query, bước hỏi khoá đăng nhập), trong `act`. */
async function cho(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

async function dungTrang() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <SecurityClient />
    </QueryClientProvider>,
  )
  await cho(0)
  await cho(0)
  expect(screen.getByText(`bao-mat-${ID_DANG_NHAP_DANG_NGO}`), "tiền đề: trang đã có lần đăng nhập đáng ngờ").toBeTruthy()
}

/** Bấm "Không phải tôi" rồi xác nhận trong hộp thoại. */
async function bamBaoMat() {
  fireEvent.click(screen.getByText(`bao-mat-${ID_DANG_NHAP_DANG_NGO}`))
  fireEvent.click(screen.getByText("dong-y-bao-mat"))
  await cho(0)
}

beforeEach(() => {
  dieuHuong.length = 0
  routerPush.urls.length = 0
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
  window.localStorage.clear()
})

describe("SecurityClient · nhánh relogin trên trang thật", () => {
  it("D: hẹn giờ của câu báo TRƯỚC còn chờ ⇒ chặn request ngay, câu relogin còn ở 1.999 ms, rời trang đúng 2.000 ms", async () => {
    caiApi(() => Promise.resolve({ data: PHAN_HOI_RELOGIN }))
    await dungTrang()

    // Thao tác trước: xác nhận một lần đăng nhập ⇒ câu báo kèm hẹn giờ tự xoá 5 s.
    fireEvent.click(screen.getByText(`xac-nhan-${ID_DANG_NHAP_DANG_NGO}`))
    await cho(0)
    expect(screen.queryByText(CAU_XAC_NHAN), "tiền đề: câu báo trước đang hiện").toBeTruthy()
    // 4 s sau (hẹn giờ 5 s của câu trước còn 1 s): bảo mật tài khoản, máy chủ trả `relogin_required`.
    await cho(4000)
    await bamBaoMat()

    expect(isApiLoggedOut(), "request bị chặn NGAY khi nhận kết quả").toBe(true)
    expect(screen.queryByText(CAU_RELOGIN), "tiền đề: câu relogin đã hiện").toBeTruthy()

    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)
    expect(screen.queryByText(CAU_RELOGIN), "1.999 ms: câu relogin vẫn trên DOM").toBeTruthy()
    expect(dieuHuong, "1.999 ms: chưa rời trang").toHaveLength(0)

    await cho(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("A: tab khác đăng nhập B trong lúc trang chờ phản hồi ⇒ không dọn, tới route kiểm phiên (máy chủ thấy cookie B)", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    const phanHoi = treo<{ data: SecureAccountResponse }>()
    caiApi(() => phanHoi.promise)
    await dungTrang()

    await bamBaoMat()
    // Yêu cầu đã gửi (dấu phiên lúc gửi mang kỷ nguyên A), chưa có phản hồi; B đăng nhập xong ở tab khác.
    writeNewLoginEpoch(ID_NGUOI_KHAC)
    await act(async () => {
      phanHoi.tra({ data: PHAN_HOI_RELOGIN })
      await Promise.resolve()
    })
    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS * 2)

    expect(isApiLoggedOut(), "trang của A không được dọn tab đang mang cookie của B").toBe(false)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("G: máy chủ GIỮ phiên (relogin_required = false) ⇒ 2 s sau tới form đổi mật khẩu, không dọn phiên", async () => {
    caiApi(() => Promise.resolve({ data: PHAN_HOI_GIU_PHIEN }))
    await dungTrang()

    await bamBaoMat()
    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(isApiLoggedOut(), "phiên được giữ: không dọn").toBe(false)
    expect(routerPush.urls).toEqual(["/settings?forced=true"])
    expect(dieuHuong).toHaveLength(0)
  })

  it("G2 (T3): máy chủ GIỮ phiên, trong 2 s chờ tab khác đăng nhập B (cùng tài khoản) ⇒ hẹn giờ của trang KHÔNG đưa B tới form", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    caiApi(() => Promise.resolve({ data: PHAN_HOI_GIU_PHIEN }))
    await dungTrang()

    await bamBaoMat()
    expect(screen.queryByText(CAU_GIU_PHIEN), "tiền đề: câu báo giữ phiên đã hiện").toBeTruthy()
    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS / 2)
    // Tab khác đăng nhập B cùng tài khoản: kỷ nguyên mới (tab này chưa xử lý sự kiện `storage`).
    writeNewLoginEpoch(ID_NGUOI_A)
    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(routerPush.urls).toEqual([])
  })

  it("T4: socket báo thu hồi TRƯỚC phản hồi HTTP ⇒ chặn request từ lúc socket báo; câu relogin còn ở 1.999 ms sau lúc xuất hiện, rời trang đúng 2.000 ms, đúng một lần", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    const phanHoi = treo<{ data: SecureAccountResponse }>()
    caiApi(() => phanHoi.promise)
    await dungTrang()

    await bamBaoMat()
    expect(
      apiPost.mock.calls.some(([url]) => url === API_ENDPOINTS.SECURITY.SECURE_ACCOUNT),
      "tiền đề: yêu cầu đã gửi, chưa có phản hồi",
    ).toBe(true)

    // Máy chủ phát thu hồi (socket) TRƯỚC khi trả HTTP ⇒ `SocketHandler.logoutRevokedSession()`.
    act(() => {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    })
    expect(isApiLoggedOut(), "request bị chặn NGAY từ lúc socket báo thu hồi").toBe(true)

    // Phản hồi HTTP về 1 s sau sự kiện socket — trước hạn 1,5 s của socket.
    await cho(1000)
    expect(dieuHuong, "tiền đề: chưa rời trang trước khi phản hồi về").toHaveLength(0)
    await act(async () => {
      phanHoi.tra({ data: PHAN_HOI_RELOGIN })
      await Promise.resolve()
    })
    await cho(0)
    expect(screen.queryByText(CAU_RELOGIN), "tiền đề: câu relogin vừa xuất hiện").toBeTruthy()

    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)
    expect(screen.queryByText(CAU_RELOGIN), "1.999 ms sau lúc xuất hiện: câu relogin vẫn trên DOM").toBeTruthy()
    expect(dieuHuong, "1.999 ms sau lúc xuất hiện (hạn 1,5 s của socket đã qua): chưa rời trang").toHaveLength(0)

    await cho(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("T4b: phản hồi HTTP về SAU hạn 1,5 s của socket ⇒ câu relogin còn ở 1.999 ms sau lúc xuất hiện, rời trang đúng 2.000 ms, đúng một lần", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    const phanHoi = treo<{ data: SecureAccountResponse }>()
    caiApi(() => phanHoi.promise)
    await dungTrang()

    await bamBaoMat()
    act(() => {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    })

    // Hạn 1,5 s của socket qua mà phản hồi HTTP còn chờ: lượt 4 rời trang ở đây (chưa có câu báo nào).
    await cho(1800)
    expect(dieuHuong, "qua hạn 1,5 s của socket, phản hồi còn chờ: chưa rời trang").toHaveLength(0)

    await act(async () => {
      phanHoi.tra({ data: PHAN_HOI_RELOGIN })
      await Promise.resolve()
    })
    await cho(0)
    expect(screen.queryByText(CAU_RELOGIN), "tiền đề: câu relogin vừa xuất hiện").toBeTruthy()

    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)
    expect(screen.queryByText(CAU_RELOGIN), "1.999 ms sau lúc xuất hiện: câu relogin vẫn trên DOM").toBeTruthy()
    expect(dieuHuong, "1.999 ms sau lúc xuất hiện: chưa rời trang").toHaveLength(0)

    await cho(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("T4-la-toi: phản hồi \"Là tôi\" của thao tác TRƯỚC về muộn, sau câu relogin ⇒ không ghi đè câu relogin; câu còn ở 1.999 ms, rời trang đúng 2.000 ms", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    const xacNhan = treo<PhanHoiXacNhan>()
    caiApi(() => Promise.resolve({ data: PHAN_HOI_RELOGIN }), () => xacNhan.promise)
    await dungTrang()

    // Thao tác trước: "Là tôi" — yêu cầu đã gửi, phản hồi chưa về.
    fireEvent.click(screen.getByText(`xac-nhan-${ID_DANG_NHAP_DANG_NGO}`))
    await cho(0)
    await bamBaoMat()
    expect(screen.queryByText(CAU_RELOGIN), "tiền đề: câu relogin đã hiện").toBeTruthy()

    await cho(500)
    await act(async () => {
      xacNhan.tra({ data: { message: "ok", device_trusted: false } })
      await Promise.resolve()
    })
    await cho(0)
    expect(screen.queryByText(CAU_RELOGIN), "phản hồi muộn của \"Là tôi\" không ghi đè câu relogin").toBeTruthy()
    expect(screen.queryByText(CAU_XAC_NHAN)).toBeNull()

    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 500 - 1)
    expect(screen.queryByText(CAU_RELOGIN), "1.999 ms sau lúc xuất hiện: câu relogin vẫn trên DOM").toBeTruthy()
    expect(dieuHuong, "1.999 ms sau lúc xuất hiện: chưa rời trang").toHaveLength(0)

    await cho(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("T4-chua-ro (SỬA a): socket dọn, phản hồi về ở +1 s, tab khác đăng nhập ở +1,2 s ⇒ hẹn giờ socket vẫn chờ đủ 2 s từ lúc câu báo xuất hiện", async () => {
    writeNewLoginEpoch(ID_NGUOI_A)
    const phanHoi = treo<{ data: SecureAccountResponse }>()
    caiApi(() => phanHoi.promise)
    await dungTrang()

    await bamBaoMat()
    act(() => {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    })
    await cho(1000)
    await act(async () => {
      phanHoi.tra({ data: PHAN_HOI_RELOGIN })
      await Promise.resolve()
    })
    await cho(0)
    expect(screen.queryByText(CAU_RELOGIN), "tiền đề: câu relogin vừa xuất hiện").toBeTruthy()

    await cho(200)
    // Tab khác đăng nhập (kỷ nguyên mới) — tab này chưa xử lý sự kiện `storage`.
    writeNewLoginEpoch(ID_NGUOI_KHAC)

    await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 200 - 1)
    expect(screen.queryByText(CAU_RELOGIN), "1.999 ms sau lúc xuất hiện: câu relogin vẫn trên DOM").toBeTruthy()
    expect(dieuHuong, "1.999 ms sau lúc xuất hiện (hạn socket đã qua): chưa rời trang").toHaveLength(0)

    await cho(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  describe("B: lần đăng nhập ở tab khác đang giữ khoá, kỷ nguyên B chưa ghi", () => {
    beforeEach(() => {
      removeIdb()
      installWebLocks()
    })

    afterEach(async () => {
      removeWebLocks()
      await resetJournalStorageForTest()
    })

    it("B: tới hạn 2 s khi khoá còn giữ ⇒ chưa rời trang; ghi kỷ nguyên B xong ⇒ tới route kiểm phiên đúng một lần", async () => {
      const kyNguyenA = writeNewLoginEpoch(ID_NGUOI_A)
      caiApi(() => Promise.resolve({ data: PHAN_HOI_RELOGIN }))
      await dungTrang()
      await bamBaoMat()
      expect(isApiLoggedOut(), "tiền đề: trang đã dọn phiên A, hẹn giờ 2 s đang chờ").toBe(true)

      // Tab B: phản hồi đăng nhập đã về (cookie B), bước ghi kỷ nguyên B còn chờ — khoá đăng nhập đang giữ.
      const giu = await acquireLoginHold()
      expect(giu.status, "tiền đề: tab B giữ khoá đăng nhập").toBe("held")

      await cho(SECURE_ACCOUNT_RELOGIN_DELAY_MS)
      expect(readLoginEpoch(), "tiền đề: kỷ nguyên B CHƯA ghi").toBe(kyNguyenA)
      expect(dieuHuong, "qua hạn mà khoá còn giữ: chưa rời trang").toHaveLength(0)

      if (giu.status === "held") {
        await act(async () => {
          await giu.hold.commit(ID_NGUOI_KHAC)
        })
      }
      await cho(LOGIN_PENDING_RECHECK_MS)

      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    })
  })
})
