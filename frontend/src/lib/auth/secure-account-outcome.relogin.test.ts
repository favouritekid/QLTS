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
 *      MỘT `force_login` — lượt 4 (T4): KHÔNG còn ở hạn 1,5 s của socket mà ở 2 s tính từ lúc màn hình nhận kết quả.
 * Lượt 3:
 *  (A1) tab khác đăng nhập B TRONG LÚC chờ phản hồi (trước khi màn hình nhận kết quả) ⇒ không dọn, tải lại `/`, không
 *       bao giờ `force_login` (Codex Q-1 CHẶN);
 *  (A2) chính tab đã mở phiên mới sau lúc gửi ⇒ không làm gì;
 *  (B-nap) lần đăng nhập ở tab khác giữ khoá quá nắp hoãn ⇒ tải lại `/`, KHÔNG `force_login`;
 *  (B-bo) khoá bị bỏ rơi (không ai gỡ) — lượt 4 (T1): hết hạn khoá ⇒ GIỮ cookie, tải lại `/` (lượt 3 đòi `force_login`).
 * Lượt 4 (owner 12-12-2026, Codex rà phần chênh lần 8):
 *  (T2-a-*) tab khác ghi kỷ nguyên B ĐÚNG LÚC tab đang dọn (giữa bước kiểm và lúc hẹn giờ chụp dấu) ⇒ tải lại `/`, không
 *           `force_login` — lối màn hình và lối socket;
 *  (T2-b-*) sự kiện `storage` của CHÍNH kỷ nguyên đã đọc tới muộn (thế hệ bị đẩy lên, không ai đăng nhập mới) ⇒ vẫn dọn
 *           và `force_login` đúng một lần — trước phản hồi (lối màn hình) và sau bước dọn (hẹn giờ);
 *  (B-dc-*) đối chứng của T1: không có lần đăng nhập mới, hoặc lần đăng nhập gỡ khoá đúng lối ⇒ vẫn `force_login`.
 * Lượt 4b (K1 — vẫn tiêu chí T1):
 *  (K1-ghi-de) hẹn giờ đã THẤY khoá giữ, sau đó bản ghi bị một attempt refresh ghi đè (mất dấu khoá, kỷ nguyên không đổi)
 *              ⇒ tải lại `/`, KHÔNG `force_login` — lối màn hình và lối socket. Đối chứng: `B-dc-*` (chưa lần đọc nào thấy
 *              khoá ⇒ `force_login` như cũ).
 * Ca thứ tự ngược của B (cookie B có, khoá đang giữ, kỷ nguyên B chưa ghi) chạy qua trang thật (`SecurityClient`) và qua
 * socket (`SocketHandler.force-logout.test.tsx`).
 *
 * Lượt 5 (owner chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): MỌI lần rời trang của hẹn giờ là tải toàn trang tới
 * route kiểm phiên (`SESSION_CHECK_PATH`); hẹn giờ không còn lối `/login?force_login=true` hay `/`. Ca đổi lời khẳng định
 * (cũ ⇒ mới, giữ tên ca):
 *  - (a), (e), T2-b-phan-hoi, T2-b-hen-gio, B-dc-khong-khoa, B-dc-go-khoa: `[/login?force_login=true]` ⇒ `[SESSION_CHECK_PATH]`;
 *  - (b) ×2, (A1) ×2, T2-a-man-hinh, T2-a-socket, B-nap: `["/"]` ⇒ `[SESSION_CHECK_PATH]` (A1 vẫn: KHÔNG dọn);
 *  - B-bo, K1-ghi-de ×2: `["/"]` ⇒ `[SESSION_CHECK_PATH]` — luật "chưa rõ kết cục ⇒ giữ cookie" (T1 lượt 4, K1 lượt 4b) không
 *    còn: đích nào cũng không xoá cookie, máy chủ quyết. Lịch rời trang (không sớm hơn, đúng lần đọc khoá kế) giữ nguyên.
 * Ca mới:
 *  (SUA-a) lối "đã có lần đăng nhập khác" (trước: tải `/` NGAY, bỏ mốc) cũng chờ mốc câu báo của màn hình (`leaveNotBefore`);
 *  (T4-cho-phan-hoi) phản hồi HTTP về SAU hạn 1,5 s của socket ⇒ hẹn giờ của socket chờ phản hồi, rồi chờ đủ 2 s từ lúc câu
 *                    báo xuất hiện; (T4-hong) phản hồi hỏng (không câu báo) ⇒ rời trang ngay lần hỏi kế;
 *                    (T4-tran) phản hồi treo mãi ⇒ rời trang ở trần `SECURE_ACCOUNT_PENDING_CAP_MS`.
 * Biến thể phá dự kiến: tệp dự đoán lượt 5.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  captureSessionStamp,
  getAuthGeneration,
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  markAuthenticatedSession,
  readLoginEpoch,
  setApiLoggedOut,
  subscribeAuthGeneration,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags"
import { acquireLoginHold, LOGIN_HOLD_TTL_MS, probeLoginHold } from "@/lib/api/refresh-coordination/login-hold"
import { acquireRefreshLock } from "@/lib/api/refresh-coordination/lock"
import { selectJournalStore } from "@/lib/api/refresh-coordination/storage"
import { installWebLocks, removeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness"
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state"
import {
  clearAuthAndScheduleForceLogin,
  LOGIN_PENDING_DEFER_CAP_MS,
  LOGIN_PENDING_RECHECK_MS,
  SECURE_ACCOUNT_PENDING_CAP_MS,
  SECURE_ACCOUNT_PENDING_RECHECK_MS,
} from "@/lib/auth/delayed-force-login"
import { handleLoginEpochStorageEvent } from "@/lib/auth/login-epoch-listener"
import { SESSION_CHECK_PATH } from "@/lib/auth/session-check-path"
import { useAuthStore } from "@/lib/stores/auth.store"
import type { SecureAccountResponse } from "@/types/security"
import {
  SECURE_ACCOUNT_RELOGIN_DELAY_MS,
  sendSecureAccountRequest,
  startSecureAccountRelogin,
} from "./secure-account-outcome"

const NGUOI_A = { id: 25, username: "officer1", role: "officer" }
const ID_NGUOI_KHAC = 99
/** Độ trễ của `SocketHandler` cho `force_logout_*` (`FORCE_LOGOUT_REDIRECT_DELAY_MS`) — viết số để không kéo component vào đây. */
const TRE_SOCKET_MS = 1500
const THU_HOI_CA_PHIEN_NAY: SecureAccountResponse = { message: "x", sessions_revoked: 3, relogin_required: true }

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

/** Phản hồi HTTP mà ca tự quyết lúc nào về / hỏng. Trả ĐỐI TƯỢNG (không phải promise trần). */
function treo() {
  let tra!: (value: SecureAccountResponse) => void
  let loi!: (error: Error) => void
  const promise = new Promise<SecureAccountResponse>((resolve, reject) => {
    tra = resolve
    loi = reject
  })
  return { promise, tra, loi }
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

  it("(a) không có lần đăng nhập mới ⇒ hết 2 s tải ĐÚNG MỘT lần tới route kiểm phiên (lượt 5: không còn force_login)", async () => {
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it.each<[string, number]>([
    ["CÙNG tài khoản", NGUOI_A.id],
    ["tài khoản KHÁC", ID_NGUOI_KHAC],
  ])(
    "(b) tab khác đăng nhập %s trong 2 s ⇒ tới route kiểm phiên đúng một lần (máy chủ thấy cookie của lần đăng nhập mới)",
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

      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    },
  )

  it("(e) socket đã dọn TRƯỚC khi phản hồi về ⇒ rời trang đúng MỘT lần, KHÔNG sớm hơn 2 s tính từ lúc màn hình nhận kết quả (T4)", async () => {
    moTabNguoiA()
    // Màn hình chụp dấu lúc GỬI; máy chủ phát thu hồi (socket) TRƯỚC khi trả kết quả HTTP ⇒
    // `SocketHandler.logoutRevokedSession()` gọi hàm dùng chung trước, rồi màn hình mới nhận kết quả.
    const dauLucGui = captureSessionStamp()
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    startSecureAccountRelogin(dauLucGui)

    expect(isApiLoggedOut(), "tiền đề: cờ chặn request bật").toBe(true)
    expect(dieuHuong, "tiền đề: chưa rời trang ngay").toHaveLength(0)

    // Lượt 4 (T4 — owner): lượt 3 rời trang ở hạn 1,5 s của socket ⇒ câu báo của màn hình hiện chưa đủ 2 s.
    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)
    expect(dieuHuong, "qua hạn 1,5 s của socket, trước 2 s của câu báo: chưa rời trang").toHaveLength(0)

    await troi(1)
    // Màn hình KHÔNG dọn lần hai và KHÔNG đặt hẹn giờ thứ hai: chỉ hẹn giờ của socket rời trang, đúng một lần.
    expect(dieuHuong, "tại 2 s của câu báo: đúng một lần rời trang").toEqual([SESSION_CHECK_PATH])

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)
    expect(dieuHuong, "qua thêm 2 s: không thêm lần rời trang nào").toEqual([SESSION_CHECK_PATH])
  })

  it.each<[string, number]>([
    ["CÙNG tài khoản", NGUOI_A.id],
    ["tài khoản KHÁC", ID_NGUOI_KHAC],
  ])(
    "(A1) tab khác đăng nhập %s TRONG LÚC chờ phản hồi ⇒ không dọn, tới route kiểm phiên ngay, đúng một lần",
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

      // Không dọn (cookie và tab là của B); tải route kiểm phiên — máy chủ thấy cookie B, tab nhận phiên B.
      expect(isApiLoggedOut(), "màn hình của A không được dọn tab đang mang cookie của B").toBe(false)
      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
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
 * Lượt 4 (T2 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-1): dấu phiên của hẹn giờ.
 *  - Ý 1: hẹn giờ giữ kỷ nguyên ĐÃ KIỂM (một lần đọc, trước bước dọn) + thế hệ SAU bước dọn. B ghi kỷ nguyên đúng lúc tab
 *    đang dọn được bơm qua người nghe thế hệ (`subscribeAuthGeneration` — bước dọn sang thế hệ mới và báo người nghe ĐỒNG
 *    BỘ, giữa lần đọc kỷ nguyên trước dọn và mọi lần đọc sau dọn).
 *  - Ý 2: "thế hệ đổi ⇒ thôi" chỉ áp khi một lần dọn MỚI HƠN đã đặt hẹn giờ. Sự kiện `storage` của CHÍNH kỷ nguyên tab đã
 *    đọc (tab khác ghi trước lúc gửi, sự kiện tới muộn) đẩy thế hệ lên mà không ai đăng nhập mới ⇒ vẫn dọn + `force_login`.
 * Không có kho nhật ký ở nhóm này (không Web Locks, không IndexedDB) ⇒ khoá đăng nhập đọc ra "không biết" ⇒ `free`.
 */
describe("dấu phiên của hẹn giờ (T2)", () => {
  /** Tab khác ghi kỷ nguyên B ĐÚNG LÚC tab đang dọn. Trả hàm đọc kỷ nguyên B đã ghi và hàm gỡ. */
  function bGhiKyNguyenKhiDangDon(idNguoiDangNhap: number) {
    let kyNguyenB: string | null = null
    const go = subscribeAuthGeneration(() => {
      if (kyNguyenB === null) kyNguyenB = writeNewLoginEpoch(idNguoiDangNhap)
    })
    return { kyNguyenB: () => kyNguyenB, go }
  }

  /** Sự kiện `storage` của CHÍNH lần ghi kỷ nguyên A (tab khác đăng nhập A trước lúc gửi), tới muộn. */
  function suKienStorageCuaKyNguyenA(truoc: string | null) {
    handleLoginEpochStorageEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: truoc,
        newValue: window.localStorage.getItem(LOGIN_EPOCH_KEY),
      }),
    )
  }

  it("(T2-a-man-hinh) B ghi kỷ nguyên đúng lúc màn hình đang dọn ⇒ hết 2 s tới route kiểm phiên đúng một lần", async () => {
    const kyNguyenA = moTabNguoiA()
    const dauLucGui = captureSessionStamp()
    const b = bGhiKyNguyenKhiDangDon(ID_NGUOI_KHAC)
    try {
      startSecureAccountRelogin(dauLucGui)
    } finally {
      b.go()
    }

    expect(isApiLoggedOut(), "tiền đề: bước kiểm trước dọn chưa thấy B ⇒ màn hình đã dọn").toBe(true)
    expect(b.kyNguyenB(), "tiền đề: B đã ghi kỷ nguyên trong lúc dọn").not.toBeNull()
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của B").not.toBe(kyNguyenA)

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(T2-a-socket) B ghi kỷ nguyên đúng lúc lối socket đang dọn ⇒ tới hạn 1,5 s tới route kiểm phiên đúng một lần", async () => {
    const kyNguyenA = moTabNguoiA()
    const b = bGhiKyNguyenKhiDangDon(ID_NGUOI_KHAC)
    try {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    } finally {
      b.go()
    }

    expect(isApiLoggedOut(), "tiền đề: lối socket đã dọn").toBe(true)
    expect(b.kyNguyenB(), "tiền đề: B đã ghi kỷ nguyên trong lúc dọn").not.toBeNull()
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của B").not.toBe(kyNguyenA)

    await troi(TRE_SOCKET_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(T2-b-phan-hoi) sự kiện storage của CHÍNH kỷ nguyên lúc gửi tới muộn, TRƯỚC phản hồi ⇒ màn hình vẫn dọn, rời trang đúng một lần", async () => {
    const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY)
    const kyNguyenA = moTabNguoiA()
    const dauLucGui = captureSessionStamp()

    suKienStorageCuaKyNguyenA(truoc)

    expect(getAuthGeneration(), "tiền đề: thế hệ bị đẩy lên sau lúc gửi").toBeGreaterThan(dauLucGui.generation)
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên KHÔNG đổi — không ai đăng nhập mới").toBe(kyNguyenA)
    expect(isApiLoggedOut(), "tiền đề: cờ chặn chưa bật").toBe(false)

    startSecureAccountRelogin(dauLucGui)
    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(isApiLoggedOut(), "màn hình vẫn dọn").toBe(true)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(T2-b-hen-gio) sự kiện storage cùng kỷ nguyên tới muộn SAU bước dọn ⇒ hẹn giờ vẫn rời trang đúng một lần", async () => {
    const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY)
    const kyNguyenA = moTabNguoiA()
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    const theHeSauDon = getAuthGeneration()

    suKienStorageCuaKyNguyenA(truoc)

    expect(getAuthGeneration(), "tiền đề: thế hệ bị đẩy lên sau bước dọn").toBeGreaterThan(theHeSauDon)
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên KHÔNG đổi — không ai đăng nhập mới").toBe(kyNguyenA)
    expect(dieuHuong, "tiền đề: listener kỷ nguyên không tự điều hướng (store đã trống)").toHaveLength(0)

    await troi(TRE_SOCKET_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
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

  it("(B-nap) khoá còn giữ tới nắp hoãn (các lần đăng nhập nối nhau) ⇒ tới route kiểm phiên đúng một lần, không sớm hơn nắp", async () => {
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

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    if (lan2.status === "held") await lan2.hold.release()
  })

  it("(B-bo) khoá bị bỏ rơi (chưa rõ kết cục) ⇒ khoá HẾT HẠN mới rời trang, tới route kiểm phiên (máy chủ quyết cookie)", async () => {
    moTabNguoiA()
    startSecureAccountRelogin(captureSessionStamp())
    const boRoi = await acquireLoginHold()
    expect(boRoi.status, "tiền đề: một lần đăng nhập giữ khoá rồi bỏ rơi (không commit, không release)").toBe("held")

    await troi(LOGIN_HOLD_TTL_MS - LOGIN_PENDING_RECHECK_MS)
    expect(dieuHuong, "khoá còn hạn: chưa rời trang").toHaveLength(0)

    await troi(LOGIN_PENDING_RECHECK_MS * 2)
    // Lượt 4 (T1 — owner): lần đăng nhập bỏ dở có thể đã nhận cookie B rồi treo trước bước ghi kỷ nguyên. Lượt 3 đòi
    // `force_login` ở đây — đúng hành vi xoá cookie B mà Codex lần 8 chặn. Lượt 5: route kiểm phiên — cookie B còn thì giữ.
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(B-dc-khong-khoa) có kho nhật ký, KHÔNG lần đăng nhập nào ⇒ rời trang đúng hạn 2 s", async () => {
    moTabNguoiA()
    expect((await selectJournalStore())?.kind, "tiền đề: có kho nhật ký để hỏi khoá").toBe("localStorage")
    startSecureAccountRelogin(captureSessionStamp())

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(B-dc-go-khoa) lần đăng nhập gỡ khoá ĐÚNG LỐI (đăng nhập hỏng) khỏi bản ghi refresh có sẵn ⇒ rời trang đúng hạn 2 s", async () => {
    const kyNguyenA = moTabNguoiA()
    const kho = await selectJournalStore()
    expect(kho?.kind, "tiền đề: có kho nhật ký để hỏi khoá").toBe("localStorage")
    // Bản ghi của một lần refresh xong từ lâu (bằng chứng đã quá tuổi) — khoá đăng nhập sẽ GẮN lên nó, không thay nó.
    await kho!.write({
      attemptId: "refresh-cu",
      owner: "refresh-",
      phase: "in-flight",
      generationBefore: null,
      until: Date.now() - 1,
      updatedAt: Date.now() - LOGIN_HOLD_TTL_MS,
      resultKind: "success",
      loginEpoch: kyNguyenA,
    })
    startSecureAccountRelogin(captureSessionStamp())

    const lan = await acquireLoginHold()
    expect(lan.status, "tiền đề: lần đăng nhập giữ khoá").toBe("held")
    if (lan.status === "held") await lan.hold.release()
    const banGhi = await kho!.read()
    expect(banGhi?.attemptId, "tiền đề: bản ghi refresh VẪN CÒN sau khi gỡ khoá").toBe("refresh-cu")
    expect(banGhi?.loginHoldId, "tiền đề: dấu khoá đã được gỡ").toBeUndefined()

    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  /**
   * Lượt 4b (K1 — tiêu chí T1: "Khoá đã đọc được rồi hết hạn khi chưa rõ kết quả vẫn thuộc tiêu chí 1"). Hẹn giờ đã THẤY
   * khoá giữ (hoãn); khoá hết hạn; một attempt refresh THẬT (`acquireRefreshLock` — nhánh "`acquired` quá hạn ⇒ cướp được"
   * của `inspect()`) ghi đè bản ghi giữ chỗ ⇒ dấu khoá mất, kỷ nguyên KHÔNG đổi, đọc khoá lúc này ra `free`. Lần đăng nhập
   * đã thấy vẫn chưa rõ kết cục (có thể đã nhận cookie B rồi treo) ⇒ lượt 4b: giữ cookie, tải lại `/`; lượt 5: route kiểm
   * phiên (máy chủ quyết cookie) — ca giữ lịch: không rời trang khi còn thấy khoá, rời đúng lần đọc kế.
   * Lịch: khoá giành ở +300 ms ⇒ hết hạn ở +60.300 ms; hai lối đọc khoá ở các bội 500 ms (lần cuối còn khoá +60.000 ms, lần
   * kế +60.500 ms) ⇒ ghi đè ở +60.400 ms nằm đúng giữa hai lần đọc; nắp hoãn (60 s từ lần hoãn đầu) chưa tới.
   */
  it.each<[string, () => void]>([
    ["màn hình (2 s)", () => startSecureAccountRelogin(captureSessionStamp())],
    ["socket (1,5 s)", () => clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)],
  ])(
    "(K1-ghi-de) lối %s: đã thấy khoá giữ, rồi bản ghi bị attempt refresh ghi đè (mất dấu khoá, kỷ nguyên không đổi) ⇒ tới route kiểm phiên ở lần đọc kế",
    async (_loi, batDau) => {
      const kyNguyenA = moTabNguoiA()
      const kho = await selectJournalStore()
      expect(kho?.kind, "tiền đề: có kho nhật ký để hỏi khoá").toBe("localStorage")
      batDau()

      await troi(300)
      const giu = await acquireLoginHold()
      expect(giu.status, "tiền đề: tab B đang đăng nhập — giữ khoá (không commit, không release)").toBe("held")

      await troi(LOGIN_HOLD_TTL_MS - 300)
      expect(await probeLoginHold(kho), "tiền đề: lần đọc cuối của hẹn giờ (+60.000 ms) còn thấy khoá").toBe("held")
      expect(dieuHuong, "khoá còn hạn: hoãn, chưa rời trang").toHaveLength(0)

      await troi(400)
      const ghiDe = await acquireRefreshLock(null)
      expect(ghiDe.status, "tiền đề: attempt refresh cướp được bản ghi giữ chỗ đã hết hạn").toBe("acquired")
      if (ghiDe.status === "acquired") await ghiDe.handle.release()
      expect((await kho!.read())?.loginHoldId, "tiền đề: bản ghi mới không còn dấu khoá").toBeUndefined()
      expect(await probeLoginHold(kho), "tiền đề: đọc khoá lúc này ra free").toBe("free")
      expect(readLoginEpoch(), "tiền đề: kỷ nguyên KHÔNG đổi — B chưa ghi").toBe(kyNguyenA)
      expect(dieuHuong, "tiền đề: chưa rời trang trước lần đọc kế").toHaveLength(0)

      await troi(LOGIN_PENDING_RECHECK_MS)

      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    },
  )
})

/**
 * Lượt 5 (owner 12-12-2026): một cổng cho MỌI lối rời trang của hẹn giờ.
 *  - SỬA a (Codex rà phần chênh lần 9, ngoài tiêu chí): "áp mốc hiển thị cho cả lối rời trang khi kết quả chưa rõ" — lượt 4
 *    chỉ lối `force_login` chờ mốc câu báo (`leaveNotBefore`); lối "đã có lần đăng nhập khác" và lối "khoá chưa rõ" tải `/`
 *    ngay ở hạn của socket.
 *  - T4: "Cho HTTP về sau hạn socket 1,5 giây. Khi A vẫn cần đăng xuất, câu báo phải hiện đủ hai giây tính từ lúc xuất hiện,
 *    kể cả khi phản hồi của thao tác trước về muộn." Hẹn giờ của socket chỉ rời trang khi (phản hồi về VÀ câu báo đủ 2 s)
 *    HOẶC (yêu cầu kết thúc mà không có câu báo) HOẶC tới trần `SECURE_ACCOUNT_PENDING_CAP_MS`.
 * Không có kho nhật ký ở nhóm này ⇒ khoá đăng nhập đọc ra `free`.
 */
describe("cổng rời trang chung của hẹn giờ (lượt 5: SỬA a, T4)", () => {
  it("(SUA-a) socket đã dọn, màn hình nhận kết quả ở +1 s, rồi tab khác đăng nhập B ⇒ vẫn chờ đủ 2 s từ câu báo (+3 s), rời trang đúng một lần", async () => {
    moTabNguoiA()
    const dauLucGui = captureSessionStamp()
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    await troi(1000)
    startSecureAccountRelogin(dauLucGui)
    await troi(200)
    writeNewLoginEpoch(ID_NGUOI_KHAC)
    expect(dieuHuong, "tiền đề: chưa rời trang").toHaveLength(0)

    // Hạn 1,5 s của socket: lối "đã có lần đăng nhập khác" — lượt 4 tải `/` NGAY ở đây (câu báo mới hiện 0,5 s).
    await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 200 - 1)
    expect(dieuHuong, "trước mốc câu báo + 2 s: chưa rời trang").toHaveLength(0)

    await troi(1)
    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(T4-cho-phan-hoi) phản hồi HTTP về SAU hạn 1,5 s của socket ⇒ socket chưa rời trang khi phản hồi còn chờ; rời đúng 2 s sau lúc câu báo xuất hiện", async () => {
    moTabNguoiA()
    const phanHoi = treo()
    const gui = sendSecureAccountRequest(() => phanHoi.promise)
    try {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
      await troi(1800)
      expect(dieuHuong, "qua hạn 1,5 s của socket, phản hồi còn chờ: chưa rời trang").toHaveLength(0)

      phanHoi.tra(THU_HOI_CA_PHIEN_NAY)
      const { sentStamp } = await gui
      // Màn hình đặt câu báo rồi gọi nhánh relogin (cùng lúc, +1,8 s).
      startSecureAccountRelogin(sentStamp)

      await troi(SECURE_ACCOUNT_RELOGIN_DELAY_MS - 1)
      expect(dieuHuong, "câu báo mới hiện 1.999 ms: chưa rời trang").toHaveLength(0)
      await troi(1)
      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    } finally {
      phanHoi.loi(new Error("dọn ca"))
      await gui.catch(() => undefined)
    }
  })

  it("(T4-hong) phản hồi HTTP HỎNG sau hạn của socket (không có câu báo) ⇒ rời trang ở lần hỏi kế, không chờ thêm 2 s", async () => {
    moTabNguoiA()
    const phanHoi = treo()
    const gui = sendSecureAccountRequest(() => phanHoi.promise)
    clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
    await troi(1800)
    expect(dieuHuong, "tiền đề: phản hồi còn chờ — chưa rời trang").toHaveLength(0)

    phanHoi.loi(new Error("mạng đứt"))
    await gui.catch(() => undefined)
    await troi(SECURE_ACCOUNT_PENDING_RECHECK_MS)

    expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
  })

  it("(T4-tran) phản hồi HTTP treo mãi ⇒ rời trang đúng ở trần chờ (tính từ hạn của socket), không sớm hơn", async () => {
    moTabNguoiA()
    const phanHoi = treo()
    const gui = sendSecureAccountRequest(() => phanHoi.promise)
    try {
      clearAuthAndScheduleForceLogin(TRE_SOCKET_MS)
      await troi(TRE_SOCKET_MS + SECURE_ACCOUNT_PENDING_CAP_MS - 1)
      expect(dieuHuong, "trước trần: chưa rời trang").toHaveLength(0)

      await troi(1)
      expect(dieuHuong).toEqual([SESSION_CHECK_PATH])
    } finally {
      phanHoi.loi(new Error("dọn ca"))
      await gui.catch(() => undefined)
    }
  })
})
