// lib/socket/client.ts
import { io, Socket } from "socket.io-client";
import { env } from "@/lib/config/env";
import { toast } from "sonner";
import { buildLoginRedirect, isValidRedirect } from "@/lib/auth/login-redirect";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { setApiLoggedOut } from "@/lib/api/session-flags";
import {
  FORCED_PASSWORD_CHANGE_URL,
  PASSWORD_CHANGE_REQUIRED_SOCKET_EVENT,
  PASSWORD_CHANGE_REQUIRED_SOCKET_REASON,
  isOnForcedPasswordChangePage,
} from "@/lib/auth/forced-password-change";

/**
 * Lý do `revalidate_auth` CHỨNG MINH phiên đã chết — chuỗi do backend trả
 * (`Backend_FastAPI/app/socket_manager.py`, `_session_refusal_reason`, đọc tại
 * 3ff8b7eb): không còn hàng session / cache Redis trả lời "không có" / hàng DB
 * đã thu hồi-hết hạn ⇒ `"Session revoked"`; `user_blacklist` (đổi mật khẩu,
 * admin khoá) ⇒ `"User session invalidated"`.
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

    this.socket.on("disconnect", (reason) => {
      console.warn("[SocketService] ❌ Disconnected:", reason);
      this.stopHeartbeat();
      this.stopRevalidation(); // ✅ FIX-3: Stop revalidation on disconnect
      if (reason === "io server disconnect") {
        if (this.passwordChangeCut) {
          // Cắt vì phải đổi mật khẩu, KHÔNG phải mất phiên: giữ auth store.
          this.passwordChangeCut = false;
          return;
        }
        console.error(
          "[SocketService] Server disconnected session without notice → /session-refresh",
        );
        goToSessionRefreshAfterServerCut();
      }
    });

    this.socket.on("connect_error", (error) => {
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
                this.disconnect();
                this.reconnectDelay = 1000;
                this.attemptReconnect();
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
