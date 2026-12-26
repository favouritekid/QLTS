// src/lib/api/client.ts
/**
 * Axios client instance with auto-refresh interceptors
 *
 * ✅ FIX-4 ENHANCED: Mutex lock + queue + 100ms browser delay
 * Prevents race conditions and token reuse detection triggers
 *
 * ✅ CSRF Protection: Double-Submit Cookie pattern
 * Automatically sends X-CSRF-Token header for state-changing requests
 *
 * Features:
 * - Auto-refresh access token on 401 errors
 * - Mutex lock prevents duplicate refresh requests
 * - Queue concurrent requests during refresh
 * - 100ms delay for browser cookie persistence
 * - CSRF token injection for POST/PUT/DELETE/PATCH
 * - Prevent infinite loops
 * - Graceful error handling
 */
import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";

import {
  getCSRFToken,
  requiresCSRFToken,
  isCSRFError,
  CSRF_HEADER_NAME,
} from "./csrf";
import { env } from "@/lib/config/env";
import { inspectVersionHeaders } from "@/lib/api/api-versioning";
import {
  markSessionKeptAlive,
  markStaleSessionRequest,
  refreshAccessToken,
  shouldClearAuthCookies,
  isRefreshFailure,
} from "./refresh";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";
import {
  FORCED_PASSWORD_CHANGE_URL,
  isOnForcedPasswordChangePage,
  isPasswordChangeRequiredError,
} from "@/lib/auth/forced-password-change";
import {
  captureSessionStamp,
  getAuthGeneration,
  isApiLoggedOut,
  isStaleSessionStamp,
  markLeavingByForce,
  readLoginEpochState,
  setApiLoggedOut,
  type LoginEpochRead,
  type SessionStamp,
} from "./session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { leaveForReauth } from "@/lib/auth/reauth-after-session-loss";
export const API_BASE_URL = env.NEXT_PUBLIC_API_URL;

// ============================================
// 🚫 LOGOUT GUARD (window-level flag)
// ============================================
// Định nghĩa đã dời sang `./session-flags` để `refresh.ts` và các lối dọn phiên
// dùng được mà không phải import cả axios client (contract ở đầu `refresh.ts`).
// Re-export để mọi caller sẵn có giữ nguyên đường import.
export { isApiLoggedOut, setApiLoggedOut };

/**
 * Gói C R27: cờ trên config của MỘT request để interceptor KHÔNG tự điều hướng
 * reauth khi lần gửi lại sau refresh vẫn 401. Chỉ yêu cầu kiểm phiên sau cắt
 * realtime (`lib/socket/client.ts`) dùng nó: ở đó owner chốt `force_login`
 * (R18) và chính nơi gọi tự quyết.
 */
export const SKIP_REPLAY_REAUTH = "qltsSkipReplayReauth" as const;

/**
 * Gói C R33: khoá trên config ghi THẾ HỆ phiên (`getAuthGeneration()`) lúc
 * request được gửi. Phản hồi về khi thế hệ đã đổi ⇒ thuộc phiên cũ, bỏ qua.
 */
export const AUTH_GENERATION_ON_CONFIG = "qltsAuthGeneration" as const;

/**
 * Gói C R41 (Codex Z1): khoá trên config ghi KỶ NGUYÊN ĐĂNG NHẬP dùng chung
 * giữa tab (`readLoginEpochState()`) lúc gửi. Thế hệ (R33) là của TỪNG tab:
 * tab khác đăng nhập không đổi nó, nên một mình nó không nhận ra phản hồi cũ.
 */
export const LOGIN_EPOCH_ON_CONFIG = "qltsLoginEpoch" as const;

type StampedConfig = {
  [AUTH_GENERATION_ON_CONFIG]?: number;
  [LOGIN_EPOCH_ON_CONFIG]?: LoginEpochRead;
};

/**
 * Dấu phiên của request; request không mang dấu (tạo ngoài `api`) ⇒ dấu của lúc bắt đầu xử lý (bản NỚI — dùng để BỎ QUA phản hồi
 * cũ). Export cho nhánh 409 đổi mật khẩu của `useAuth` (việc 1 bước 3.6 / V5): MỘT nguồn đọc dấu trên config.
 */
export function requestSessionStamp(config: unknown): SessionStamp {
  const c = config as StampedConfig | undefined;
  const now = captureSessionStamp();
  return {
    generation: c?.[AUTH_GENERATION_ON_CONFIG] ?? now.generation,
    epoch: c?.[LOGIN_EPOCH_ON_CONFIG] ?? now.epoch,
  };
}

/**
 * Dấu phiên LÚC GỬI của request — bản CHẶT (việc 1, W4.3): config không mang đủ hai khoá dấu ⇒ `null` ("không chứng minh được"),
 * KHÔNG rơi về dấu "bây giờ" như `requestSessionStamp`. Dùng cho hành động CHO PHÉP (khôi phục trạng thái đăng nhập), nơi dấu
 * "bây giờ" sẽ luôn trông như cùng phiên.
 */
export function readStampOnConfig(config: unknown): SessionStamp | null {
  const c = config as StampedConfig | undefined;
  const generation = c?.[AUTH_GENERATION_ON_CONFIG];
  const epoch = c?.[LOGIN_EPOCH_ON_CONFIG];
  if (typeof generation !== "number" || epoch === undefined) return null;
  return { generation, epoch };
}

/** Luồng xác thực: 401 ở đây là kết quả của chính luồng đó, không phải "mất phiên". */
const AUTH_FLOW_PATHS = [
  "/auth/login",
  "/auth/logout",
  "/auth/register",
  "/auth/refresh",
  "/auth/forgot-password",
  "/auth/reset-password",
  "/auth/verify-mfa",
];

function isAuthFlowUrl(url: string | undefined): boolean {
  return !!url && AUTH_FLOW_PATHS.some((path) => url.includes(path));
}

// Create axios instance
export const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true, // ✅ Send HttpOnly cookies (refresh_token)
  // Tắt cơ chế XSRF của axios: phần mềm tự gắn `X-CSRF-Token` ở interceptor dưới,
  // không có cookie `XSRF-TOKEN`. Để mặc định thì axios ≥ 1.21 CHỜ đọc
  // `cookieStore` rồi mới gửi (khi giao diện và API cùng tên miền, như production)
  // ⇒ dấu phiên đóng ở interceptor không còn là dấu của lúc GỬI.
  // Khoá: `axios-gui-ngay.test.ts`.
  withXSRFToken: false,
  headers: {
    "Content-Type": "application/json",
  },
});

// ============================================
// 🔒 AUTO-REFRESH TOKEN MECHANISM
// ============================================
// Logic single-flight (mutex + queue + delay 100ms cookie-persist) đã được
// tách sang ./refresh (`refreshAccessToken`) để dùng chung cho: interceptor
// 401, CSRF-recovery, và hook proactive (useProactiveTokenRefresh).

// ============================================
// 📤 REQUEST INTERCEPTOR
// ============================================

api.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    // ✅ LOGOUT GUARD: Block non-auth requests after logout.
    // After logoutMutation sets _loggedOut=true, stale React Query
    // observers may still fire requests before components unmount.
    // Rejecting them here prevents spurious 401 errors.
    if (isApiLoggedOut() && !config.url?.includes("/auth/")) {
      return Promise.reject(new axios.Cancel("Blocked: logged out"));
    }

    // R33 (gói C): đóng dấu thế hệ phiên lúc GỬI. Lần gửi lại sau refresh dùng
    // lại config này và được đóng dấu lại — đúng thế hệ của lúc gửi lại.
    const stamped = config as InternalAxiosRequestConfig & StampedConfig;
    stamped[AUTH_GENERATION_ON_CONFIG] = getAuthGeneration();
    // R41: kèm kỷ nguyên đăng nhập dùng chung (tab khác đăng nhập ⇒ đổi).
    stamped[LOGIN_EPOCH_ON_CONFIG] = readLoginEpochState();

    // ✅ CSRF Protection: Add X-CSRF-Token header for state-changing requests
    // The csrf_token cookie is set by backend on login/refresh (httpOnly=false)
    if (requiresCSRFToken(config.method)) {
      const csrfToken = getCSRFToken();
      if (csrfToken) {
        config.headers[CSRF_HEADER_NAME] = csrfToken;
      }
      // Note: If token is missing, request will proceed but backend may reject
      // This handles edge cases like first login before cookie is set
    }

    // ✅ OPTIONAL ENHANCEMENT: Auto-detect FormData
    if (config.data instanceof FormData) {
      delete config.headers["Content-Type"];
      if (process.env.NODE_ENV === "development") {
        console.log("[API Client] 📤 FormData detected - Auto-setting multipart headers");
      }
    }

    return config;
  },
  (error: AxiosError) => Promise.reject(error)
);

// ============================================
// 🔁 REFRESH FAILURE TRIAGE (dùng chung 2 nhánh)
// ============================================
type RefreshTriage =
  | { action: "logout" }
  | { action: "reject"; error: unknown };

/**
 * Refresh thất bại: phiên đã chết (logout) hay lỗi tạm thời (giữ phiên)?
 *
 * Quyết định LOGOUT đọc thẳng `outcome` đã phân loại qua `shouldClearAuthCookies`
 * — chỉ `terminal` mới được xoá cookie. Ba loại còn lại (`safe-retryable`,
 * `nonterminal-stop`, `ambiguous`) đều giữ phiên.
 *
 * Chọn lỗi để reject thì phụ thuộc CALL SITE, không suy từ status:
 *
 *  - `reject: "original"` (nhánh 401) — trả lại chính `AxiosError 401` gốc.
 *    Retry predicate ở `providers.tsx` chỉ chặn retry khi thấy một
 *    **`AxiosError` thật, 4xx, có `response`**. Trả `RefreshFailure` ở đây là
 *    trả một lỗi không phải AxiosError ⇒ React Query retry 3 lần, mỗi lần bắn
 *    thêm một `POST /auth/refresh` vào đúng quota dùng chung của cả trường.
 *
 *  - `reject: "cause"` (nhánh CSRF) — trả `RefreshFailure` để giữ NGUYÊN NHÂN
 *    thật. Lỗi gốc ở đó là 403 CSRF, mà `handleApiError` map 403 → "Bạn không
 *    có quyền thực hiện thao tác này": báo sai hoàn toàn khi nguyên nhân thật
 *    là backend 5xx. Nhánh này chạy cho mutation và `mutations: { retry: false }`
 *    nên không có nguy cơ retry storm.
 *
 * Trả kết quả có nhãn thay vì sentinel `null`: với sentinel, kiểu
 * `AxiosError | unknown | null` bị TypeScript thu về `unknown` nên guard
 * `!== null` không kiểm được gì ở compile time.
 */
function triageRefreshFailure(
  originalError: unknown,
  refreshError: unknown,
  opts: { tag: string; reject: "original" | "cause" },
): RefreshTriage {
  if (shouldClearAuthCookies(refreshError)) {
    return { action: "logout" };
  }

  const kind = isRefreshFailure(refreshError) ? refreshError.outcome.kind : "unknown";
  console.warn(
    `[API Client] ⏳ ${opts.tag}: refresh không thành công (${kind}) — giữ phiên, không logout`,
  );

  // Đánh dấu để các consumer khác (vd query /users/me trong useAuth) không tự
  // đăng xuất khi thấy 401 — quyết định "giữ phiên" đã được đưa ra ở đây.
  return {
    action: "reject",
    error: markSessionKeptAlive(
      opts.reject === "original" ? originalError : refreshError,
    ),
  };
}

/**
 * Đăng xuất cứng khi phiên đã chết: chặn request kế tiếp, XOÁ store, rồi hard
 * redirect kèm return-url.
 *
 * Dùng chung cho cả hai nhánh. Trước đây nhánh CSRF thiếu bước clear store,
 * nên sau redirect `auth.store` vẫn rehydrate `user` từ localStorage
 * (`partialize` giữ `user`, và `isAuthenticated = !!user`) → app khởi động lại
 * như đang đăng nhập trên một session đã bị thu hồi.
 */
async function performSessionExpiredLogout(pathname: string, search: string) {
  if (typeof window === "undefined") return;

  // Cùng một `clearClientAuthState()` với `LoginSessionResetGate`. Trước đây
  // logic này nằm inline ở đây, nên khi gate ra đời sẽ có HAI bản dọn state —
  // và chúng chỉ cần lệch nhau một bước là trang login lại rehydrate `user` của
  // phiên vừa chết.
  clearClientAuthState();

  window.location.href = buildLoginRedirect(pathname + search, {
    forceLogin: true,
    reason: "session_expired",
  });
}

// ============================================
// 📥 RESPONSE INTERCEPTOR WITH AUTO-REFRESH
// ============================================

api.interceptors.response.use(
  // Success responses — inspect soft-cutoff headers (Wave B+30 deprecation,
  // Wave B+90 schema-version mismatch) before passing through.
  (response) => {
    try {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      inspectVersionHeaders(response.headers as any)
    } catch {
      // Defensive — versioning is observability, never block the response
    }
    return response
  },

  // Error responses - handle 401 with auto-refresh
  async (error: AxiosError) => {
    const originalRequest = error.config as InternalAxiosRequestConfig &
      StampedConfig & {
        _retry?: boolean;
        [SKIP_REPLAY_REAUTH]?: boolean;
      };

    // ========================================
    // R33 (gói C, Codex X2): phản hồi của PHIÊN CŨ tới muộn
    // ========================================
    // Request được gửi ở một thế hệ phiên đã qua (dọn auth rồi đăng nhập lại
    // trong cùng document — vd đổi mật khẩu ⇒ `router.push("/login")`). Lỗi của
    // nó nói về phiên cũ: KHÔNG refresh / gửi lại bằng cookie của phiên mới,
    // KHÔNG reauth, KHÔNG force_login. Reject kèm cờ "giữ phiên" để `useAuth`
    // (R11) cũng không ra quyết định đăng xuất nào.
    // R41 (Codex Z1): "phiên cũ" gồm cả trường hợp TAB KHÁC đã đăng nhập (kỷ
    // nguyên dùng chung đổi) trong lúc request này bay — cookie giờ là của
    // phiên mới; 401 cũ không được reauth / force_login / refresh. Phiên mới
    // được nhận im lặng: request kế tiếp chạy bằng cookie mới.
    //
    // Việc 1 bước 3.6 (V5, mang từ `ee93061d`): gắn thêm dấu RIÊNG "request của phiên cũ" lên chính lỗi — kết luận của bộ chặn đi
    // theo lỗi tới người gọi (nhánh 409 đổi mật khẩu của `useAuth`), người gọi không phải đọc lại kỷ nguyên. Đây là chỗ DUY NHẤT
    // trong tệp kết luận "phiên cũ" trên một lỗi có thể là 409 (mọi mã trạng thái, cả lần gửi lại sau làm mới — lần gửi lại đi qua
    // lại bộ chặn này). Các chỗ còn lại (nhánh 401 / CSRF 403 sau làm mới) chỉ nhận lỗi 401 / 403 hoặc lỗi làm mới.
    const requestStamp = requestSessionStamp(originalRequest);
    if (isStaleSessionStamp(requestStamp)) {
      return Promise.reject(markStaleSessionRequest(markSessionKeptAlive(error)));
    }

    // ========================================
    // STEP 0 (gói C R27): 401 SAU khi đã refresh + gửi lại
    // ========================================
    // `_retry` = request này CHÍNH LÀ lần gửi lại sau refresh (nhánh 401 hoặc
    // nhánh CSRF bên dưới). Vẫn 401 ⇒ phiên không còn xác minh được. Trước đây
    // nhánh này chỉ rơi xuống `return Promise.reject(error)` ở cuối: lỗi tới
    // caller nhưng không ai điều hướng (Codex Q4). Nay ⇒ `leaveForReauth()`:
    // dọn state + `/login?reauth=true` (giữ refresh token — 401 của backend
    // không phân biệt phiên chết với lỗi DB tạm, xem helper). Hàm tự chỉ chạy
    // một lần, và không làm gì khi tab đã/đang đăng xuất.
    //
    // KHÔNG áp cho: luồng xác thực (`/auth/login`, `/auth/logout`, …) và yêu
    // cầu kiểm phiên của socket — cái đó tự quyết theo R18 (`force_login`).
    if (
      error.response?.status === 401 &&
      originalRequest?._retry &&
      !originalRequest[SKIP_REPLAY_REAUTH] &&
      !isAuthFlowUrl(originalRequest.url)
    ) {
      leaveForReauth();
      return Promise.reject(error);
    }

    // ========================================
    // STEP 1: Check if this is a 401 error
    // ========================================
    if (
      error.response?.status === 401 &&
      originalRequest &&
      !originalRequest._retry &&
      !originalRequest.url?.includes("/auth/login") &&
      !originalRequest.url?.includes("/auth/register") &&
      !originalRequest.url?.includes("/auth/refresh") &&
      !originalRequest.url?.includes("/auth/forgot-password") &&
      !originalRequest.url?.includes("/auth/reset-password") &&
      !originalRequest.url?.includes("/auth/verify-mfa")
    ) {
      // Skip refresh during logout - requests may arrive after cookies
      // are cleared but before components unmount. Just reject silently.
      if (isApiLoggedOut()) {
        return Promise.reject(error);
      }

      const currentPath = typeof window !== "undefined" ? window.location.pathname : "";
      // Capture search CÙNG LÚC (trước await refresh) — tránh trộn pathname cũ
      // với query mới nếu user điều hướng client-side trong lúc refresh.
      const currentSearch = typeof window !== "undefined" ? window.location.search : "";

      // Don't redirect if already on public pages
      const publicPages = ["/login", "/register", "/forgot-password", "/reset-password"];
      if (publicPages.includes(currentPath)) {
        return Promise.reject(error);
      }

      // ========================================
      // STEP 2: REFRESH (single-flight) + RETRY
      // refreshAccessToken() tự xử lý mutex/queue/100ms (xem ./refresh):
      // request đầu là leader gọi /auth/refresh, các request khác chờ.
      // ========================================
      originalRequest._retry = true;

      try {
        await refreshAccessToken();
        // R16 (gói C): thu hồi / đăng xuất tới TRONG LÚC chờ refresh ⇒ không
        // gửi lại. Guard của request interceptor miễn mọi URL `/auth/` (để
        // `/auth/logout` đi được), nên `/auth/change-password`, `/auth/mfa/*`…
        // sẽ lọt nếu chỉ trông vào nó. Gắn cờ "giữ phiên" để `useAuth` không tự
        // ra thêm một quyết định đăng xuất chồng lên lối đang chạy.
        // R33: đổi phiên trong lúc chờ refresh ⇒ cũng không gửi lại (cookie bây
        // giờ là của phiên MỚI, request là của phiên CŨ).
        if (isApiLoggedOut() || isStaleSessionStamp(requestStamp)) {
          return Promise.reject(markSessionKeptAlive(error));
        }
        // Refresh thành công → retry request gốc với cookie mới.
        return api(originalRequest);
      } catch (refreshError) {
        // R33: refresh của phiên cũ hỏng muộn (vd 401 terminal về sau khi đã
        // đăng nhập lại) ⇒ không được đăng xuất phiên mới.
        if (isStaleSessionStamp(requestStamp)) {
          return Promise.reject(markSessionKeptAlive(error));
        }
        // Lỗi TẠM THỜI (429 RATE_LIMITED / 5xx / mạng đứt) KHÔNG phải bằng
        // chứng phiên đã chết → giữ phiên, chỉ để request gốc thất bại. Trước
        // đây một lần 429 trên /auth/refresh là đủ đá officer về /login giữa
        // lúc nhập liệu (audit prod 2026-07-30). Phân loại TRƯỚC khi log để
        // một 429 bình thường không đổ console.error vào monitoring.
        const triage = triageRefreshFailure(error, refreshError, {
          tag: "401",
          // Trả lại chính AxiosError 401 gốc: predicate retry ở providers.tsx
          // chỉ chặn retry khi thấy AxiosError 4xx CÓ response.
          reject: "original",
        });
        if (triage.action === "reject") {
          return Promise.reject(triage.error);
        }

        console.error("[API Client] ❌ Refresh failed:", refreshError);

        // Fallback Logout: chặn API tiếp theo, clear store, rồi hard
        // redirect KÈM return-url để sau khi đăng nhập lại quay về đúng trang.
        if (typeof window !== "undefined" && !publicPages.includes(currentPath)) {
          console.log("[API Client] 🚪 Session invalid — logging out...");
          await performSessionExpiredLogout(currentPath, currentSearch);
        }

        return Promise.reject(refreshError);
      }
    }

    // ========================================
    // C2 SECURITY FIX: Handle PASSWORD_CHANGE_REQUIRED
    // ========================================
    if (isPasswordChangeRequiredError(error)) {
      // F131: tới trang CÓ form (`/settings`). Đang ở đó rồi thì chỉ reject —
      // các query của khung dashboard vẫn 403 và mỗi lần chuyển trang lại bắn
      // chúng lần nữa (vòng lặp tải lại).
      if (
        typeof window !== "undefined" &&
        !isOnForcedPasswordChangePage(window.location.pathname)
      ) {
        console.log("[API Client] 🔐 Password change required - redirecting...");
        markLeavingByForce();
        window.location.href = FORCED_PASSWORD_CHANGE_URL;
      }

      return Promise.reject(error);
    }

    // ========================================
    // CSRF ERROR HANDLING — Recovery via refresh
    // ========================================
    // When csrf_token cookie expires (24h) but refresh_token (30d) is still valid,
    // CSRF middleware blocks with 403 BEFORE auth can return 401.
    // Fix: attempt /auth/refresh (CSRF-exempt) to get a new csrf_token cookie,
    // then retry the original request once.
    if (error.response?.status === 403) {
      const errorData = error.response?.data as { error_code?: string; detail?: string } | undefined;
      const errorCode = errorData?.error_code;

      if (isCSRFError(errorCode) && originalRequest && !originalRequest._retry) {
        console.warn("[API Client] 🛡️ CSRF error detected:", errorCode, "— attempting recovery via refresh");

        // Capture path/search TRƯỚC await refresh — cùng lý do với nhánh 401:
        // user có thể điều hướng client-side trong lúc refresh đang bay, và
        // return-url sẽ trộn pathname cũ với query mới.
        const csrfPath = typeof window !== "undefined" ? window.location.pathname : "";
        const csrfSearch = typeof window !== "undefined" ? window.location.search : "";

        // Skip recovery on public pages or during logout
        if (typeof window !== "undefined") {
          const publicPages = ["/login", "/register", "/forgot-password", "/reset-password"];
          if (publicPages.includes(csrfPath) || isApiLoggedOut()) {
            return Promise.reject(error);
          }
        }

        // Try refresh — /auth/refresh là CSRF-exempt và set lại csrf_token cookie.
        // Dùng chung refreshAccessToken() (single-flight) — tránh chạy song song
        // với một refresh do 401 đang diễn ra.
        originalRequest._retry = true;
        try {
          await refreshAccessToken();

          // R16 (gói C): cùng chốt với nhánh 401 — đăng xuất tới trong lúc chờ
          // refresh ⇒ không gửi lại request gốc. R33: đổi phiên cũng vậy.
          if (isApiLoggedOut() || isStaleSessionStamp(requestStamp)) {
            return Promise.reject(markSessionKeptAlive(error));
          }

          if (process.env.NODE_ENV === "development") {
            console.log("[API Client] ✅ CSRF recovery: refresh succeeded, retrying original request");
          }

          // Retry — interceptor sẽ đọc lại csrf_token mới từ document.cookie.
          return api(originalRequest);
        } catch (refreshError) {
          // R33: cùng chốt với nhánh 401 — refresh của phiên cũ hỏng muộn không
          // được đăng xuất phiên mới.
          if (isStaleSessionStamp(requestStamp)) {
            return Promise.reject(markSessionKeptAlive(refreshError));
          }
          // Cùng một triage với nhánh 401 — hai nhánh này đã từng drift nhau
          // (xem comment "Dùng chung refreshAccessToken()" phía trên), nên
          // quyết định logout nằm ở MỘT chỗ duy nhất.
          //
          // Fallback là refreshError chứ KHÔNG phải `error`: lỗi gốc ở nhánh
          // này là 403 CSRF, mà handleApiError map 403 → "Bạn không có quyền
          // thực hiện thao tác này" — báo sai hẳn nguyên nhân khi thực chất
          // backend đang 5xx. Mutation không retry nên không sợ retry storm.
          const triage = triageRefreshFailure(error, refreshError, {
            tag: "CSRF recovery",
            // Mutation đã `retry: false`, nên giữ NGUYÊN NHÂN thật quan trọng
            // hơn — 403 CSRF gốc sẽ báo sai thành "không có quyền".
            reject: "cause",
          });
          if (triage.action === "reject") {
            return Promise.reject(triage.error);
          }

          console.warn("[API Client] ❌ CSRF recovery failed (refresh rejected) — redirecting to login");

          // Dùng chung đường logout với nhánh 401 — trước đây nhánh này quên
          // clear store nên user cũ vẫn rehydrate như đang đăng nhập.
          await performSessionExpiredLogout(csrfPath, csrfSearch);

          return Promise.reject(refreshError);
        }
      }

      // Non-CSRF 403 errors (e.g., PASSWORD_CHANGE_REQUIRED already handled above)
    }

    // For non-401 errors, just reject
    return Promise.reject(error);
  }
);

// ============================================
// 📊 EXPORT
// ============================================

export { api as apiClient };
export default api;
