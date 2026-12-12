// src/lib/api/session-flags.ts
/**
 * Cờ phiên ở mức cửa sổ — tách khỏi `client.ts` để KHÔNG ai phải kéo cả axios
 * client về chỉ vì cần đọc một boolean.
 *
 * `refresh.ts` bị cấm import `client.ts` (xem chú thích contract ở đầu
 * `refresh.ts`): chúng phụ thuộc ngược lại, và một vòng import ở đúng đường
 * làm-mới-phiên là loại lỗi chỉ lộ ra khi build production. Tệp này là chỗ
 * trung lập cho những cờ mà cả hai phía đều cần.
 *
 * Cờ nằm trên `window` chứ không phải biến module: Turbopack HMR nạp lại
 * module trong lúc dev sẽ dựng một biến mới và làm mất trạng thái, còn
 * `window` thì sống qua mọi lần nạp lại.
 */

const LOGGED_OUT_KEY = "__qlts_logged_out";

/**
 * Người dùng đã chủ động thoát (hoặc phiên vừa bị kết luận là chết) ⇒ chặn mọi
 * request tiếp theo, kể cả những request đang xếp hàng chờ refresh.
 */
export function isApiLoggedOut(): boolean {
  return (
    typeof window !== "undefined" &&
    !!(window as unknown as Record<string, unknown>)[LOGGED_OUT_KEY]
  );
}

export function setApiLoggedOut(value: boolean) {
  if (typeof window !== "undefined") {
    (window as unknown as Record<string, unknown>)[LOGGED_OUT_KEY] = value;
  }
}

// ---------------------------------------------------------------------------
// THẾ HỆ phiên (gói C R33, owner 27-11-2026, Codex X2)
// ---------------------------------------------------------------------------

const AUTH_GENERATION_KEY = "__qlts_auth_generation";

/**
 * Số thế hệ phiên của tab này — tăng đơn điệu, MỘT nguồn.
 *
 * Vì sao cờ boolean ở trên không đủ: cờ chỉ nói "hiện đang chặn hay không".
 * Luồng đổi mật khẩu dọn auth rồi `router.push("/login")` (cùng document), đăng
 * nhập mới tắt cờ — và một phản hồi của PHIÊN CŨ (vd lượt kiểm phiên, lần gửi
 * lại sau refresh) tới muộn sau đó sẽ được xử lý như của phiên MỚI ⇒ đá phiên
 * vừa đăng nhập. Mỗi việc đang chờ nhớ thế hệ lúc gửi; tới khi phản hồi về mà
 * thế hệ đã đổi ⇒ bỏ qua im lặng.
 *
 * Tăng ở BA chỗ: `clearClientAuthState()` (mọi lối dọn phiên),
 * `markAuthenticatedSession()` (mọi lối đăng nhập thành công) và listener kỷ
 * nguyên đăng nhập (`lib/auth/login-epoch-listener.ts`, tab khác đăng nhập).
 * Nằm trên `window` như cờ chặn để sống qua HMR.
 */
export function getAuthGeneration(): number {
  if (typeof window === "undefined") return 0;
  const value = (window as unknown as Record<string, unknown>)[AUTH_GENERATION_KEY];
  return typeof value === "number" ? value : 0;
}

export function bumpAuthGeneration(): number {
  const next = getAuthGeneration() + 1;
  if (typeof window !== "undefined") {
    (window as unknown as Record<string, unknown>)[AUTH_GENERATION_KEY] = next;
    notifyAuthGenerationListeners();
  }
  return next;
}

const AUTH_GENERATION_LISTENERS_KEY = "__qlts_auth_generation_listeners";

/**
 * Người nghe "thế hệ phiên đổi" — trên `window` như chính con số (sống qua HMR:
 * một bản module nạp lại vẫn báo cho người nghe đã đăng ký với bản cũ).
 */
function authGenerationListeners(): Set<() => void> | null {
  if (typeof window === "undefined") return null;
  const store = window as unknown as Record<string, unknown>;
  const existing = store[AUTH_GENERATION_LISTENERS_KEY];
  if (existing instanceof Set) return existing as Set<() => void>;
  const created = new Set<() => void>();
  store[AUTH_GENERATION_LISTENERS_KEY] = created;
  return created;
}

/**
 * Báo SAU khi đã ghi số mới (người nghe đọc `getAuthGeneration()` thấy số mới).
 * Người nghe ném lỗi KHÔNG được chặn người gọi: `clearClientAuthState` dọn store
 * SAU bước sang thế hệ — một người nghe hỏng mà làm nó dừng giữa chừng là để
 * phiên vừa thu hồi còn nằm trong store.
 */
function notifyAuthGenerationListeners(): void {
  const listeners = authGenerationListeners();
  if (!listeners) return;
  for (const listener of [...listeners]) {
    try {
      listener();
    } catch (error) {
      console.error("[session-flags] auth generation listener failed", error);
    }
  }
}

/**
 * Q-4 (Codex rà phần chênh lần 3, 12-12-2026): theo dõi thế hệ phiên — dạng
 * `subscribe` của `useSyncExternalStore` (`getAuthGeneration` là `getSnapshot`).
 * `SocketHandler` dùng nó để dựng socket MỚI khi phiên đổi mà `isAuthenticated`
 * không đổi (tab khác đăng nhập CÙNG người dùng). Trả hàm gỡ.
 */
export function subscribeAuthGeneration(listener: () => void): () => void {
  const listeners = authGenerationListeners();
  if (!listeners) return () => undefined;
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const SESSION_OPENED_GENERATION_KEY = "__qlts_session_opened_generation";

/**
 * Gói socket việc 1 lượt 4 (T2 — owner 12-12-2026): thế hệ mà lần đăng nhập GẦN NHẤT trong CHÍNH tab này mở ra
 * (`markAuthenticatedSession`); `0` = tab chưa mở phiên nào kể từ khi tải trang.
 *
 * Vì sao cần riêng: thế hệ của tab tăng ở BA chỗ — dọn phiên, đăng nhập, và listener kỷ nguyên (sự kiện `storage` của
 * tab khác, kể cả khi kỷ nguyên không đổi người — vd sự kiện của CHÍNH kỷ nguyên tab đã đọc, tới muộn). "Thế hệ đổi" vì
 * thế không chứng minh tab đã mở phiên mới. Số này thì chỉ tăng khi tab THẬT SỰ mở phiên: `lib/auth/delayed-force-login.ts`
 * dùng nó (luật 1) để phân biệt "phiên trong tab đã mở lại sau lúc chụp dấu" với "thế hệ chỉ bị đẩy lên". Nằm trên
 * `window` như các cờ khác (sống qua HMR).
 */
export function getSessionOpenedGeneration(): number {
  if (typeof window === "undefined") return 0;
  const value = (window as unknown as Record<string, unknown>)[SESSION_OPENED_GENERATION_KEY];
  return typeof value === "number" ? value : 0;
}

/**
 * Đăng nhập thành công (mật khẩu hoặc MFA): mở lại request VÀ sang thế hệ mới
 * — mọi phản hồi còn treo của phiên trước từ đây bị bỏ qua.
 *
 * R41: hàm này KHÔNG còn ghi kỷ nguyên đăng nhập. Kỷ nguyên chỉ được ghi ở
 * bước `commit` của khoá đăng nhập (`refresh-coordination/login-hold.ts`),
 * TRONG mutex của nhật ký và chỉ khi khoá còn là của lần đăng nhập này — ghi ở
 * đây (ngoài mutex) là đúng lỗi Codex Z2: callback của lần đăng nhập TRƯỚC về
 * muộn ghi đè kỷ nguyên của lần đăng nhập SAU.
 *
 * Lượt 4 (T2): ghi lại thế hệ vừa mở (`getSessionOpenedGeneration`) — TRƯỚC khi tắt cờ chặn.
 */
export function markAuthenticatedSession(): void {
  const generation = bumpAuthGeneration();
  if (typeof window !== "undefined") {
    (window as unknown as Record<string, unknown>)[SESSION_OPENED_GENERATION_KEY] = generation;
  }
  setApiLoggedOut(false);
}

// ---------------------------------------------------------------------------
// "Kỷ nguyên đăng nhập" DÙNG CHUNG giữa tab (gói C R38)
// ---------------------------------------------------------------------------

export const LOGIN_EPOCH_KEY = "qlts_login_epoch";

/**
 * Mã ngẫu nhiên đổi ở MỖI lần đăng nhập thành công, ở BẤT KỲ tab nào — để
 * nhật ký refresh dùng chung (`refresh-coordination/`) phân biệt kết quả của
 * phiên trước với phiên hiện tại.
 *
 * Vì sao KHÔNG dùng `getAuthGeneration()` ở trên: số đó là của TỪNG tab (nằm
 * trên `window`), tab A đếm tới 7 thì tab B có thể mới ở 2 — so chúng trong một
 * bản ghi dùng chung là vô nghĩa. Cookie phiên thì dùng chung nhưng `csrf_token`
 * đổi ở cả đăng nhập LẪN refresh, nên tự nó không cho biết "đổi vì đăng nhập
 * mới" hay "đổi vì một tab vừa rotate". Kỷ nguyên này chỉ đổi khi ĐĂNG NHẬP, và
 * nằm ở `localStorage` nên mọi tab cùng đọc một giá trị.
 *
 * Giá trị lưu: JSON `{"e": <mã kỷ nguyên>, "u": <id người dùng của lần đăng
 * nhập đó>}` — `u` để mọi tab so danh tính với lần đăng nhập MỚI NHẤT (R42).
 *
 * 🔴 R41 / Codex Z2 — đọc có BA trạng thái, không phải hai:
 *  - `{ known: true, epoch }` — đọc được (kể cả `epoch: null` = chưa từng có
 *    HOẶC đã mất — R48: không bao giờ là bằng chứng "phiên khác");
 *  - `{ known: false }` — KHÔNG BIẾT: `getItem` ném (storage bị chặn), không
 *    có `window`, hoặc giá trị rác.
 * Bản trước gộp "không biết" vào `null`, nên một bản ghi `ambiguous` mang kỷ
 * nguyên E bị coi là "của phiên khác" (E ≠ null) và lệnh cấm bị bỏ. Quy tắc
 * chung nay: KHÔNG BIẾT ⇒ coi như CÙNG kỷ nguyên (giữ lệnh cấm, giữ bằng
 * chứng, không coi request là cũ) — xem `epochProvesOtherSession`.
 */
export type LoginEpochRead =
  | { known: true; epoch: string | null; userId: number | null }
  | { known: false };

export function parseLoginEpoch(raw: string | null): LoginEpochRead {
  if (raw === null) return { known: true, epoch: null, userId: null };
  try {
    const value = JSON.parse(raw) as { e?: unknown; u?: unknown } | null;
    if (value && typeof value.e === "string" && value.e.length > 0) {
      const userId =
        typeof value.u === "number" && Number.isFinite(value.u) ? value.u : null;
      return { known: true, epoch: value.e, userId };
    }
  } catch {
    // rơi xuống "không biết"
  }
  return { known: false };
}

export function readLoginEpochState(): LoginEpochRead {
  if (typeof window === "undefined") return { known: false };
  let raw: string | null;
  try {
    raw = window.localStorage.getItem(LOGIN_EPOCH_KEY);
  } catch {
    return { known: false };
  }
  return parseLoginEpoch(raw);
}

/** Mã kỷ nguyên hiện tại; `null` khi chưa có HOẶC không biết (chỉ để hiển thị / test). */
export function readLoginEpoch(): string | null {
  const state = readLoginEpochState();
  return state.known ? state.epoch : null;
}

/**
 * Ghi kỷ nguyên MỚI cho một lần đăng nhập vừa xong. Trả mã đã ghi, hoặc `null`
 * khi storage bị chặn (khi đó mọi tab đọc ra "không biết").
 *
 * 🔴 Chỉ `refresh-coordination/login-hold.ts` (bước `commit`, trong mutex) và
 * nhánh "không có kho nhật ký" của `lib/auth/login-exchange.ts` được gọi hàm
 * này. Xem quy tắc thứ tự ở `login-hold.ts`.
 */
export function writeNewLoginEpoch(userId: number | null): string | null {
  if (typeof window === "undefined") return null;
  const c = globalThis.crypto;
  const id =
    c && typeof c.randomUUID === "function"
      ? c.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  try {
    window.localStorage.setItem(LOGIN_EPOCH_KEY, JSON.stringify({ e: id, u: userId }));
    return id;
  } catch {
    return null;
  }
}

/**
 * Bản ghi / việc mang kỷ nguyên `recordEpoch` có CHẮC CHẮN thuộc một phiên
 * đăng nhập khác phiên hiện tại không? MỘT nguồn cho mọi chỗ so kỷ nguyên.
 *
 *  - `undefined` (bản ghi do mã cũ viết, hoặc viết lúc kỷ nguyên "không biết")
 *    ⇒ `false`: áp cho MỌI kỷ nguyên — hướng chặt nhất;
 *  - hiện tại KHÔNG BIẾT ⇒ `false` (Z2: fail-closed, giữ lệnh cấm);
 *  - 🔴 hiện tại KHÔNG CÓ kỷ nguyên (`epoch: null`) ⇒ `false` (R48, Codex Q2 +
 *    F5). `null` có hai nghĩa không phân biệt được: "chưa từng đăng nhập" và
 *    "kỷ nguyên đã MẤT" (`localStorage.clear()`, key bị xoá, người dùng dọn dữ
 *    liệu trang). Mất dữ liệu KHÔNG phải bằng chứng đã có lần đăng nhập khác —
 *    cookie có thể vẫn y nguyên. Chỉ một kỷ nguyên MỚI do một lần đăng nhập đã
 *    xong ghi ra (`writeNewLoginEpoch`, giá trị khác) mới là bằng chứng;
 *  - còn lại: khác nhau ⇒ `true` (kể cả bản ghi `null` — đóng dấu lúc chưa có
 *    kỷ nguyên — mà nay đã có: một lần đăng nhập đã ghi nó).
 */
export function epochProvesOtherSession(
  recordEpoch: string | null | undefined,
  current: LoginEpochRead,
): boolean {
  if (recordEpoch === undefined) return false;
  if (!current.known) return false;
  if (current.epoch === null) return false;
  return recordEpoch !== current.epoch;
}

/**
 * R41 / Codex Z1 — dấu phiên lúc GỬI: thế hệ của TAB (R33) + kỷ nguyên đăng
 * nhập DÙNG CHUNG giữa tab (R38). Thế hệ một mình không đủ: tab B đăng nhập
 * (cookie mới, kỷ nguyên mới) không làm đổi thế hệ của tab A, nên 401 cũ của A
 * vẫn "khớp" và đá phiên mới.
 */
export interface SessionStamp {
  generation: number;
  epoch: LoginEpochRead;
}

export function captureSessionStamp(): SessionStamp {
  return { generation: getAuthGeneration(), epoch: readLoginEpochState() };
}

/**
 * Vế KỶ NGUYÊN của phép so dấu, dạng thuần (kỷ nguyên hiện tại do người gọi đưa vào): kỷ nguyên đăng nhập dùng chung
 * có CHỨNG MINH đã có một lần đăng nhập khác sau lúc chụp dấu không. Dấu chụp lúc "không biết" kỷ nguyên ⇒ `false`
 * (không có gì để so) — các quy tắc còn lại thuộc `epochProvesOtherSession`.
 *
 * Gói socket việc 1 lượt 2 (12-12-2026): xuất riêng để `lib/auth/delayed-force-login.ts` tách được "có lần đăng nhập
 * khác" khỏi "thế hệ của tab đổi" mà KHÔNG chép lại phép so kỷ nguyên. `isStaleSessionStamp` dưới đây gọi đúng hàm này.
 */
export function stampEpochProvesOtherSession(stamp: SessionStamp, current: LoginEpochRead): boolean {
  return stamp.epoch.known && epochProvesOtherSession(stamp.epoch.epoch, current);
}

/** Việc mang dấu này còn thuộc phiên hiện tại không? Không biết kỷ nguyên ⇒ chỉ so thế hệ. */
export function isStaleSessionStamp(stamp: SessionStamp): boolean {
  if (stamp.generation !== getAuthGeneration()) return true;
  return stampEpochProvesOtherSession(stamp, readLoginEpochState());
}

// ---------------------------------------------------------------------------
// Throttle của hook proactive
// ---------------------------------------------------------------------------

const THROTTLE_KEY = "qlts_last_refresh_at";

/**
 * ⚖️ **Throttle fail-OPEN — NGƯỢC chiều với nhật ký refresh.**
 *
 * Nhật ký (`refresh-coordination/`) fail-closed vì nó là hàng rào chống hai tab
 * cùng POST. Throttle thì chỉ là **tối ưu** để đỡ POST thừa; cho nó fail-closed
 * nghĩa là một trình duyệt chặn `localStorage` (private mode, cookie/site-data
 * bị tắt) sẽ **không bao giờ** được refresh chủ động — đúng triệu chứng mà cả
 * kế hoạch này sinh ra để chữa. Hàng rào thật vẫn là nhật ký, và nó có đường
 * fail-closed riêng.
 *
 * 🔴 Cả hai chiều đều phải bọc `try/catch`. `getItem` cũng ném được
 * (`SecurityError` khi storage bị chặn), và vì hook gọi `maybeRefresh()` bằng
 * `void`, một lần ném ở đó thành **unhandled rejection** — hook chết trước cả
 * khi kịp gọi refresh, im lặng.
 */
export function readThrottleAt(): number | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(THROTTLE_KEY);
    if (raw === null) return null;
    const value = Number(raw);
    // Rác/NaN ⇒ coi như chưa từng refresh (được phép refresh).
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}

/**
 * Ghi mốc throttle.
 *
 * 🔑 Chỉ HAI nơi được gọi hàm này, cả hai đều SAU khi đã có token mới thật:
 *  - `refresh.ts`, **sau khi POST đã chứng minh thành công**;
 *  - `lib/auth/login-exchange.ts`, sau khi đăng nhập đã mở phiên và danh tính
 *    `/users/me` đã khớp (gói socket sau đăng nhập, 11-12-2026).
 * Mốc này biểu diễn "lần cấp token mới THÀNH CÔNG gần nhất", không phải "lần
 * thử gần nhất" — hook chỉ ĐỌC. Nó cũng KHÔNG phải tín hiệu cho socket tự lành
 * (`refresh-completion.ts` lo việc ấy).
 *
 * Bản trước để hook tự ghi ngay trước `await` nhằm thu hẹp cửa sổ đua cross-tab.
 * Cửa sổ đó nay thuộc nhật ký dùng chung, nên ghi sớm chỉ còn để lại một tác
 * dụng phụ: một lần thử HỎNG cũng đặt mốc và hoãn mọi tab 12 phút vì một lần
 * refresh chưa từng thành công.
 */
export function writeThrottleAt(at: number): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(THROTTLE_KEY, String(at));
  } catch {
    // Quota/private mode ⇒ mất throttle, KHÔNG chặn refresh. Xem chú thích trên.
  }
}

/** Xoá mốc — dùng ở các lối thoát phiên để lần sau không bị throttle oan. */
export function clearThrottleAt(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(THROTTLE_KEY);
  } catch {
    // ignore
  }
}


// ---------------------------------------------------------------------------
// Mốc "lần thử kiểm phiên gần nhất" sau cắt realtime tạm (gói C R22 → R30)
// ---------------------------------------------------------------------------

const SESSION_VERIFY_KEY = "qlts_session_verify_at";

/**
 * Lúc MỘT TAB BẤT KỲ của trình duyệt này BẮT ĐẦU lần thử kiểm phiên gần nhất.
 *
 * R29 (owner 27-11-2026, Codex V1): CHỈ thời điểm, KHÔNG có kết quả. Tab khác
 * dùng mốc này để GIÃN lần thử của mình (giảm tải), không bao giờ để dừng chuỗi
 * — "ok" của tab khác có thể đến từ một lần kiểm bắt đầu TRƯỚC thu hồi.
 *
 * Cùng khuôn chia sẻ giữa tab với `qlts_last_refresh_at` ở trên. Fail-OPEN:
 * storage bị chặn / rác ⇒ `null` ⇒ không phối hợp, mỗi tab tự kiểm. Sống qua
 * `disconnect()` và tải lại trang. Không nguyên tử giữa tab (xem
 * `lib/socket/session-verify-chain.ts`).
 */
export function readSessionVerifyAt(): number | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(SESSION_VERIFY_KEY);
    if (raw === null) return null;
    const value = Number(raw);
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}

export function writeSessionVerifyAt(at: number): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(SESSION_VERIFY_KEY, String(at));
  } catch {
    // Storage bị chặn ⇒ mất phối hợp giữa tab, KHÔNG chặn việc kiểm.
  }
}
