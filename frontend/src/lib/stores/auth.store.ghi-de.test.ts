// @vitest-environment jsdom
/**
 * Gói socket việc 1 lượt 5 (SỬA c — Codex rà phần chênh lần 9, owner 12-12-2026: "ngăn tab A ghi đè auth-storage của B khi
 * dọn store").
 *
 * `auth-storage` (persist của store xác thực) DÙNG CHUNG giữa tab. Trước lượt 5, `logout()` ghi `{ user: null }` vô điều
 * kiện ⇒ tab A dọn phiên (vd hẹn giờ đăng xuất trễ, lối 401 chung) SAU khi tab khác đã đăng nhập B thì xoá luôn bản của B
 * ⇒ lần tải trang sau của B suy ra "chưa đăng nhập".
 *
 * Store THẬT (persist THẬT vào `localStorage`), `clearClientAuthState` THẬT. "Tab B" là một bản store THỨ HAI (nạp lại
 * module — `vi.resetModules`) ghi vào CÙNG `localStorage`, đúng như một tab khác: không ca nào tự viết tay định dạng bản
 * persist.
 *
 * Mỗi ca canh MỘT luật của `persistedStateBelongsToAnotherLogin` (`auth.store.ts`):
 *  V5-khac-nguoi      bản của B mang người KHÁC (tab A không biết kỷ nguyên của mình) ⇒ A dọn, `auth-storage` vẫn B;
 *  V5-cung-tai-khoan  B là CÙNG tài khoản, đăng nhập lần khác (kỷ nguyên khác) ⇒ A dọn, `auth-storage` vẫn bản của B;
 *  V5-da-don-roi      tab A đã dọn trước, B đăng nhập, A dọn LẦN NỮA (lối khác) ⇒ `auth-storage` vẫn B;
 *  V5-doi-chung       không ai đăng nhập khác ⇒ A dọn ⇒ `auth-storage` không còn người dùng (như trước).
 * Biến thể phá dự kiến (tệp dự đoán lượt 5): `logout()` ghi null vô điều kiện ⇒ ba ca đầu ĐỎ, đối chứng xanh.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { isApiLoggedOut, setApiLoggedOut, writeNewLoginEpoch } from "@/lib/api/session-flags"
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state"
import type { User } from "@/types/api.types"

import { useAuthStore } from "./auth.store"

const NGUOI_A = { id: 25, username: "officer1", role: "officer" } as unknown as User
const NGUOI_B = { id: 99, username: "officer99", role: "officer" } as unknown as User

/** Bản persist đang nằm trong `auth-storage` (thứ lần tải trang sau đọc lại). */
function banTrongAuthStorage(): { user?: { id?: number } | null; loginEpoch?: unknown } | null {
  const raw = window.localStorage.getItem("auth-storage")
  if (raw === null) return null
  return (JSON.parse(raw) as { state?: { user?: { id?: number } | null; loginEpoch?: unknown } }).state ?? null
}

/**
 * Tab B: một bản store THỨ HAI trên cùng `localStorage`, đăng nhập `nguoi` (lần đăng nhập ghi kỷ nguyên mới rồi `setAuth`,
 * đúng thứ tự của `useAuth`). Trả kỷ nguyên của lần đăng nhập ấy — một GIÁ TRỊ, không phải promise trần.
 */
async function tabBDangNhap(nguoi: User): Promise<{ kyNguyenB: string | null }> {
  vi.resetModules()
  const tabB = await import("./auth.store")
  expect(tabB.useAuthStore, "tiền đề: tab B là một bản store KHÁC").not.toBe(useAuthStore)
  const kyNguyenB = writeNewLoginEpoch(nguoi.id)
  tabB.useAuthStore.getState().setAuth(nguoi)
  expect(banTrongAuthStorage()?.user?.id, "tiền đề: auth-storage đang mang bản của tab B").toBe(nguoi.id)
  return { kyNguyenB }
}

beforeEach(() => {
  window.localStorage.clear()
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false, loginEpoch: null })
  window.localStorage.clear()
})

afterEach(() => {
  setApiLoggedOut(false)
  useAuthStore.setState({ user: null, isAuthenticated: false, loginEpoch: null })
  window.localStorage.clear()
})

describe("auth.store · logout() không ghi đè auth-storage của lần đăng nhập khác (SỬA c)", () => {
  it("V5-khac-nguoi: tab khác đã đăng nhập B (người KHÁC) ⇒ tab A dọn ⇒ auth-storage vẫn mang B", async () => {
    // Tab A mở từ bản persist (không qua `setAuth` trong tab) ⇒ không biết kỷ nguyên của mình — chỉ luật danh tính quyết.
    useAuthStore.setState({ user: NGUOI_A, isAuthenticated: true })
    expect(useAuthStore.getState().loginEpoch, "tiền đề: tab A không biết kỷ nguyên của mình").toBeNull()
    await tabBDangNhap(NGUOI_B)

    clearClientAuthState()

    expect(isApiLoggedOut(), "tiền đề: tab A đã dọn (cờ chặn bật)").toBe(true)
    expect(useAuthStore.getState().user, "bộ nhớ của tab A đã trống").toBeNull()
    expect(banTrongAuthStorage()?.user?.id).toBe(NGUOI_B.id)
  })

  it("V5-cung-tai-khoan: tab khác đăng nhập LẠI cùng tài khoản (kỷ nguyên khác) ⇒ tab A dọn ⇒ auth-storage vẫn mang bản của lần đăng nhập mới", async () => {
    const kyNguyenA = writeNewLoginEpoch(NGUOI_A.id)
    useAuthStore.getState().setAuth(NGUOI_A)
    expect(useAuthStore.getState().loginEpoch, "tiền đề: tab A biết kỷ nguyên của mình").toBe(kyNguyenA)
    const { kyNguyenB } = await tabBDangNhap({ ...NGUOI_A } as User)
    expect(kyNguyenB, "tiền đề: lần đăng nhập mới có kỷ nguyên khác").not.toBe(kyNguyenA)

    clearClientAuthState()

    expect(useAuthStore.getState().user, "bộ nhớ của tab A đã trống").toBeNull()
    const ban = banTrongAuthStorage()
    expect(ban?.user?.id).toBe(NGUOI_A.id)
    expect(ban?.loginEpoch).toBe(kyNguyenB)
  })

  it("V5-da-don-roi: tab A đã dọn, tab khác đăng nhập B, tab A dọn LẦN NỮA (lối khác) ⇒ auth-storage vẫn mang B", async () => {
    useAuthStore.setState({ user: NGUOI_A, isAuthenticated: true })
    clearClientAuthState()
    expect(banTrongAuthStorage()?.user ?? null, "tiền đề: lần dọn đầu đã xoá A").toBeNull()
    await tabBDangNhap(NGUOI_B)

    clearClientAuthState()

    expect(banTrongAuthStorage()?.user?.id).toBe(NGUOI_B.id)
  })

  it("V5-doi-chung: không ai đăng nhập khác ⇒ tab A dọn ⇒ auth-storage không còn người dùng", () => {
    writeNewLoginEpoch(NGUOI_A.id)
    useAuthStore.getState().setAuth(NGUOI_A)
    expect(banTrongAuthStorage()?.user?.id, "tiền đề: auth-storage đang mang A").toBe(NGUOI_A.id)

    clearClientAuthState()

    expect(useAuthStore.getState().user).toBeNull()
    expect(banTrongAuthStorage()?.user ?? null).toBeNull()
  })
})
