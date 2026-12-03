// lib/socket/client.ts
import { io, Socket } from "socket.io-client";
import { env } from "@/lib/config/env";
import { toast } from "sonner";
import { buildLoginRedirect, isValidRedirect } from "@/lib/auth/login-redirect";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { setApiLoggedOut } from "@/lib/api/session-flags";
import { startSessionVerifyChain } from "./session-verify-chain";
import {
  FORCED_PASSWORD_CHANGE_URL,
  PASSWORD_CHANGE_REQUIRED_SOCKET_EVENT,
  PASSWORD_CHANGE_REQUIRED_SOCKET_REASON,
  isOnForcedPasswordChangePage,
} from "@/lib/auth/forced-password-change";

/**
 * Lý do `revalidate_auth` CHỨNG MINH phiên đã chết — chuỗi do backend trả
 * (`Backend_FastAPI/app/socket_manager.py`, `_session_refusal_reason`): không
 * còn hàng session / cache Redis trả lời "không có" VÀ `blacklist:{jti}` có mặt
 * / hàng DB đã thu hồi-hết hạn ⇒ `"Session revoked"`; `user_blacklist` (đổi mật
 * khẩu, admin khoá) ⇒ `"User session invalidated"`. Gói D D3 (R114): cache
 * Redis trả lời "không có" mà KHÔNG có `blacklist:{jti}` thì không còn tự nó là
 * "Session revoked" — hàng DB đúng jti quyết.
 *
 * CHỈ hai lý do này được `force_login` (xoá cả `refresh_token` 30 ngày).
 */
export const SOCKET_DEAD_SESSION_REASONS: ReadonlySet<string> = new Set([
  "Session revoked",
  "User session invalidated",
]);

/**
 * Lý do TẠM THỜI của realtime, không nói gì về phiên ⇒ KHÔNG đăng xuất, chỉ
 * cho socket thử lại. `"Realtime temporarily unavailable"` là lời từ chối của
 * worker đang ở chế độ suy giảm (Redis mất) — gói sửa lỗi backend
 * `fix/sua-loi-dien-tap-20261126`, `SOCKET_DEGRADED_REFUSAL`.
 */
export const SOCKET_TRANSIENT_REASONS: ReadonlySet<string> = new Set([
  "Realtime temporarily unavailable",
]);

export type RevalidationRefusalAction =
  | "password-change"
  | "force-login"
  | "retry"
  | "reauth";

/**
 * Phân loại lời từ chối của `revalidate_auth`.
 *
 * Mặc định (mọi lý do KHÔNG nằm trong hai danh sách trên, kể cả
 * `"Auth state unavailable"`, `"Validation error"`, `"No session"`,
 * `"Invalid session"`, lý do lạ hoặc thiếu) là `reauth`: đăng nhập lại nhưng
 * GIỮ `refresh_token`. Fail-preserve — một lý do mới thêm ở backend không được
 * tự động trở thành lệnh xoá phiên 30 ngày.
 */
export function classifyRevalidationRefusal(
  reason: string | undefined,
): RevalidationRefusalAction {
  if (reason === PASSWORD_CHANGE_REQUIRED_SOCKET_REASON) return "password-change";
  if (reason !== undefined && SOCKET_DEAD_SESSION_REASONS.has(reason)) return "force-login";
  if (reason !== undefined && SOCKET_TRANSIENT_REASONS.has(reason)) return "retry";
  return "reauth";
}

/**
 * R10 (owner 26-11-2026) — HỢP ĐỒNG CỐ ĐỊNH với backend: ngay trước khi worker
 * suy giảm (Redis mất) cắt từng socket trong `_cut_every_local_socket`, server
 * phát tới chính socket đó sự kiện `realtime_suspended` với payload
 * `{"reason": "redis_unavailable"}` (cùng websocket ⇒ tới TRƯỚC lệnh cắt).
 */
export const REALTIME_SUSPENDED_EVENT = "realtime_suspended";
/** Chỉ ĐÚNG lý do này được bật cờ. Lý do lạ ⇒ không bật (fail-closed ⇒ §6.3). */
export const REALTIME_SUSPENDED_REASONS: ReadonlySet<string> = new Set(["redis_unavailable"]);
/** Cờ chỉ có hiệu lực tối đa chừng này kể từ lúc nhận sự kiện. */
export const REALTIME_SUSPENDED_WINDOW_MS = 10_000;
/** Câu 6.2 owner đã duyệt nguyên văn — test ghim bằng literal. */
export const REALTIME_SUSPENDED_MESSAGE =
  "Tạm mất cập nhật trực tiếp — trang vẫn dùng được; tải lại trang để xem số mới.";

/**
 * Chuỗi kiểm phiên sau cắt tạm (R15 → R30) nay nằm ở module RIÊNG
 * `./session-verify-chain` (R29): socket chỉ KHỞI ĐỘNG nó, không có lối nào
 * của socket (`disconnect()`, bỏ cuộc sau số lần nối lại tối đa) dừng được nó.
 * Các hằng / bộ phân loại được xuất lại ở đây cho chỗ gọi cũ.
 */
export {
  REALTIME_VERIFY_MIN_INTERVAL_MS,
  REALTIME_COALESCE_JITTER_MS,
  REALTIME_SPARSE_VERIFY_MS,
  REALTIME_SPARSE_VERIFY_JITTER_MS,
  REALTIME_VERIFY_JITTER_MS,
  REALTIME_FOCUS_VERIFY_JITTER_MS,
  REALTIME_REVERIFY_DELAY_MS,
  REALTIME_REVERIFY_JITTER_MS,
  REALTIME_REVERIFY_MAX_ATTEMPTS,
  classifySessionVerifyFailure,
  startSessionVerifyChain,
  stopSessionVerifyChain,
  type SessionVerifyFailure,
} from "./session-verify-chain";

/**
 * §6.3 — server cắt socket ("io server disconnect") mà KHÔNG báo trước lý do.
 *
 * Lần cắt ấy có thể là phiên bị thu hồi, nhưng cũng có thể là `revalidate_auth`
 * từ chối vì lỗi tạm (`"Validation error"`, `"Auth state unavailable"` — backend
 * cắt TRƯỚC khi trả lời), hoặc worker suy giảm (gói sửa lỗi backend:
 * `_cut_every_local_socket` cắt mọi socket không kèm lý do). Trang KHÔNG phân
 * biệt được ⇒ KHÔNG BAO GIỜ `force_login`; giao cho `/session-refresh` phân loại
 * bằng một lần refresh thật (401 ⇒ terminal ⇒ `force_login` ở đó; lỗi tạm ⇒
 * màn thử lại; thành công ⇒ quay lại đúng trang).
 *
 * Chặn request NGAY (`setApiLoggedOut(true)`) để không request nào đi bằng
 * phiên đang nghi ngờ trong lúc chuyển trang.
 *
 * ⚠️ CỐ Ý KHÔNG gọi `clearClientAuthState()` (lệch chữ của chỉ thị R6, có lý
 * do — xem bàn giao gói C lượt 2): khi refresh THÀNH CÔNG, `/session-refresh`
 * quay lại trang đích và cần `user` còn trong store. `useAuth` chỉ hỏi
 * `/users/me` khi `isAuthenticated` (= có `user`), nên xoá store ở đây là đưa
 * người dùng về một trang đã đăng nhập mà không có danh tính, kẹt tới khi đăng
 * nhập lại. Cờ chặn request chết theo document khi điều hướng.
 */
function goToSessionRefreshAfterServerCut() {
  if (typeof window === "undefined") return;
  setApiLoggedOut(true);
  const current = window.location.pathname + window.location.search;
  const params = new URLSearchParams();
  if (isValidRedirect(current)) params.set("redirect", current);
  const qs = params.toString();
  window.location.assign(qs ? `/session-refresh?${qs}` : "/session-refresh");
}

/** F131: tới form đổi mật khẩu bị buộc — trừ khi đang ở đó (không tải lại). */
function goToForcedPasswordChange() {
  if (typeof window === "undefined") return;
  if (isOnForcedPasswordChangePage(window.location.pathname)) return;
  window.location.assign(FORCED_PASSWORD_CHANGE_URL);
}

class SocketService {
  private socket: Socket | null = null;
  // F128: server báo socket này sắp bị cắt vì phải đổi mật khẩu ⇒ lần
  // "io server disconnect" ngay sau KHÔNG phải đăng xuất (phiên HTTP còn sống).
  private passwordChangeCut = false;
  private pingInterval: NodeJS.Timeout | null = null;
  private revalidateInterval: NodeJS.Timeout | null = null; // ✅ FIX-3
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 5;

  private reconnectDelay = 1000;
  private maxReconnectDelay = 30000;
  private shutdownReconnectTimer: NodeJS.Timeout | null = null;

  // R10: mốc hết hạn (ms, `Date.now()`) của cờ "server vừa báo realtime tạm
  // ngưng". `null` = không bật. MỘT LẦN: lần ngắt kết nối kế tiếp (bất kể lý
  // do) tiêu thụ nó; quá hạn thì coi như chưa từng bật.
  private realtimeSuspendedUntil: number | null = null;
  // Thử nối lại CHÍNH socket hiện có (giữ nguyên listener của SocketHandler),
  // lùi dần 1 s → 30 s, không giới hạn số lần cho tới khi `disconnect()`.
  private realtimeRetryTimer: NodeJS.Timeout | null = null;
  private realtimeRetryDelay = 1000;

  // ✅ OPTIONAL ENHANCEMENT (Deep Dive Audit): Optimized revalidation interval
  // Changed from 5 minutes to 15 minutes for better performance
  // Rationale:
  // - Priority 3 fix handles reconnect scenarios (immediate invalidation)
  // - Server-side enforcement is robust (force_logout_all on password change)
  // - 5 min too frequent → unnecessary socket traffic
  // - 15 min is good balance between security and performance
  private REVALIDATE_INTERVAL_MS = 15 * 60 * 1000; // 15 minutes

  // ✅ PRIORITY 3 (Deep Dive Audit): Reconnect callback for cache invalidation
  private onReconnectCallback: (() => void) | null = null;

  connect() {
    // Guard: if socket already exists (connected OR connecting/reconnecting), skip
    if (this.socket) {
      if (this.socket.connected) {
        return; // Already connected, no action needed
      }
      // Socket exists but not connected yet (still reconnecting via socket.io)
      // Don't create a duplicate socket — let built-in reconnection handle it
      return;
    }

    // ✅ SECURITY FIX: No longer check token from store
    // Authentication now uses httpOnly cookies (sent automatically by browser)
    // Backend reads access_token from Cookie header

    if (process.env.NODE_ENV === "development") {
      console.log("[SocketService] Connecting to", env.NEXT_PUBLIC_API_URL);
    }
    this.reconnectAttempts = 0;

    this.socket = io(env.NEXT_PUBLIC_API_URL, {
      path: "/socket.io",
      // ✅ SECURITY FIX: Removed auth dict - token comes from httpOnly cookie
      // OLD: auth: { token }, // ❌ Token sent in auth dict (XSS risk)
      withCredentials: true, // ✅ NEW: Browser sends httpOnly cookies automatically
      transports: ["websocket", "polling"],
      reconnection: true,
      reconnectionAttempts: this.maxReconnectAttempts,
      reconnectionDelay: 1000,
      reconnectionDelayMax: 5000,
    });

    this.setupEventListeners();
  }

  private setupEventListeners() {
    if (!this.socket) return;

    this.socket.on("connect", () => {
      if (process.env.NODE_ENV === "development") {
        console.log("[SocketService] ✅ Connected:", this.socket?.id);
      }
      this.reconnectAttempts = 0;
      this.reconnectDelay = 1000;
      // Cờ chỉ dành cho ĐÚNG lần cắt đã báo trước; kết nối mới thì xoá, để
      // không nuốt một lần đăng xuất thật về sau.
      this.passwordChangeCut = false;
      if (this.shutdownReconnectTimer) {
        clearTimeout(this.shutdownReconnectTimer);
        this.shutdownReconnectTimer = null;
      }
      // R10: nối lại được rồi ⇒ dừng vòng thử lại, lần suy giảm sau bắt đầu
      // lại từ 1 s.
      this.clearRealtimeRetry();
      this.realtimeRetryDelay = 1000;
      this.startHeartbeat();
      this.startRevalidation(); // ✅ FIX-3: Start periodic auth revalidation

      // ✅ PRIORITY 3 FIX (Deep Dive Audit): Invalidate cache on reconnect
      // Solves: Stale data issue when socket disconnects and data changes on server
      if (this.onReconnectCallback) {
        if (process.env.NODE_ENV === "development") {
          console.log("[SocketService] 🔄 Triggering cache invalidation after reconnect...");
        }
        this.onReconnectCallback();
      }
    });

    // F128/F131: thông báo tới TRƯỚC lệnh cắt (cùng websocket). Không có nó,
    // lần cắt sau đây bị coi là đăng xuất và xoá auth store — người dùng mất
    // form cho tới khi tự F5.
    this.socket.on(PASSWORD_CHANGE_REQUIRED_SOCKET_EVENT, () => {
      console.warn("[SocketService] 🔐 Password change required — socket will be cut");
      this.passwordChangeCut = true;
      goToForcedPasswordChange();
    });

    // R10: server báo realtime tạm ngưng NGAY TRƯỚC khi cắt (cùng websocket).
    // Chỉ `reason` nằm trong danh sách mới bật cờ — payload thiếu, sai kiểu
    // hay lý do lạ đều KHÔNG bật, để một lần cắt vì thu hồi phiên không bao
    // giờ được ngụy trang thành "Redis chập".
    this.socket.on(REALTIME_SUSPENDED_EVENT, (payload: unknown) => {
      const reason =
        payload !== null && typeof payload === "object"
          ? (payload as { reason?: unknown }).reason
          : undefined;
      if (typeof reason === "string" && REALTIME_SUSPENDED_REASONS.has(reason)) {
        console.warn("[SocketService] ⏸️ Realtime suspended by server:", reason);
        this.realtimeSuspendedUntil = Date.now() + REALTIME_SUSPENDED_WINDOW_MS;
      } else {
        console.warn("[SocketService] realtime_suspended với lý do không nhận ra — bỏ qua");
      }
    });

    this.socket.on("disconnect", (reason) => {
      console.warn("[SocketService] ❌ Disconnected:", reason);
      this.stopHeartbeat();
      this.stopRevalidation(); // ✅ FIX-3: Stop revalidation on disconnect
      // R10: cờ MỘT LẦN — mọi lần ngắt đều tiêu thụ nó, kể cả khi lý do không
      // phải server cắt, để nó không sống sót sang một lần cắt về sau.
      const realtimeSuspended = this.consumeRealtimeSuspended();
      if (reason === "io server disconnect") {
        if (this.passwordChangeCut) {
          // Cắt vì phải đổi mật khẩu, KHÔNG phải mất phiên: giữ auth store.
          this.passwordChangeCut = false;
          return;
        }
        if (realtimeSuspended) {
          // Server đã nói lý do: Redis mất, phiên không liên quan. KHÔNG chặn
          // request, KHÔNG điều hướng, KHÔNG dọn gì. socket.io không tự nối
          // lại sau "io server disconnect" ⇒ tự thử lại, lùi dần.
          toast.info(REALTIME_SUSPENDED_MESSAGE, { duration: 10000 });
          this.scheduleRealtimeRetry();
          // R15: không bỏ qua việc xác minh phiên — chuỗi kiểm ở
          // `./session-verify-chain` (no-op nếu chuỗi của đợt này đang chạy).
          startSessionVerifyChain();
          return;
        }
        console.error(
          "[SocketService] Server disconnected session without notice → /session-refresh",
        );
        goToSessionRefreshAfterServerCut();
      }
    });

    this.socket.on("connect_error", (error) => {
      // R10: worker suy giảm từ chối bắt tay bằng "Realtime temporarily
      // unavailable". socket.io KHÔNG tự thử lại một lần bị server từ chối, và
      // giới hạn 5 lần bên dưới sẽ bỏ cuộc giữa một lần Redis mất vài phút ⇒
      // tự thử lại không giới hạn (lùi dần tới 30 s), không đăng xuất.
      if (error && SOCKET_TRANSIENT_REASONS.has(error.message)) {
        this.scheduleRealtimeRetry();
        return;
      }
      this.reconnectAttempts++;
      // Only log the first failure and when giving up — avoid console spam
      if (this.reconnectAttempts === 1) {
        console.warn(
          `[SocketService] Connection failed: ${error.message}. Will retry up to ${this.maxReconnectAttempts} times.`
        );
      }
      if (this.reconnectAttempts >= this.maxReconnectAttempts) {
        console.warn("[SocketService] Max reconnection attempts reached. Stopping.");
        this.disconnect();
      }
    });

    // Xử lý Shutdown
    this.socket.on("server_shutdown", (data: { message: string }) => {
      console.warn("[SocketService] Server is shutting down:", data.message);
      toast.info(data.message || "Server is restarting, please wait...", {
        duration: this.maxReconnectDelay,
      });

      // ✅ SỬA LỖI: Dùng `if` check thay vì `?.`
      if (this.socket) {
        this.socket.io.opts.reconnection = false;
      }
      this.disconnect();

      this.reconnectDelay = 1000;
      this.attemptReconnect();
    });
  }

  /** R10: đọc rồi XOÁ cờ; quá hạn ⇒ `false`. Gọi đúng một lần mỗi lần ngắt. */
  private consumeRealtimeSuspended(): boolean {
    const until = this.realtimeSuspendedUntil;
    this.realtimeSuspendedUntil = null;
    return until !== null && Date.now() < until;
  }

  private clearRealtimeRetry() {
    if (this.realtimeRetryTimer) {
      clearTimeout(this.realtimeRetryTimer);
      this.realtimeRetryTimer = null;
    }
  }

  /**
   * R10: thử nối lại CHÍNH socket hiện có sau một quãng lùi dần.
   *
   * Không dựng socket mới: `SocketHandler` đăng ký listener lên đúng đối tượng
   * socket đang có, dựng cái mới là mất hết sự kiện realtime cho tới khi tải
   * lại trang. `socket.connect()` trên socket đã kết nối là no-op.
   */
  private scheduleRealtimeRetry() {
    const target = this.socket;
    if (!target) return;
    this.clearRealtimeRetry();
    const delay = this.realtimeRetryDelay;
    this.realtimeRetryDelay = Math.min(delay * 2, this.maxReconnectDelay);
    this.realtimeRetryTimer = setTimeout(() => {
      this.realtimeRetryTimer = null;
      // `disconnect()` đã bỏ socket này (đăng xuất) thì thôi.
      if (this.socket === target) target.connect();
    }, delay);
  }

  private attemptReconnect() {
    if (this.shutdownReconnectTimer) {
      clearTimeout(this.shutdownReconnectTimer);
    }

    this.shutdownReconnectTimer = setTimeout(() => {
      if (this.reconnectDelay > this.maxReconnectDelay) {
        console.error("[SocketService] Shutdown reconnect failed after max delay.");
        return;
      }

      console.log(`[SocketService] Attempting reconnect after ${this.reconnectDelay}ms (shutdown)`);

      // ✅ SỬA LỖI: Dùng `if` check thay vì `?.`
      if (this.socket) {
        this.socket.io.opts.reconnection = true;
      }
      this.connect();

      this.reconnectDelay = Math.min(this.reconnectDelay * 2, this.maxReconnectDelay);
      this.attemptReconnect();
    }, this.reconnectDelay);
  }

  private startHeartbeat() {
    this.stopHeartbeat();
    this.pingInterval = setInterval(() => {
      if (this.socket?.connected) {
        this.socket.emit("ping");
      }
    }, 30000);
  }

  private stopHeartbeat() {
    if (this.pingInterval) {
      clearInterval(this.pingInterval);
      this.pingInterval = null;
    }
  }

  // ✅ FIX-3: Periodic auth revalidation methods
  private startRevalidation() {
    this.stopRevalidation();

    this.revalidateInterval = setInterval(() => {
      if (this.socket?.connected) {
        this.socket.emit(
          "revalidate_auth",
          (response: { valid: boolean; reason?: string }) => {
            if (!response.valid) {
              console.warn(
                "[SocketService] Revalidation failed:",
                response.reason
              );
              // ⚠️ Đọc mã backend tại 3ff8b7eb: mọi nhánh từ chối của
              // `revalidate_auth` đều `sio.disconnect(sid)` TRƯỚC khi trả lời,
              // nên phần lớn lần từ chối tới client dưới dạng
              // "io server disconnect" (xem handler `disconnect`) chứ không qua
              // callback này. Chưa đo runtime; callback vẫn phải đúng cho lần
              // nào câu trả lời kịp tới.
              const action = classifyRevalidationRefusal(response.reason);

              if (action === "password-change") {
                // F131: phiên còn sống, chỉ phải đổi mật khẩu ⇒ tới form,
                // không đăng xuất.
                this.disconnect();
                goToForcedPasswordChange();
                return;
              }

              if (action === "retry") {
                // Realtime tạm hỏng, phiên không liên quan: KHÔNG đăng xuất,
                // không dọn state, không điều hướng — chỉ cho socket thử lại.
                // Ngắt phía client ("io client disconnect" ⇒ không đi §6.3) rồi
                // nối lại CHÍNH socket này (giữ listener của SocketHandler).
                this.socket?.disconnect();
                this.scheduleRealtimeRetry();
                return;
              }

              this.disconnect();

              // Chặn request rồi mới dọn store — cùng một hàm với mọi lối đăng
              // xuất khác. `store.logout()` trần (bản cũ) để cờ chặn tắt.
              clearClientAuthState();

              toast.error("Your session is no longer valid. Please login again.", {
                duration: 5000,
              });

              if (typeof window !== "undefined") {
                // Return-url vô điều kiện: login lại vẫn là chính user nên quay
                // về trang cũ an toàn.
                //
                // `force_login` CHỈ khi lý do chứng minh phiên đã chết. Mọi lý do
                // khác (Redis không trả lời, lỗi DB, lý do lạ) đi `reauth`: trang
                // login hiện ra mà KHÔNG xoá `refresh_token` — `force_login` cho
                // một lỗi tạm thời là xoá phiên 30 ngày vô cớ. Không lối nào
                // dùng `/login` trần: proxy thấy `access_token` còn hạn sẽ đẩy
                // người dùng ngược về dashboard (F127).
                window.location.href = buildLoginRedirect(
                  window.location.pathname + window.location.search,
                  action === "force-login"
                    ? { forceLogin: true, reason: "session_expired" }
                    : { reauth: true, reason: "session_expired" },
                );
              }
            }
          }
        );
      }
    }, this.REVALIDATE_INTERVAL_MS);
  }

  private stopRevalidation() {
    if (this.revalidateInterval) {
      clearInterval(this.revalidateInterval);
      this.revalidateInterval = null;
    }
  }

  disconnect() {
    this.stopHeartbeat();
    this.stopRevalidation(); // ✅ FIX-3: Stop revalidation on disconnect
    if (this.shutdownReconnectTimer) {
      clearTimeout(this.shutdownReconnectTimer);
      this.shutdownReconnectTimer = null;
    }
    // R10: chủ động ngắt (đăng xuất, unmount) ⇒ dừng vòng thử lại và bỏ cờ.
    this.clearRealtimeRetry();
    this.realtimeRetryDelay = 1000;
    this.realtimeSuspendedUntil = null;
    // R29: KHÔNG đụng chuỗi kiểm phiên (`./session-verify-chain`). Socket
    // ngắt — kể cả tự bỏ cuộc sau số lần nối lại tối đa — không có nghĩa phiên
    // đã được xác minh; chỉ kết quả rõ hoặc đăng xuất mới dừng chuỗi.
    if (this.socket) {
      console.log("[SocketService] Disconnecting...");
      this.socket.disconnect();
      this.socket = null;
    }
  }

  getSocket() {
    return this.socket;
  }

  /**
   * ✅ PRIORITY 3 (Deep Dive Audit): Register callback for cache invalidation
   *
   * This method allows React Query (or other cache systems) to register a callback
   * that will be invoked whenever the socket reconnects. This ensures fresh data
   * is fetched after connection loss.
   *
   * Problem Solved:
   * - When socket disconnects for extended period, server data may change
   * - With staleTime: Infinity, React Query never auto-refetches
   * - User sees stale data until manual refresh (F5)
   *
   * Solution:
   * - On reconnect, trigger invalidation of critical queries
   * - React Query automatically refetches invalidated data
   * - UI stays fresh without user intervention
   *
   * Usage (in providers.tsx):
   * ```tsx
   * socketService.onReconnect(() => {
   *   queryClient.invalidateQueries({ queryKey: ['users'] });
   *   queryClient.invalidateQueries({ queryKey: ['leads'] });
   * });
   * ```
   */
  onReconnect(callback: () => void) {
    this.onReconnectCallback = callback;
  }
}

export const socketService = new SocketService();

/**
 * Export socket instance for direct access in components.
 * Use this for event listeners and emit operations.
 *
 * @example
 * import { socket } from "@/lib/socket/client";
 * socket.on("data_updated", handleUpdate);
 */
export const socket = {
  get connected() {
    return socketService.getSocket()?.connected || false;
  },
  connect() {
    socketService.connect();
  },
  disconnect() {
    socketService.disconnect();
  },
  on(event: string, handler: (...args: unknown[]) => void) {
    socketService.getSocket()?.on(event, handler);
  },
  off(event: string, handler?: (...args: unknown[]) => void) {
    socketService.getSocket()?.off(event, handler);
  },
  emit(event: string, ...args: unknown[]) {
    socketService.getSocket()?.emit(event, ...args);
  },
  // ✅ DEBUG: Add onAny for debugging all events
  onAny(handler: (event: string, ...args: unknown[]) => void) {
    socketService.getSocket()?.onAny(handler);
  },
  offAny(handler?: (event: string, ...args: unknown[]) => void) {
    socketService.getSocket()?.offAny(handler);
  },
};
