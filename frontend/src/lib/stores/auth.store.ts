// src/lib/stores/auth.store.ts
/**
 * Authentication state management using Zustand
 *
 * ✅ SECURITY FIX: Removed localStorage token storage
 *
 * Tokens are now managed via httpOnly cookies (set by backend):
 * - access_token: Used for API requests (httpOnly, path="/")
 * - refresh_token: Used for token refresh (httpOnly, path="/api")
 *
 * This store only manages user info for UI purposes.
 * Authentication state is derived from cookie presence (verified by middleware).
 *
 * ✅ PERFORMANCE: Schema versioning prevents stale data issues after updates
 */
import { create } from "zustand";
import { createJSONStorage, persist, type StateStorage } from "zustand/middleware";
import { readLoginEpoch } from "@/lib/api/session-flags";
import type { User } from "@/types/api.types";

// ✅ VERSIONING: Increment when schema changes to auto-reset stale data
const STORAGE_VERSION = 1;

const AUTH_STORAGE_KEY = "auth-storage";

interface AuthState {
  user: User | null;
  isAuthenticated: boolean;
  /**
   * Lượt 5 (SỬA c): kỷ nguyên đăng nhập dùng chung của lần đăng nhập đã đặt `user` (`setAuth` — đọc NGAY lúc ấy, sau khi
   * lần đăng nhập đã ghi kỷ nguyên mới). Persist cùng `user` ⇒ bản trong `auth-storage` cho biết lần đăng nhập NÀO ghi nó.
   * `null` = không biết (chưa đăng nhập trong tab, storage bị chặn, bản persist cũ chưa có trường này).
   */
  loginEpoch: string | null;
  setAuth: (user: User) => void;
  setUser: (user: User) => void;
  logout: () => void;
}

type PersistedAuthState = Pick<AuthState, "user" | "loginEpoch">;

/**
 * Lượt 5 (SỬA c — Codex rà phần chênh lần 9, owner 12-12-2026: "ngăn tab A ghi đè auth-storage của B khi dọn store").
 *
 * `auth-storage` DÙNG CHUNG giữa tab; persist của zustand ghi lại bản của tab vào đó ở MỌI lần `set` (kể cả `logout()`), và
 * không có cách ghi chỉ trong bộ nhớ. Tab A dọn phiên SAU khi tab khác đã đăng nhập B ⇒ `logout()` ghi `{ user: null }` đè
 * bản của B ⇒ lần tải trang sau của B suy ra "chưa đăng nhập" (`onRehydrateStorage`). Kho dưới đây là kho mặc định của persist
 * (`localStorage`, lấy MỘT lần lúc tạo store — đúng như `createJSONStorage(() => localStorage)`) cộng một cổng: lúc
 * `logout()` thấy bản persist không phải của tab này thì lượt ghi ấy bị bỏ (chỉ bộ nhớ của tab đổi).
 */
let persistWriteSuspended = false;
let sharedStorage: Storage | null = null;

function sharedAuthStorage(): StateStorage {
  // Máy chủ dựng trang: `localStorage` không tồn tại ⇒ ném ⇒ `createJSONStorage` trả `undefined` — như kho mặc định.
  const local = localStorage;
  sharedStorage = local;
  return {
    getItem: (name) => local.getItem(name),
    setItem: (name, value) => {
      if (persistWriteSuspended) return;
      local.setItem(name, value);
    },
    removeItem: (name) => local.removeItem(name),
  };
}

function readPersistedAuthState(): Partial<PersistedAuthState> | null {
  try {
    const raw = sharedStorage?.getItem(AUTH_STORAGE_KEY) ?? null;
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as { state?: unknown } | null;
    const state = parsed?.state;
    return typeof state === "object" && state !== null ? (state as Partial<PersistedAuthState>) : null;
  } catch {
    return null;
  }
}

/**
 * SỬA c: bản đang nằm trong `auth-storage` có CHẮC là của một lần đăng nhập KHÁC tab này không — thì `logout()` không được
 * xoá nó. Ba luật, mỗi luật một bằng chứng:
 *  1. tab này không còn người dùng nào (đã dọn rồi) ⇒ bản persist còn người dùng là do tab khác ghi SAU lần dọn trước của
 *     tab này (hydrate từ `localStorage` là đồng bộ lúc tạo store) — vd lần dọn thứ hai từ một lối khác;
 *  2. hai kỷ nguyên đăng nhập đều biết và KHÁC nhau ⇒ lần đăng nhập khác (kể cả CÙNG tài khoản) đã ghi bản ấy;
 *  3. hai `id` người dùng đều là số và KHÁC nhau ⇒ người khác.
 * Không chứng minh được (bản rỗng / hỏng / không đọc được, hoặc cùng kỷ nguyên, cùng người) ⇒ `false` ⇒ xoá như trước.
 * Giới hạn: bản của B ghi lúc kỷ nguyên "không biết" (hoặc bản cũ chưa có `loginEpoch`) mà B CÙNG tài khoản với A ⇒ không
 * chứng minh được ⇒ vẫn xoá (hành vi cũ).
 */
function persistedStateBelongsToAnotherLogin(own: AuthState): boolean {
  const persisted = readPersistedAuthState();
  const persistedUser = persisted?.user;
  if (persistedUser === null || persistedUser === undefined) return false;
  if (own.user === null) return true;
  const persistedEpoch = persisted?.loginEpoch;
  if (typeof persistedEpoch === "string" && own.loginEpoch !== null && persistedEpoch !== own.loginEpoch) return true;
  const persistedId = (persistedUser as { id?: unknown }).id;
  const ownId = (own.user as { id?: unknown } | null)?.id;
  return typeof persistedId === "number" && typeof ownId === "number" && persistedId !== ownId;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      user: null,
      isAuthenticated: false,
      loginEpoch: null,

      setAuth: (user: User) => {
        // ✅ SECURITY FIX: No longer store token in localStorage
        // Token is managed via httpOnly cookies by backend

        set({
          user,
          isAuthenticated: true,
          loginEpoch: readLoginEpoch(),
        });
      },

      setUser: (user: User) => {
        // Update only user info
        set({ user });
      },

      logout: () => {
        // ✅ SECURITY FIX: No need to clear localStorage
        // Cookies are cleared by backend /logout endpoint
        // Note: "Nhắc sau" 24h dismiss persists through logout/login (by design)

        // Lượt 5 (SỬA c): bản persist là của lần đăng nhập khác ⇒ chỉ dọn bộ nhớ của tab này, KHÔNG ghi đè bản ấy.
        const keepSharedRecord = persistedStateBelongsToAnotherLogin(get());
        persistWriteSuspended = keepSharedRecord;
        try {
          set({
            user: null,
            isAuthenticated: false,
            loginEpoch: null,
          });
        } finally {
          persistWriteSuspended = false;
        }
      },
    }),
    {
      name: AUTH_STORAGE_KEY, // localStorage key (only stores user info now)
      version: STORAGE_VERSION, // ✅ VERSIONING: Auto-reset on schema change
      storage: createJSONStorage<PersistedAuthState>(sharedAuthStorage),
      partialize: (state): PersistedAuthState => ({
        // ✅ SECURITY FIX: Only persist user info (not token)
        user: state.user,
        // Lượt 5 (SỬA c): lần đăng nhập nào ghi bản này — xem `persistedStateBelongsToAnotherLogin`.
        loginEpoch: state.loginEpoch,
        // isAuthenticated will be re-derived from cookies on page load
      }),
      migrate: (persistedState, version) => {
        // ✅ VERSIONING: Handle migration when version changes
        if (version !== STORAGE_VERSION) {
          // Reset to default state on version mismatch
          return { user: null, isAuthenticated: false, loginEpoch: null };
        }
        return persistedState as AuthState;
      },
      onRehydrateStorage: () => (state) => {
        // ✅ SECURITY FIX: Check if cookies exist to set isAuthenticated
        // This is a client-side hint only; real auth is verified by middleware
        if (state && typeof window !== "undefined") {
          // Check if access_token cookie exists (non-httpOnly check not possible)
          // We'll rely on API calls to validate auth state
          state.isAuthenticated = !!state.user;
        }
      },
    }
  )
);
