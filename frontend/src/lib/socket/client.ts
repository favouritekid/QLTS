// lib/socket/client.ts
import { io, Socket } from "socket.io-client";
import { env } from "@/lib/config/env";
import { toast } from "sonner";
import { buildLoginRedirect, isValidRedirect } from "@/lib/auth/login-redirect";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import {
  captureSessionStamp,
  isApiLoggedOut,
  isStaleSessionStamp,
  setApiLoggedOut,
  type SessionStamp,
} from "@/lib/api/session-flags";
import { getRefreshInFlight } from "@/lib/api/refresh";
import {
  latestCompletedId,
  latestRefreshCompletion,
  subscribeRefreshCompleted,
  type RefreshCompletion,
} from "@/lib/api/refresh-completion";
import { startSessionVerifyChain } from "./session-verify-chain";
import {
  FORCED_PASSWORD_CHANGE_URL,
  PASSWORD_CHANGE_REQUIRED_SOCKET_EVENT,
  PASSWORD_CHANGE_REQUIRED_SOCKET_REASON,
  isOnForcedPasswordChangePage,
} from "@/lib/auth/forced-password-change";
import { navigateUnlessSecureAccountPending } from "@/lib/auth/secure-account-in-flight";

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

/**
 * Tab đang đứng ở chính trang buộc đổi mật khẩu. MỘT hàm cho cả phần tự lành
 * bắt tay (B4) lẫn hẹn giờ R10 (S-2): ở trang ấy không nối lại socket nào.
 */
function onForcedPasswordChangePage(): boolean {
  return typeof window !== "undefined" && isOnForcedPasswordChangePage(window.location.pathname);
}

/** F131: tới form đổi mật khẩu bị buộc — trừ khi đang ở đó (không tải lại). */
function goToForcedPasswordChange() {
  if (typeof window === "undefined") return;
  if (isOnForcedPasswordChangePage(window.location.pathname)) return;
  window.location.assign(FORCED_PASSWORD_CHANGE_URL);
}

// ---------------------------------------------------------------------------
// Tự lành CÓ GIỚI HẠN khi máy chủ TỪ CHỐI bắt tay (gói socket sau đăng nhập,
// 11-12-2026, kế hoạch bản 3 — B1…B7)
// ---------------------------------------------------------------------------
//
// Ca gốc: ngay sau đăng nhập, socket bắt tay bằng cookie lúc đăng nhập đúng lúc
// một lần làm mới vừa thay cookie ấy ⇒ máy chủ từ chối (ĐÚNG — phiên cũ đã bị
// rotate). socket.io KHÔNG tự thử lại một lần bị máy chủ từ chối
// (`CONNECT_ERROR` ⇒ `destroy()` ⇒ `active === false`), nên trang không bao giờ
// có realtime cho tới khi tải lại.
//
// Phần này cho ĐÚNG đối tượng socket bị từ chối thử lại, có giới hạn:
//  - một lần, 1–4 s sau lần từ chối ĐẦU;
//  - sau đó mỗi thông báo "làm mới hoàn tất" (`refresh-completion.ts`) cấp
//    tối đa MỘT lần — không có token mới thì thử lại cũng vô ích;
//  - nối lại CHÍNH đối tượng cũ (`target.connect()`), không `io()` mới, để
//    listener `SocketHandler` đã gắn vẫn nhận sự kiện;
//  - CHỈ hẹn giờ được nối (P-6 / NỢ-SK-3): `connect()`, thông báo hoàn tất,
//    `focus`, `visibilitychange` chỉ kiểm điều kiện rồi HẸN (nếu chưa có hẹn) —
//    một thông báo từ tab khác tới mọi tab cùng lúc, thử ngay là các tab dồn
//    vào cùng một nhịp trước trần tần suất theo địa chỉ nguồn.
// Không bao giờ:
//  - nới điều kiện nào ở máy chủ (mỗi lần thử vẫn qua đủ các kiểm của bắt tay);
//  - dẫn một `connect_error` tới đăng xuất / `force_login` / chuyển trang;
//  - nối lại một socket chỉ vì `!active` — socket bị CỐ Ý đóng (đăng xuất,
//    máy chủ cắt, buộc đổi mật khẩu, `revalidate_auth` từ chối, bỏ cuộc) nằm
//    trong `noRecovery` và phần này không bao giờ chạm vào nó;
//  - thử lại cho một phiên đã đổi (dấu phiên chụp NGAY TRƯỚC `io()` mở socket,
//    không phải lúc lỗi tới).

/** Lần thử ĐẦU sau lần từ chối đầu: 1 s + ngẫu nhiên tới 3 s (1–4 s). */
export const HANDSHAKE_FIRST_RETRY_MIN_MS = 1000;
export const HANDSHAKE_FIRST_RETRY_SPREAD_MS = 3000;
/** Lần thử nhờ một thông báo hoàn tất (tới lúc nào cũng vậy): rải 0–5 s. */
export const HANDSHAKE_COMPLETION_SPREAD_MS = 5000;

export type HandshakeRecoverySource =
  | "timer"
  | "connect-call"
  | "refresh-completed"
  | "focus"
  | "visibilitychange";

/**
 * Q-1 / Q-2 / Q-5 (Codex rà phần chênh lần 4, 12-12-2026): listener NGHIỆP VỤ
 * (SocketHandler, dashboard…) thuộc về DỊCH VỤ, không thuộc về một đối tượng
 * socket — xem `SocketService.on`. Kiểu tham số do nơi đăng ký quyết (socket.io
 * không kiểm kiểu payload); `never[]` để mọi chữ ký handler đều gán được mà
 * không cần `any`.
 */
export type RealtimeListener = (...args: never[]) => void;
/** Listener nghiệp vụ cho MỌI sự kiện (`onAny`). */
export type RealtimeAnyListener = (event: string, ...args: never[]) => void;
/** Bản bọc dịch vụ gắn lên socket thay cho listener nghiệp vụ. */
type RealtimeDispatch = (...args: unknown[]) => void;
type RealtimeAnyDispatch = (event: string, ...args: unknown[]) => void;

interface HandshakeRecovery {
  /** ĐÚNG đối tượng socket bị từ chối — lượt hồi chỉ áp cho nó. */
  readonly target: Socket;
  /** Dấu phiên chụp NGAY TRƯỚC `io()` mở socket (B1). */
  readonly origin: SessionStamp;
  /** Đã thử ít nhất một lần chưa. */
  attempted: boolean;
  /** `id` thông báo hoàn tất mới nhất, chụp NGAY TRƯỚC lần thử gần nhất. */
  idAtAttempt: string | null;
  /** Mỗi `id` cấp tối đa MỘT lượt. */
  readonly usedIds: Set<string>;
  /** Đã được cấp một lượt (do một `id` mới) mà chưa dùng. */
  granted: boolean;
  timer: ReturnType<typeof setTimeout> | null;
  /** Đang có một lần thử bay (chưa biết kết quả). */
  inFlight: boolean;
  /** Đang chờ một lần làm mới trong tab xong (B5 bước 6). */
  waitingForRefresh: boolean;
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
  // lùi dần 1 s → 30 s, không giới hạn số lần cho tới khi `disconnect()` —
  // và mỗi lần chỉ khi các điều kiện của `mayRealtimeRetry` còn đúng (S-2).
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

  // B1: dấu phiên chụp NGAY TRƯỚC `io()` mở từng socket, không bao giờ lúc lỗi tới.
  private readonly originStamps = new WeakMap<Socket, SessionStamp>();
  // B2: socket bị CỐ Ý đóng — phần tự lành không bao giờ nối lại chúng; R10
  // cũng không, trừ ca ở `realtimeRetryAllowed`.
  private readonly noRecovery = new WeakSet<Socket>();
  // S-2: socket có lần đóng có chủ ý MỚI NHẤT là một lần cắt tạm ĐÃ XÁC NHẬN
  // (`realtime_suspended` + "io server disconnect"; `revalidate_auth` →
  // `retry`). R10 — và chỉ R10 — giữ quyền nối lại nó, kể cả qua những lần máy
  // chủ còn từ chối tạm lần thử của chính vòng ấy. Mọi lối đóng có chủ ý khác
  // xoá quyền này (`forbidRecovery`).
  private readonly realtimeRetryAllowed = new WeakSet<Socket>();
  // P-2 (Codex rà phần chênh 11-12-2026): số lần đóng CÓ CHỦ Ý của từng socket
  // (mọi lối đi qua `forbidRecovery`: `disconnect()` của dịch vụ, buộc đổi mật
  // khẩu, máy chủ cắt, `revalidate_auth` → `retry`). ACK `retry` của
  // `revalidate_auth` chụp số này LÚC GỬI; lúc nhận mà số đã đổi ⇒ lần kết nối
  // phát ra ACK ấy đã bị cố ý đóng ⇒ ACK hết hiệu lực, kể cả trên CÙNG đối tượng.
  private readonly deliberateCloses = new WeakMap<Socket, number>();
  // B4: lượt hồi đang mở (tối đa một, cho đúng `this.socket`).
  private handshakeRecovery: HandshakeRecovery | null = null;
  private removeRecoverySignals: (() => void) | null = null;

  // Q-1 / Q-2 / Q-5 (Codex rà phần chênh lần 4, 12-12-2026): SỔ listener nghiệp
  // vụ. Bản trước, façade `socket.on` gắn thẳng vào đối tượng socket lúc gọi ⇒
  // đối tượng đổi (phiên đổi, `server_shutdown` dựng lại) thì listener nằm lại
  // trên đối tượng cũ, hoặc gắn trễ tới khi React phát hiện đối tượng mới. Nay:
  //  - gắn: `on()` gắn ngay vào socket hiện tại (nếu có); `connect()` gắn MỌI
  //    mục trong sổ vào socket mới ĐỒNG BỘ ngay sau `io()`, trước khi trả về;
  //  - gỡ: `disconnect()` gỡ mọi thứ đã gắn khỏi socket bị bỏ, TRƯỚC khi ngắt;
  //  - trùng: cùng `(event, listener)` đăng ký lại ⇒ không gắn thêm;
  //  - chặn: thứ gắn lên socket là bản BỌC; sự kiện chỉ tới listener khi
  //    `eventBelongsToCurrentSession(socket, dấu GỐC)` — sự kiện của socket thuộc
  //    phiên cũ (kể cả khi nó còn là `this.socket`) không tới listener nghiệp vụ.
  // Handler NỘI BỘ của dịch vụ (`setupEventListeners`) không nằm trong sổ.
  private readonly listenerRegistry = new Map<string, Set<RealtimeListener>>();
  private readonly anyListenerRegistry = new Set<RealtimeAnyListener>();
  // Bản bọc đã gắn lên TỪNG socket — gỡ đúng cái đã gắn.
  private readonly attachedListeners = new WeakMap<
    Socket,
    Map<string, Map<RealtimeListener, RealtimeDispatch>>
  >();
  private readonly attachedAnyListeners = new WeakMap<
    Socket,
    Map<RealtimeAnyListener, RealtimeAnyDispatch>
  >();

  connect() {
    // Guard: if socket already exists (connected OR connecting/reconnecting), skip
    if (this.socket) {
      const existing = this.socket;
      // Q-1 lần 4 (1b): chỉ GIỮ socket có sẵn khi dấu phiên GỐC của nó (chụp ngay
      // trước `io()`) còn thuộc phiên hiện tại — cùng MỘT helper với mọi tác
      // động loại hai. Dấu thiếu / cũ ⇒ đây là socket của phiên CŨ (vd mở trước
      // khi tab khác đăng nhập cùng người dùng, lúc `SocketHandler` chưa mount):
      // dọn nó như `disconnect()` của dịch vụ rồi dựng socket mới bên dưới, mang
      // dấu phiên HIỆN TẠI. KHÔNG BAO GIỜ nối lại chính đối tượng cũ. Phép đối
      // chiếu đứng TRƯỚC nhánh "đã nối" — socket cũ đã nối cũng phải thay.
      if (this.eventBelongsToCurrentSession(existing, this.originStamps.get(existing))) {
        if (existing.connected) {
          return; // Already connected, no action needed
        }
        // Socket có mà chưa nối. Lỗi ĐƯỜNG TRUYỀN thì socket.io tự nối lại
        // (`active` vẫn true) — không dựng socket thứ hai. Máy chủ TỪ CHỐI bắt
        // tay thì socket.io KHÔNG tự nối lại; chỉ khi đang có lượt hồi cho ĐÚNG
        // đối tượng này mới kiểm lại (không tự cấp lượt, không nối ngay — chỉ
        // hẹn giờ nếu chưa có hẹn, B5 bước 5b). Mọi ca khác: để yên
        // — KHÔNG BAO GIỜ nối lại chỉ vì `!active` (socket có thể đã bị cố ý cắt).
        if (this.handshakeRecovery && this.handshakeRecovery.target === existing) {
          void this.tryHandshakeRecovery("connect-call");
        }
        return;
      }
      console.warn("[SocketService] existing socket belongs to an earlier session — replacing it");
      this.disconnect();
    }

    // Q-1 lần 5 (Codex): cổng cờ chặn request đứng ở ĐƯỜNG CHUNG, ngay trước khi
    // dựng socket mới — áp cho MỌI lối tới đây: lần gọi vừa dọn socket phiên cũ
    // ở trên, lần gọi SAU đó (khi `this.socket` đã là `null`), hẹn 0–5 s của
    // `SocketHandler` (chỉ kiểm cờ lúc đặt hẹn), hẹn dựng lại sau
    // `server_shutdown`. Cờ bật (đăng xuất, tab khác đăng nhập NGƯỜI KHÁC, máy
    // chủ cắt) ⇒ không dựng. Socket phiên cũ (nếu có) vẫn được dọn ở trên.
    if (isApiLoggedOut()) return;

    // ✅ SECURITY FIX: No longer check token from store
    // Authentication now uses httpOnly cookies (sent automatically by browser)
    // Backend reads access_token from Cookie header

    if (process.env.NODE_ENV === "development") {
      console.log("[SocketService] Connecting to", env.NEXT_PUBLIC_API_URL);
    }
    this.reconnectAttempts = 0;

    // B1 / S-1: dấu phiên của socket này chụp NGAY TRƯỚC `io()` — `io()` đã bắt
    // đầu mở kết nối (bắt tay mang cookie của lúc ấy) trước khi trả về. Một lần
    // từ chối tới sau khi phiên đã đổi (đăng nhập ở tab khác, đăng xuất) không
    // được dùng dấu của phiên MỚI để xin thử lại cho socket của phiên CŨ.
    const stamp = captureSessionStamp();
    const created = io(env.NEXT_PUBLIC_API_URL, {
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
    this.originStamps.set(created, stamp);
    // P-3 (Codex rà phần chênh 11-12-2026): KHÔNG xoá dấu "cố ý đóng" hay quyền
    // R10 của `created` ở đây. socket.io-client luôn trả đối tượng MỚI (namespace
    // đã có ⇒ Manager mới), nên một lệnh xoá chỉ có tác dụng khi một đối tượng
    // từng bị cố ý đóng được trả lại — mà khi ấy handler CŨ vẫn gắn trên nó, xoá
    // dấu là mở lại đường cho chính các handler ấy.
    this.socket = created;

    this.setupEventListeners();
    // Q-1 / Q-2 lần 4: listener nghiệp vụ gắn vào socket MỚI ngay tại đây —
    // đồng bộ, cùng chỗ với handler nội bộ, trước khi `connect()` trả về ⇒ không
    // sự kiện nào của socket này tới trước listener.
    this.attachRegisteredListeners(created);
  }

  private setupEventListeners() {
    if (!this.socket) return;
    // Đối tượng mà các handler dưới đây thuộc về — để phân biệt với một socket
    // khác đã thay chỗ nó trong `this.socket`.
    const target = this.socket;
    // Dấu phiên GỐC của chính đối tượng này (chụp NGAY TRƯỚC `io()`, B1 / S-1) —
    // không đổi suốt đời đối tượng.
    const origin = this.originStamps.get(target);
    // P-7 + Q-1/Q-2/Q-5 (Codex rà phần chênh lần 2, 11-12-2026): mỗi handler
    // dưới đây tách HAI loại tác động.
    //  - Loại một — chỉ chạm CHÍNH đối tượng phát sự kiện (`forbidRecovery(target)`,
    //    `target.disconnect()`): chạy cho mọi socket, kể cả socket cũ / phiên cũ.
    //  - Loại hai — chạm TAB, PHIÊN hay trạng thái DÙNG CHUNG (chặn API, điều
    //    hướng, dọn đăng nhập, toast, `this.disconnect()`, cờ / hẹn giờ dùng
    //    chung): CHỈ khi `eventBelongsToCurrentSession` nói sự kiện còn thuộc
    //    phiên hiện tại. Không handler nào tự viết lại điều kiện ấy.

    this.socket.on("connect", () => {
      // Loại hai cả handler (bộ đếm, cờ đổi mật khẩu, hẹn R10 / dựng lại,
      // heartbeat / revalidation, callback làm mới dữ liệu của tab):
      //  - P-7: socket CŨ nối được (ai đó gọi `connect()` trên đối tượng cũ);
      //  - lượt này: CHÍNH socket hiện tại tự nối lại sau khi phiên đã đổi.
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      if (this.handshakeRecovery && this.handshakeRecovery.target === target) {
        console.info("[SocketService] recovered");
        this.clearHandshakeRecovery();
      }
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
      // Q-1 (Codex rà phần chênh lần 3): hai nhịp định kỳ giữ ĐÚNG đối tượng và
      // dấu GỐC của lần khởi động này — không đọc lại `this.socket` lúc chạy.
      this.startHeartbeat(target, origin);
      this.startRevalidation(target, origin); // ✅ FIX-3: Start periodic auth revalidation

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
      // Loại một — B2: socket này sắp bị cắt có chủ ý ⇒ phần tự lành / R10 không
      // được nối lại nó. Chỉ chạm CHÍNH đối tượng này ⇒ giữ cho MỌI socket (siết).
      this.forbidRecovery(target);
      // Loại hai — cờ dùng chung, P-7: cờ này NỚI lần cắt "io server disconnect"
      // kế tiếp (không sang /session-refresh) ⇒ chỉ socket HIỆN TẠI của phiên
      // HIỆN TẠI được bật. Thông báo muộn của socket CŨ mà bật hộ thì lần cắt
      // KHÔNG báo trước của socket hiện tại (có thể là thu hồi phiên) bị nuốt.
      if (this.eventBelongsToCurrentSession(target, origin)) this.passwordChangeCut = true;
      // Loại hai — điều hướng cả tab, Q-5: CHỈ khi dấu gốc còn thuộc phiên hiện
      // tại. Lệnh của tài khoản A không được đưa phiên B tới form đổi mật khẩu.
      // `evenIfReplaced`: socket đã bị thay trong CÙNG phiên vẫn được điều hướng
      // (P7d2 — máy chủ nói chính tài khoản này phải đổi mật khẩu; siết).
      //
      // Gói socket việc 1 lượt 3 (G — Codex Q-5): tab đang chờ phản hồi "Bảo mật
      // tài khoản" của CHÍNH nó ⇒ hoãn — phản hồi HTTP quyết (giữ phiên ⇒ trang
      // tự tới form; thu hồi cả phiên này ⇒ dọn + đăng nhập lại), máy chủ phát sự
      // kiện này TRƯỚC khi trả phản hồi. Yêu cầu hỏng ⇒ lệnh hoãn chạy, và kiểm
      // lại phiên ĐÚNG LÚC chạy (`lib/auth/secure-account-in-flight.ts`).
      //
      // Lượt 4 (T3): lệnh mang dấu GỐC của socket = phiên sở hữu — chỉ yêu cầu
      // đang chờ của CHÍNH phiên ấy hoãn / bỏ được nó. Thiếu dấu gốc ⇒ phép kiểm
      // bên trong vốn không bao giờ cho điều hướng ⇒ không tạo lệnh nào.
      //
      // Lượt 5 (T3): yêu cầu của CÙNG phiên đã hỏng TRƯỚC khi lệnh này tới (kết
      // cục chưa rõ) ⇒ lệnh chỉ chạy khi máy chủ còn nhận phiên.
      if (!origin) return;
      navigateUnlessSecureAccountPending(origin, () => {
        if (this.eventBelongsToCurrentSession(target, origin, { evenIfReplaced: true })) {
          goToForcedPasswordChange();
        }
      });
    });

    // R10: server báo realtime tạm ngưng NGAY TRƯỚC khi cắt (cùng websocket).
    // Chỉ `reason` nằm trong danh sách mới bật cờ — payload thiếu, sai kiểu
    // hay lý do lạ đều KHÔNG bật, để một lần cắt vì thu hồi phiên không bao
    // giờ được ngụy trang thành "Redis chập".
    this.socket.on(REALTIME_SUSPENDED_EVENT, (payload: unknown) => {
      // Loại hai — P-7: thông báo của socket CŨ (hay của phiên cũ) không được ghi
      // cờ dùng chung — cờ ấy biến lần cắt KẾ TIẾP của socket hiện tại thành
      // "cắt tạm" (nới).
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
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
      // Loại một — B2: máy chủ CẮT có chủ ý ⇒ phần tự lành không bao giờ nối lại
      // đối tượng này. Chỉ chạm CHÍNH nó ⇒ chạy cho mọi socket (siết). Cắt tạm
      // đã xác nhận (R10) vẫn nối lại — nhưng CHỈ qua `scheduleRealtimeRetry`,
      // không qua phần tự lành. `forbidRecovery` cũng xoá quyền R10 cũ; chỉ
      // nhánh cắt tạm đã xác nhận bên dưới ghi lại quyền ấy.
      if (reason === "io server disconnect") this.forbidRecovery(target);
      // Loại hai — dừng heartbeat / revalidation, tiêu cờ cắt tạm, hẹn R10,
      // toast, chuỗi kiểm phiên, chặn request + /session-refresh:
      //  - P-7: lần ngắt của socket CŨ tới muộn;
      //  - Q-1: CHÍNH socket hiện tại nhưng phiên đã đổi (tab khác đăng nhập) —
      //    lần cắt của phiên cũ không được chặn API / chuyển trang của phiên mới.
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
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
          // S-2: cắt tạm ĐÃ XÁC NHẬN ⇒ R10 giữ quyền nối lại đúng đối tượng
          // này dù nó nằm trong `noRecovery`.
          this.realtimeRetryAllowed.add(target);
          this.scheduleRealtimeRetry(target);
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
      // Loại hai cả handler (hẹn R10 dùng chung, bộ đếm 5 lần, phần tự lành,
      // `this.disconnect()` khi bỏ cuộc). Bỏ NGAY, trước mọi nhánh:
      //  - S-2: lỗi của một socket CŨ (đã bị thay chỗ trong `this.socket`);
      //  - lượt này: lỗi của CHÍNH socket hiện tại sau khi phiên đã đổi.
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      // R10: worker suy giảm từ chối bắt tay bằng "Realtime temporarily
      // unavailable". socket.io KHÔNG tự thử lại một lần bị server từ chối, và
      // giới hạn 5 lần bên dưới sẽ bỏ cuộc giữa một lần Redis mất vài phút ⇒
      // tự thử lại không giới hạn (lùi dần tới 30 s), không đăng xuất.
      if (error && SOCKET_TRANSIENT_REASONS.has(error.message)) {
        this.scheduleRealtimeRetry(target);
        return;
      }
      // B4: máy chủ TỪ CHỐI bắt tay (`active === false`) ⇒ phần tự lành lo, có
      // giới hạn; KHÔNG đi bộ đếm bên dưới. Không bao giờ đăng xuất / chuyển
      // trang ở đây.
      if (this.handleHandshakeRefusal(target)) return;
      this.reconnectAttempts++;
      // Only log the first failure and when giving up — avoid console spam
      if (this.reconnectAttempts === 1) {
        // socket.io chỉ tự nối lại sau lỗi ĐƯỜNG TRUYỀN (`active` còn true);
        // máy chủ từ chối bắt tay thì nó không tự thử lại lần nào.
        console.warn(
          `[SocketService] Connection failed: ${error.message}. socket.io retries transport errors only (gives up after ${this.maxReconnectAttempts} failures); a refused handshake is not retried by socket.io.`
        );
      }
      if (this.reconnectAttempts >= this.maxReconnectAttempts) {
        console.warn("[SocketService] Max reconnection attempts reached. Stopping.");
        this.disconnect();
      }
    });

    // Xử lý Shutdown
    this.socket.on("server_shutdown", (data: { message: string }) => {
      // Q-2 (Codex rà phần chênh lần 2): kiểm NGAY khi nhận, TRƯỚC toast, đổi
      // tuỳ chọn nối lại, `this.disconnect()` (dừng heartbeat / revalidation,
      // huỷ hẹn, bỏ `this.socket`) và hẹn dựng lại — mọi việc ở đây là loại hai:
      //  - P-1 / P-7: thông báo của socket CŨ (đã bị thay);
      //  - P-1 / B6: phiên đổi GIỮA lúc mở socket và lúc nhận thông báo — dấu
      //    được kiểm là dấu GỐC (chụp ngay trước `io()`), không phải dấu lúc
      //    nhận. Thiếu dấu gốc ⇒ cũng bỏ (fail-closed).
      // Phiên đổi SAU thông báo: hẹn giờ `attemptReconnect` kiểm lại trước MỖI
      // lần dựng. Đường dựng socket MỚI giữ nguyên (NỢ-SK-1).
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      console.warn("[SocketService] Server is shutting down:", data.message);
      toast.info(data.message || "Server is restarting, please wait...", {
        duration: this.maxReconnectDelay,
      });

      target.io.opts.reconnection = false;
      this.disconnect();

      this.reconnectDelay = 1000;
      this.attemptReconnect(target, origin);
    });
  }

  /**
   * MỘT NGUỒN (Codex rà phần chênh lần 2, 11-12-2026 — Q-1/Q-2/Q-3/Q-5): sự
   * kiện / phản hồi / hẹn giờ gắn với socket `target` có còn được tác động lên
   * TAB — phiên, trang, trạng thái dùng chung — không?
   *
   * Ba vòng rà liền nhau tìm ra cùng một loại lỗi ở chỗ mới: sự kiện của socket
   * CŨ hay của PHIÊN CŨ vẫn chặn API, điều hướng, dọn đăng nhập… của tab đang
   * thuộc phiên khác. Mọi tác động loại hai trong tệp này đi qua hàm này; không
   * nơi nào tự viết lại điều kiện.
   *
   * Đúng khi CẢ BA:
   *  - `target` vẫn là socket hiện tại — trừ khi nơi gọi nói rõ
   *    `evenIfReplaced` (chỉ hỏi phiên: điều hướng buộc đổi mật khẩu của socket
   *    đã bị thay trong CÙNG phiên; hẹn giờ dựng lại sau `server_shutdown`,
   *    vốn chạy SAU khi chính lần tắt ấy đã bỏ `target`);
   *  - có dấu GỐC (`origin` — chụp ngay trước `io()` mở `target`, B1). Thiếu
   *    ⇒ sai (fail-closed);
   *  - phiên chưa đổi kể từ lúc ấy (`isStaleSessionStamp`: thế hệ của tab +
   *    kỷ nguyên đăng nhập dùng chung).
   *
   * Không quyết việc loại một (`forbidRecovery(target)`, `target.disconnect()`):
   * chúng chỉ chạm chính đối tượng phát sự kiện và luôn được chạy.
   */
  private eventBelongsToCurrentSession(
    target: Socket,
    origin: SessionStamp | undefined,
    options: { evenIfReplaced?: boolean } = {},
  ): origin is SessionStamp {
    if (!options.evenIfReplaced && target !== this.socket) return false;
    if (!origin) return false;
    return !isStaleSessionStamp(origin);
  }

  // -------------------------------------------------------------------------
  // B2–B5: tự lành khi máy chủ từ chối bắt tay
  // -------------------------------------------------------------------------

  /**
   * B2: đánh dấu socket bị CỐ Ý đóng, và huỷ lượt hồi của nó (nếu có).
   *
   * S-2: lần đóng có chủ ý MỚI NHẤT quyết quyền của R10 ⇒ xoá quyền R10 cũ ở
   * MỌI lối. Hai nhánh cắt tạm đã xác nhận gọi hàm này TRƯỚC rồi mới tự ghi
   * lại quyền (`realtimeRetryAllowed.add`).
   */
  private forbidRecovery(target: Socket | null) {
    if (!target) return;
    // P-2: mọi lần đóng có chủ ý làm ACK `retry` đã gửi trước đó hết hiệu lực.
    this.deliberateCloses.set(target, this.deliberateCloseCount(target) + 1);
    this.noRecovery.add(target);
    this.realtimeRetryAllowed.delete(target);
    if (this.handshakeRecovery && this.handshakeRecovery.target === target) {
      this.clearHandshakeRecovery();
    }
  }

  /** P-2: số lần đóng có chủ ý của `target` tới lúc này (chưa lần nào ⇒ 0). */
  private deliberateCloseCount(target: Socket): number {
    return this.deliberateCloses.get(target) ?? 0;
  }

  private clearHandshakeRecovery() {
    const state = this.handshakeRecovery;
    if (state?.timer) clearTimeout(state.timer);
    this.handshakeRecovery = null;
    if (this.removeRecoverySignals) {
      this.removeRecoverySignals();
      this.removeRecoverySignals = null;
    }
  }

  /**
   * Thông báo hoàn tất này có được cấp lượt cho lượt hồi này không: chưa dùng,
   * khác `id` đã thấy lúc thử, và thuộc ĐÚNG phiên của socket — cùng kỷ nguyên
   * đăng nhập (đã biết) với dấu lúc mở socket, HOẶC phát trong chính tab này
   * khi dấu ấy chưa cũ. Được thì đánh dấu đã dùng.
   */
  private takeCompletion(state: HandshakeRecovery, completion: RefreshCompletion): boolean {
    if (completion.id === state.idAtAttempt) return false;
    if (state.usedIds.has(completion.id)) return false;
    const originEpoch = state.origin.epoch.known ? state.origin.epoch.epoch : null;
    const sameEpoch =
      completion.epoch !== null && originEpoch !== null && completion.epoch === originEpoch;
    const sameTab = completion.local && !isStaleSessionStamp(state.origin);
    if (!sameEpoch && !sameTab) return false;
    state.usedIds.add(completion.id);
    return true;
  }

  private scheduleHandshakeAttempt(state: HandshakeRecovery, delayMs: number) {
    if (state.timer) return;
    state.timer = setTimeout(() => {
      state.timer = null;
      void this.tryHandshakeRecovery("timer");
    }, delayMs);
  }

  /**
   * B4: xử lý một `connect_error` không phải lý do tạm. Trả `true` khi phần
   * tự lành nhận lo lần lỗi này (bộ đếm 5 lần KHÔNG được tăng).
   */
  private handleHandshakeRefusal(target: Socket): boolean {
    if (target !== this.socket || this.noRecovery.has(target)) return false;
    // So nghiêm: chỉ `false` mới chứng minh máy chủ từ chối (socket.io đã
    // `destroy()`). Lỗi đường truyền giữ `active` ⇒ socket.io tự nối lại.
    if (target.active !== false) return false;

    const existing = this.handshakeRecovery;
    if (existing && existing.target === target) {
      // Từ chối SAU một lần thử. Lần thử ấy đã xong (hỏng).
      existing.inFlight = false;
      // Có thông báo hoàn tất MỚI từ sau lúc thử (kể cả tới GIỮA lúc thử và
      // lúc bị từ chối) ⇒ đúng MỘT lần nữa, rải 0–5 s. Không có ⇒ nằm chờ.
      const latest = latestRefreshCompletion();
      if (!existing.granted && latest && this.takeCompletion(existing, latest)) {
        existing.granted = true;
        this.scheduleHandshakeAttempt(existing, Math.random() * HANDSHAKE_COMPLETION_SPREAD_MS);
      }
      return true;
    }

    const origin = this.originStamps.get(target);
    if (!origin || isStaleSessionStamp(origin)) return false;
    if (isApiLoggedOut()) return false;
    if (onForcedPasswordChangePage()) return false;

    this.clearHandshakeRecovery();
    const state: HandshakeRecovery = {
      target,
      origin,
      attempted: false,
      idAtAttempt: null,
      usedIds: new Set<string>(),
      granted: false,
      timer: null,
      inFlight: false,
      waitingForRefresh: false,
    };
    this.handshakeRecovery = state;
    this.installRecoverySignals();
    console.warn("[SocketService] handshake refused — recovery armed");
    this.scheduleHandshakeAttempt(
      state,
      HANDSHAKE_FIRST_RETRY_MIN_MS + Math.random() * HANDSHAKE_FIRST_RETRY_SPREAD_MS,
    );
    return true;
  }

  /** Nghe các tín hiệu đánh thức trong lúc có lượt hồi; gỡ khi lượt hồi kết thúc. */
  private installRecoverySignals() {
    if (this.removeRecoverySignals) return;
    const unsubscribe = subscribeRefreshCompleted((completion) => {
      const state = this.handshakeRecovery;
      if (!state) return;
      // Lần thử đầu chưa chạy ⇒ nó sẽ tự chụp `id` này. Đang có lần thử bay ⇒
      // lúc bị từ chối sẽ đọc lại thông báo mới nhất. Chỉ khi NẰM CHỜ mới cấp.
      if (state.attempted && !state.inFlight && !state.granted && this.takeCompletion(state, completion)) {
        state.granted = true;
      }
      void this.tryHandshakeRecovery("refresh-completed");
    });
    if (typeof window === "undefined" || typeof document === "undefined") {
      this.removeRecoverySignals = unsubscribe;
      return;
    }
    const onFocus = () => {
      void this.tryHandshakeRecovery("focus");
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") void this.tryHandshakeRecovery("visibilitychange");
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    this.removeRecoverySignals = () => {
      unsubscribe();
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }

  /**
   * B5: hàm DUY NHẤT được nối lại một socket bị từ chối. Mọi nguồn (hẹn giờ,
   * `connect()`, thông báo hoàn tất, `focus`, `visibilitychange`) đều đi qua
   * đây, theo đúng thứ tự kiểm sau. Chỉ nguồn `timer` đi tới bước 6–7 (nối);
   * mọi nguồn khác dừng ở bước 5b (hẹn giờ).
   */
  private async tryHandshakeRecovery(source: HandshakeRecoverySource): Promise<void> {
    // 1. Còn lượt hồi, cho ĐÚNG socket hiện tại, và socket ấy không bị cố ý đóng.
    const state = this.handshakeRecovery;
    if (!state) return;
    const target = state.target;
    if (target !== this.socket || this.noRecovery.has(target)) {
      this.clearHandshakeRecovery();
      return;
    }
    // 2. Phiên đã đổi kể từ lúc MỞ socket ⇒ huỷ hẳn.
    if (isStaleSessionStamp(state.origin)) {
      this.clearHandshakeRecovery();
      return;
    }
    // 3. Tab đã đăng xuất / đang chặn request ⇒ huỷ hẳn.
    if (isApiLoggedOut()) {
      this.clearHandshakeRecovery();
      return;
    }
    // 4. Đang có lần thử bay, hoặc socket đã nối / đang tự nối ⇒ thôi.
    if (state.inFlight || target.connected || target.active) return;
    // 5. Quyền thử: chưa thử lần nào, HOẶC đã được cấp một lượt, HOẶC có
    //    thông báo hoàn tất mới hợp lệ chưa dùng. `connect()` / `focus` /
    //    `visibilitychange` chỉ kiểm lại — tự chúng không cấp lượt nào.
    if (state.attempted && !state.granted) {
      const latest = latestRefreshCompletion();
      if (!latest || !this.takeCompletion(state, latest)) return;
      state.granted = true;
    }
    // 5b. P-6 / NỢ-SK-3: CHỈ hẹn giờ được nối. Nguồn khác đủ quyền thì HẸN —
    //     chưa thử lần nào ⇒ 1–4 s như lần đầu; được cấp lượt ⇒ 0–5 s — và chỉ
    //     khi chưa có hẹn nào (đang chờ lần làm mới ở bước 6 cũng tính là có).
    //     Đã có hẹn thì thôi: KHÔNG huỷ hẹn để thử ngay. Một thông báo từ tab
    //     khác tới mọi tab cùng lúc; thử ngay là các tab dồn vào một nhịp.
    if (source !== "timer") {
      if (state.timer || state.waitingForRefresh) return;
      this.scheduleHandshakeAttempt(
        state,
        state.attempted
          ? Math.random() * HANDSHAKE_COMPLETION_SPREAD_MS
          : HANDSHAKE_FIRST_RETRY_MIN_MS + Math.random() * HANDSHAKE_FIRST_RETRY_SPREAD_MS,
      );
      return;
    }
    // 6. Đang có lần làm mới bay trong tab ⇒ chờ nó xong (cookie mới) rồi kiểm
    //    lại TỪ ĐẦU — phiên có thể đã đổi trong lúc chờ.
    const pending = getRefreshInFlight();
    if (pending) {
      if (state.waitingForRefresh) return;
      state.waitingForRefresh = true;
      try {
        await pending;
      } catch {
        // Kết quả lần làm mới không quyết định ở đây; bước 1–5 quyết.
      }
      state.waitingForRefresh = false;
      if (this.handshakeRecovery !== state) return;
      return this.tryHandshakeRecovery(source);
    }
    // 7. Thử: chụp `id` mới nhất NGAY TRƯỚC khi nối, rồi nối lại CHÍNH đối
    //    tượng cũ — không `io()`, không đăng ký lại listener.
    if (state.timer) {
      clearTimeout(state.timer);
      state.timer = null;
    }
    state.idAtAttempt = latestCompletedId();
    state.attempted = true;
    state.granted = false;
    state.inFlight = true;
    console.info(`[SocketService] recovery attempt (source=${source})`);
    target.connect();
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
   * lại trang. `socket.connect()` trên socket đã kết nối là no-op. (Lượt 4:
   * listener nghiệp vụ nay thuộc SỔ của dịch vụ và tự theo socket mới; R10 vẫn
   * nối lại CHÍNH đối tượng — không đổi hành vi ở đây.)
   *
   * S-2 (Codex rà mã 11-12-2026): `target` do nơi gọi đưa TƯỜNG MINH — đúng
   * đối tượng đã gặp lỗi / bị cắt; hàm này không lấy `this.socket` làm đích.
   * Dấu phiên dùng để kiểm là dấu GỐC của chính đối tượng ấy (chụp ngay trước
   * `io()`, B1), không chụp mới lúc hẹn. Không có dấu gốc ⇒ không hẹn.
   *
   * P-7: hàm này huỷ hẹn R10 đang chờ (dùng chung) và nhân đôi độ trễ, nên cả ba
   * nơi gọi (`disconnect`, `connect_error`, ACK `retry`) đều đã kiểm
   * `target === this.socket` ở đầu handler / callback. Hàm vẫn không tự đọc
   * `this.socket`; hẹn giờ kiểm lại lúc nối (`mayRealtimeRetry`).
   */
  private scheduleRealtimeRetry(target: Socket) {
    const origin = this.originStamps.get(target);
    if (!origin) return;
    this.clearRealtimeRetry();
    const delay = this.realtimeRetryDelay;
    this.realtimeRetryDelay = Math.min(delay * 2, this.maxReconnectDelay);
    const timer = setTimeout(() => {
      try {
        if (!this.mayRealtimeRetry(target, origin)) return;
        target.connect();
      } finally {
        // Q-1 (Codex rà phần chênh lần 3): xoá tham chiếu dùng chung SAU phép
        // kiểm và SAU lần nối, và CHỈ khi nó còn trỏ tới CHÍNH hẹn giờ này. Trong
        // lúc callback chạy, một hẹn MỚI có thể đã thay chỗ (lỗi tạm tới ngay
        // trong lần nối ⇒ `scheduleRealtimeRetry` lại): xoá vô điều kiện là để
        // hẹn mới ấy không ai huỷ được nữa (`clearRealtimeRetry` thấy `null`).
        if (this.realtimeRetryTimer === timer) this.realtimeRetryTimer = null;
      }
    }, delay);
    this.realtimeRetryTimer = timer;
  }

  /**
   * S-2: kiểm lại NGAY TRƯỚC khi hẹn giờ R10 nối. Trượt điều nào ⇒ KHÔNG nối và
   * KHÔNG hẹn lại (vòng thử dừng; một lỗi / lần cắt tạm MỚI mới hẹn lại được).
   */
  private mayRealtimeRetry(target: Socket, origin: SessionStamp): boolean {
    // `disconnect()` đã bỏ đối tượng này (đăng xuất, unmount, bỏ cuộc), hoặc
    // một socket khác đã thay chỗ nó.
    if (this.socket !== target) return false;
    // Phiên đã đổi kể từ lúc MỞ socket (đăng nhập ở tab khác / trong tab).
    if (isStaleSessionStamp(origin)) return false;
    // Tab đã đăng xuất / đang chặn request.
    if (isApiLoggedOut()) return false;
    // Đang ở trang buộc đổi mật khẩu — cùng hàm phần tự lành dùng.
    if (onForcedPasswordChangePage()) return false;
    // Bị CỐ Ý đóng ⇒ không nối; TRỪ khi lần đóng có chủ ý mới nhất là cắt tạm
    // ĐÃ XÁC NHẬN — vòng R10 ấy giữ quyền thử (kể cả khi lần thử của nó bị từ
    // chối tạm rồi hẹn lại qua `connect_error`).
    if (this.noRecovery.has(target) && !this.realtimeRetryAllowed.has(target)) return false;
    return true;
  }

  /**
   * `target` = socket nhận `server_shutdown`; `origin` = dấu phiên GỐC của nó
   * (P-1), không phải dấu chụp lúc nhận thông báo.
   */
  private attemptReconnect(target: Socket, origin: SessionStamp) {
    if (this.shutdownReconnectTimer) {
      clearTimeout(this.shutdownReconnectTimer);
    }

    const timer = setTimeout(() => {
      try {
        // Loại hai (dựng socket MỚI cho tab) — B6 / P-1: phiên đã đổi kể từ lúc
        // MỞ socket bị máy chủ tắt (đăng xuất, đăng nhập ở tab khác — SAU thông
        // báo; trước thông báo thì handler đã bỏ) ⇒ dừng HẲN, không dựng socket
        // nào cho phiên cũ. `evenIfReplaced`: chính lần tắt ấy đã bỏ `target`
        // (`this.disconnect()`), nên ở đây chỉ hỏi phiên.
        if (!this.eventBelongsToCurrentSession(target, origin, { evenIfReplaced: true })) {
          console.warn("[SocketService] Session changed since server_shutdown — not reconnecting.");
          return;
        }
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
        this.attemptReconnect(target, origin);
      } finally {
        // Q-1 (Codex rà phần chênh lần 3): xoá tham chiếu dùng chung SAU phép
        // kiểm phiên và SAU mọi việc của lần chạy này, CHỈ khi nó còn trỏ tới
        // CHÍNH hẹn giờ này. Lần chạy cùng phiên vừa tự đặt hẹn KẾ TIẾP
        // (`attemptReconnect` ở trên): xoá vô điều kiện là để hẹn ấy không ai
        // huỷ được — handler `connect` của socket mới, `disconnect()` đều thấy
        // `null` — và vòng dựng lại chạy mãi sau khi đã nối được.
        if (this.shutdownReconnectTimer === timer) this.shutdownReconnectTimer = null;
      }
    }, this.reconnectDelay);
    this.shutdownReconnectTimer = timer;
  }

  /**
   * Q-1 (Codex rà phần chênh lần 3): `target` + `origin` là đối tượng và dấu
   * GỐC của lần khởi động (handler `connect`, sau helper). Mỗi nhịp kiểm helper
   * TRƯỚC khi gửi — khoảng giữa lúc phiên đổi (tab khác đăng nhập) và lúc
   * `SocketHandler` dọn socket cũ, nhịp của phiên cũ không gửi gì nữa. Không
   * đọc lại `this.socket` để chọn đích.
   */
  private startHeartbeat(target: Socket, origin: SessionStamp) {
    this.stopHeartbeat();
    this.pingInterval = setInterval(() => {
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      if (target.connected) {
        target.emit("ping");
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
  private startRevalidation(target: Socket, origin: SessionStamp) {
    this.stopRevalidation();

    this.revalidateInterval = setInterval(() => {
      // P-1 (Codex rà phần chênh 11-12-2026): ĐÚNG đối tượng và dấu phiên GỐC của
      // nó — Q-1 (lần 3): của lần KHỞI ĐỘNG (handler `connect`), không đọc lại
      // `this.socket` lúc chạy. Phản hồi được đối chiếu với hai thứ này.
      // Q-1: kiểm helper TRƯỚC khi gửi — phiên đã đổi (tab khác đăng nhập, React
      // chưa kịp dọn socket cũ) ⇒ không gửi `revalidate_auth` cho phiên cũ.
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      if (target.connected) {
        // P-2 / Q-3: số lần cố ý đóng của đối tượng này LÚC GỬI.
        const closesAtSend = this.deliberateCloseCount(target);
        target.emit(
          "revalidate_auth",
          (response: { valid: boolean; reason?: string }) => {
            // P-1: phản hồi của socket ĐÃ BỊ THAY, hoặc của phiên ĐÃ ĐỔI kể từ lúc
            // mở socket (đăng nhập ở tab khác, đăng xuất rồi đăng nhập lại) ⇒ bỏ
            // qua, TRƯỚC mọi tác động: không đăng xuất, không chuyển trang, không
            // ngắt, không cấp quyền R10. Thiếu dấu gốc ⇒ cũng bỏ (fail-closed).
            if (!this.eventBelongsToCurrentSession(target, origin)) return;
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

              // P-2 + Q-3 (Codex rà phần chênh lần 2): lần kết nối phát ra ACK
              // này đã bị CỐ Ý đóng sau lúc gửi (buộc đổi mật khẩu, máy chủ cắt,
              // `disconnect()`…) ⇒ hai nhánh KHÔNG phải bằng chứng rõ ràng hết
              // hiệu lực, kể cả trên CÙNG đối tượng, CÙNG phiên:
              //  - `retry` (NỚI): không ngắt, không cấp lại quyền R10, không hẹn;
              //  - `reauth` (lý do mơ hồ: "Validation error", "Auth state
              //    unavailable", lý do lạ / thiếu): không dọn đăng nhập, không kéo
              //    tab khỏi luồng mà lệnh đóng sau đã chọn (vd form đổi mật khẩu).
              // Hai nhánh là bằng chứng RÕ RÀNG của máy chủ vẫn chạy cho đúng
              // socket, đúng phiên (siết, không nới cổng nào): `force-login`
              // (phiên bị thu hồi — vẫn đăng xuất) và `password-change`.
              if (
                (action === "retry" || action === "reauth") &&
                this.deliberateCloseCount(target) !== closesAtSend
              ) {
                return;
              }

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
                // B2: lần nối lại ấy CHỈ đi qua `scheduleRealtimeRetry` — phần
                // tự lành bắt tay không thêm lần nào cho socket này.
                // S-2: cắt tạm ĐÃ XÁC NHẬN ⇒ R10 giữ quyền nối lại ĐÚNG đối
                // tượng này (ghi SAU `forbidRecovery`, vì nó xoá quyền cũ).
                // P-2: ACK đã hết hiệu lực khi có lần cố ý đóng sau lúc gửi —
                // kiểm ở trên, chung với nhánh `reauth`.
                // P-1: đích là `target` (đối tượng đã gửi), không đọc lại
                // `this.socket`.
                this.forbidRecovery(target);
                target.disconnect();
                this.realtimeRetryAllowed.add(target);
                this.scheduleRealtimeRetry(target);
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
    // B2: chủ động đóng (đăng xuất, unmount, bỏ cuộc sau số lần tối đa,
    // `server_shutdown`) ⇒ đánh dấu TRƯỚC khi ngắt và huỷ lượt hồi.
    this.forbidRecovery(this.socket);
    this.clearHandshakeRecovery();
    if (this.socket) {
      console.log("[SocketService] Disconnecting...");
      // Q-5 lần 4: dịch vụ bỏ socket này ⇒ gỡ listener nghiệp vụ khỏi nó NGAY,
      // TRƯỚC khi ngắt — không chờ React, không chờ socket mới.
      this.detachRegisteredListeners(this.socket);
      this.socket.disconnect();
      this.socket = null;
    }
  }

  getSocket() {
    return this.socket;
  }

  // -------------------------------------------------------------------------
  // Q-1 / Q-2 / Q-5 lần 4: sổ listener nghiệp vụ (façade `socket.on/off/onAny/offAny`)
  // -------------------------------------------------------------------------

  /** Đăng ký listener nghiệp vụ: vào sổ, và gắn ngay vào socket hiện tại (nếu có). */
  on(event: string, listener: RealtimeListener) {
    let registered = this.listenerRegistry.get(event);
    if (!registered) {
      registered = new Set();
      this.listenerRegistry.set(event, registered);
    }
    // Trùng ⇒ đã gắn rồi, không gắn thêm.
    if (registered.has(listener)) return;
    registered.add(listener);
    if (this.socket) this.attachListener(this.socket, event, listener);
  }

  /**
   * Gỡ listener nghiệp vụ khỏi sổ VÀ khỏi socket hiện tại. Không có `listener`
   * ⇒ gỡ MỌI listener nghiệp vụ của `event` (như `off(event)` của socket.io) —
   * nhưng không bao giờ gỡ handler NỘI BỘ của dịch vụ (`setupEventListeners`).
   */
  off(event: string, listener?: RealtimeListener) {
    const registered = this.listenerRegistry.get(event);
    if (!registered) return;
    const removed =
      listener === undefined ? [...registered] : registered.has(listener) ? [listener] : [];
    for (const item of removed) {
      registered.delete(item);
      if (this.socket) this.detachListener(this.socket, event, item);
    }
    if (registered.size === 0) this.listenerRegistry.delete(event);
  }

  /** Như `on`, cho listener của MỌI sự kiện. */
  onAny(listener: RealtimeAnyListener) {
    if (this.anyListenerRegistry.has(listener)) return;
    this.anyListenerRegistry.add(listener);
    if (this.socket) this.attachAnyListener(this.socket, listener);
  }

  /** Như `off`; không có `listener` ⇒ gỡ mọi listener `onAny` nghiệp vụ. */
  offAny(listener?: RealtimeAnyListener) {
    const removed =
      listener === undefined
        ? [...this.anyListenerRegistry]
        : this.anyListenerRegistry.has(listener)
          ? [listener]
          : [];
    for (const item of removed) {
      this.anyListenerRegistry.delete(item);
      if (this.socket) this.detachAnyListener(this.socket, item);
    }
  }

  /** Gắn MỌI mục trong sổ vào `target` — gọi đúng một lần, ngay sau `io()`. */
  private attachRegisteredListeners(target: Socket) {
    for (const [event, registered] of this.listenerRegistry) {
      for (const listener of registered) this.attachListener(target, event, listener);
    }
    for (const listener of this.anyListenerRegistry) this.attachAnyListener(target, listener);
  }

  /** Gỡ khỏi `target` MỌI bản bọc đã gắn lên nó (theo sổ gắn của chính nó). */
  private detachRegisteredListeners(target: Socket) {
    const byEvent = this.attachedListeners.get(target);
    if (byEvent) {
      for (const [event, byListener] of byEvent) {
        for (const dispatch of byListener.values()) target.off(event, dispatch);
      }
      this.attachedListeners.delete(target);
    }
    const anyAttached = this.attachedAnyListeners.get(target);
    if (anyAttached) {
      for (const dispatch of anyAttached.values()) target.offAny(dispatch);
      this.attachedAnyListeners.delete(target);
    }
  }

  private attachListener(target: Socket, event: string, listener: RealtimeListener) {
    let byEvent = this.attachedListeners.get(target);
    if (!byEvent) {
      byEvent = new Map();
      this.attachedListeners.set(target, byEvent);
    }
    let byListener = byEvent.get(event);
    if (!byListener) {
      byListener = new Map();
      byEvent.set(event, byListener);
    }
    if (byListener.has(listener)) return;
    // Dấu GỐC của đối tượng này (chụp ngay trước `io()`) — đã có trước khi gắn.
    const origin = this.originStamps.get(target);
    const deliver = listener as RealtimeDispatch;
    const dispatch: RealtimeDispatch = (...args) => {
      // Sự kiện của socket thuộc phiên CŨ / đã bị thay không tới listener nghiệp vụ.
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      deliver(...args);
    };
    byListener.set(listener, dispatch);
    target.on(event, dispatch);
  }

  private detachListener(target: Socket, event: string, listener: RealtimeListener) {
    const byListener = this.attachedListeners.get(target)?.get(event);
    const dispatch = byListener?.get(listener);
    if (!byListener || !dispatch) return;
    byListener.delete(listener);
    target.off(event, dispatch);
  }

  private attachAnyListener(target: Socket, listener: RealtimeAnyListener) {
    let anyAttached = this.attachedAnyListeners.get(target);
    if (!anyAttached) {
      anyAttached = new Map();
      this.attachedAnyListeners.set(target, anyAttached);
    }
    if (anyAttached.has(listener)) return;
    const origin = this.originStamps.get(target);
    const deliver = listener as RealtimeAnyDispatch;
    const dispatch: RealtimeAnyDispatch = (event, ...args) => {
      if (!this.eventBelongsToCurrentSession(target, origin)) return;
      deliver(event, ...args);
    };
    anyAttached.set(listener, dispatch);
    target.onAny(dispatch);
  }

  private detachAnyListener(target: Socket, listener: RealtimeAnyListener) {
    const anyAttached = this.attachedAnyListeners.get(target);
    const dispatch = anyAttached?.get(listener);
    if (!anyAttached || !dispatch) return;
    anyAttached.delete(listener);
    target.offAny(dispatch);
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
 * Façade cho component / hook: listener nghiệp vụ và `emit`.
 *
 * Q-1 / Q-2 / Q-5 (Codex rà phần chênh lần 4): `on/off/onAny/offAny` ghi vào SỔ
 * listener của `socketService`, KHÔNG gắn thẳng vào đối tượng socket lúc gọi.
 * Dịch vụ tự gắn mọi listener đã đăng ký vào MỌI socket nó dựng (đồng bộ ngay
 * sau `io()`) và tự gỡ khỏi socket nó bỏ; sự kiện của socket thuộc phiên cũ
 * không tới listener. Đăng ký một lần lúc mount là đủ — không cần biết socket
 * hiện tại là đối tượng nào, hay đã có chưa.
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
  on(event: string, handler: RealtimeListener) {
    socketService.on(event, handler);
  },
  off(event: string, handler?: RealtimeListener) {
    socketService.off(event, handler);
  },
  emit(event: string, ...args: unknown[]) {
    socketService.getSocket()?.emit(event, ...args);
  },
  // ✅ DEBUG: Add onAny for debugging all events
  onAny(handler: RealtimeAnyListener) {
    socketService.onAny(handler);
  },
  offAny(handler?: RealtimeAnyListener) {
    socketService.offAny(handler);
  },
};
