// lib/socket/session-verify-chain.ts
/**
 * Chuỗi KIỂM PHIÊN sau một lần cắt realtime tạm (gói C R15 → R30).
 *
 * Vì sao có module riêng (R29, owner 27-11-2026, Codex V1): chuỗi này là việc
 * XÁC MINH PHIÊN, không phải việc của socket. Trước đây nó sống trong
 * `SocketService`, nên `disconnect()` — kể cả lần socket tự bỏ cuộc sau số lần
 * nối lại tối đa — xoá luôn lịch kiểm và listener focus khi phiên chưa được xác
 * minh. Nay chủ sở hữu là MODULE NÀY (một chuỗi cho mỗi document / tab);
 * `SocketService` chỉ gọi `startSessionVerifyChain()` khi bị cắt tạm, và không
 * có lối nào của socket dừng được chuỗi.
 *
 * Chuỗi CHỈ kết thúc khi:
 *  - lần kiểm CỦA CHÍNH TAB NÀY trả 200 ⇒ phiên sống, xong;
 *  - phiên chết sau refresh + gửi lại ⇒ `force_login` (R18);
 *  - tab đã/đang đăng xuất (cờ chặn request do `clearClientAuthState()` bật) —
 *    hỏi ở MỌI nhịp hẹn và mọi lần focus, nên đăng xuất kết thúc chuỗi ngay ở
 *    nhịp kế tiếp (không import ngược `clearClientAuthState` → module này để
 *    tránh vòng import);
 *  - đổi phiên (R33): chuỗi và từng lượt gửi nhớ THẾ HỆ phiên
 *    (`getAuthGeneration()`) và, từ R41, kỷ nguyên đăng nhập dùng chung giữa
 *    tab (`captureSessionStamp()`); phản hồi về khi một trong hai đã đổi — vd đổi mật khẩu
 *    rồi đăng nhập lại trong cùng document — bị bỏ qua im lặng (không đăng
 *    xuất, không hẹn lại), vì nó nói về phiên CŨ;
 *  - `stopSessionVerifyChain()` được gọi tường minh.
 *
 * Giữa các tab (R29): KHÔNG tin kết quả của tab khác. Lý do (Codex V1): một
 * lần kiểm của tab A được máy chủ trả 200 TRƯỚC khi thu hồi nhưng phản hồi tới
 * muộn — "ok" ấy không nói gì về phiên SAU thu hồi. Mỗi tab tự kiểm tới kết quả
 * rõ của chính nó. Phối hợp giữa tab chỉ còn GIÃN CÁCH THỜI GIAN: mốc "lần thử
 * gần nhất" dùng chung + jitter. Mốc ấy chỉ có thể LÀM CHẬM một lần thử, không
 * bao giờ huỷ hay kết thúc chuỗi.
 *
 * ⚠️ Giới hạn (R30): giãn cách giữa tab GIẢM tải, KHÔNG bảo đảm chỉ một request
 * cho cả trình duyệt — `localStorage` không có phép đọc-rồi-ghi nguyên tử, nên
 * nhiều tab cùng đọc thấy mốc đã cũ vẫn có thể cùng gửi trong một nhịp. Storage
 * bị chặn ⇒ không phối hợp gì, mỗi tab tự làm.
 */
import axios, { type AxiosRequestConfig } from "axios";

import { api, SKIP_REPLAY_REAUTH } from "@/lib/api/client";
import { API_ENDPOINTS } from "@/lib/api/endpoints";
import { isSessionKeptAliveError } from "@/lib/api/refresh";
import {
  captureSessionStamp,
  isApiLoggedOut,
  isStaleSessionStamp,
  type SessionStamp,
  readSessionVerifyAt,
  writeSessionVerifyAt,
} from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";

/**
 * Giãn cách tối thiểu giữa hai lần THỬ (của bất kỳ tab nào) ở pha nhanh và khi
 * focus. Endpoint kiểm: `GET /api/users/me` — chạy đủ `get_current_user`
 * (blacklist, hàng session đúng jti trong DB), không nằm dưới `/auth/` nên guard
 * đăng xuất của request interceptor vẫn chặn được.
 */
export const REALTIME_VERIFY_MIN_INTERVAL_MS = 30_000;
/** Lần thử bị giãn vì mốc còn tươi được hẹn lại ở (mốc + khoảng giãn + jitter 0..chừng này). */
export const REALTIME_COALESCE_JITTER_MS = 5_000;
/** R28: hết 5 lần kiểm lại nhanh ⇒ pha THƯA: mỗi chừng này + jitter, tới khi có kết quả rõ. */
export const REALTIME_SPARSE_VERIFY_MS = 5 * 60_000;
export const REALTIME_SPARSE_VERIFY_JITTER_MS = 60_000;
/** Lần kiểm ĐẦU sau một lần cắt tạm chờ ngẫu nhiên 0..chừng này. */
export const REALTIME_VERIFY_JITTER_MS = 2_000;
/** R30: kiểm khi focus / tab hiện lại chờ ngẫu nhiên 0..chừng này (N tab không cùng bắn). */
export const REALTIME_FOCUS_VERIFY_JITTER_MS = 3_000;
/** R18: kiểm hỏng tạm (503 / 5xx / mạng) ⇒ kiểm lại sau chừng này + jitter… */
export const REALTIME_REVERIFY_DELAY_MS = 60_000;
export const REALTIME_REVERIFY_JITTER_MS = 15_000;
/** …tối đa chừng này lần nhanh, rồi sang pha thưa. KHÔNG bao giờ đăng xuất vì 503. */
export const REALTIME_REVERIFY_MAX_ATTEMPTS = 5;

export type SessionVerifyFailure = "dead" | "transient" | "stop";

/**
 * R18 (owner 27-11-2026, Codex R2) — phân loại lỗi của lần kiểm phiên.
 *
 * Yêu cầu kiểm đi qua interceptor thật, nên một 401 đầu tiên đã được xử lý ở
 * đó: interceptor refresh (POST thật, HOẶC dùng lại bằng chứng refresh thành
 * công còn tươi mà không POST — `refresh.ts`, nhánh `superseded`/`blocked`)
 * rồi gửi lại. Lỗi tới được đây vì thế mang một trong ba nghĩa:
 *  - **`dead`** — 401 KHÔNG có cờ "giữ phiên" khi tab chưa đăng xuất: refresh
 *    đã "thành công" mà lần gửi lại VẪN 401 ⇒ phiên đã chết sau lần refresh
 *    đó. Interceptor không xử lý lần hai (`_retry = true`, và yêu cầu này mang
 *    `SKIP_REPLAY_REAUTH`), nên chỗ này phải.
 *  - **`transient`** — 401 CÓ cờ giữ phiên (refresh hỏng tạm), 5xx/503/429,
 *    hoặc không có response (mạng) ⇒ kiểm lại, không đăng xuất.
 *  - **`stop`** — tab đã/đang đăng xuất (interceptor đã `force_login`, hoặc
 *    lệnh bị guard chặn), lỗi không phải của axios, hoặc 4xx khác ⇒ thôi.
 */
export function classifySessionVerifyFailure(error: unknown): SessionVerifyFailure {
  if (isApiLoggedOut()) return "stop";
  if (!axios.isAxiosError(error)) return "stop";
  const status = error.response?.status;
  if (status === undefined) return "transient";
  if (status === 401) return isSessionKeptAliveError(error) ? "transient" : "dead";
  if (status >= 500 || status === 429) return "transient";
  return "stop";
}

/** R18: phiên chết thật ⇒ cùng đích với mọi lối phiên-chết khác (`performSessionExpiredLogout`). */
function forceLoginAfterDeadVerify() {
  if (typeof window === "undefined") return;
  clearClientAuthState();
  window.location.href = buildLoginRedirect(
    window.location.pathname + window.location.search,
    { forceLogin: true, reason: "session_expired" },
  );
}

const jitter = (maxMs: number) => Math.floor(Math.random() * maxMs);

class SessionVerifyChain {
  private timer: ReturnType<typeof setTimeout> | null = null;
  private focusTimer: ReturnType<typeof setTimeout> | null = null;
  private active = false;
  /** Số lần kiểm lại NHANH đã hẹn trong chuỗi (≤ `REALTIME_REVERIFY_MAX_ATTEMPTS`). */
  private reverifyAttempts = 0;
  private phase: "quick" | "sparse" = "quick";
  private focusListening = false;
  /**
   * R33: thế hệ phiên (`getAuthGeneration()`) lúc chuỗi bắt đầu. Chuỗi chỉ
   * phục vụ ĐÚNG phiên đó; đổi phiên (dọn auth / đăng nhập mới) ⇒ chuỗi cũ
   * không còn quyền quyết gì.
   */
  private stamp: SessionStamp = { generation: 0, epoch: { known: false } };
  /** Định danh lượt gửi đang treo (`null` = không có) — thay cờ boolean `inFlight`. */
  private inFlightAttempt: number | null = null;
  private attemptSeq = 0;
  /**
   * R34: lúc TAB NÀY gửi lần kiểm gần nhất — trần tần suất trong bộ nhớ (≤ 1 lần
   * / `REALTIME_VERIFY_MIN_INTERVAL_MS`), giữ được cả khi `localStorage` bị
   * chặn. Cố ý KHÔNG xoá ở `stop()`: trần là của tab, không phải của chuỗi.
   */
  private lastSentAt: number | null = null;

  /**
   * Gọi ở mỗi lần cắt tạm. Chuỗi đang chạy cho CÙNG phiên thì KHÔNG đụng (R26):
   * không huỷ lịch, không đặt lại ngân sách. Chuỗi còn sót của phiên TRƯỚC
   * (R33) thì bỏ và bắt đầu chuỗi mới cho phiên hiện tại. Lần đầu sau jitter.
   */
  start() {
    if (this.active && !isStaleSessionStamp(this.stamp)) return;
    if (this.active) this.stop();
    this.active = true;
    this.stamp = captureSessionStamp();
    this.reverifyAttempts = 0;
    this.phase = "quick";
    this.schedule(jitter(REALTIME_VERIFY_JITTER_MS));
  }

  /** Kết thúc chuỗi — CHỈ khi có kết quả rõ, khi tab đã đăng xuất, đổi phiên, hoặc gọi tường minh. */
  stop() {
    if (this.timer) clearTimeout(this.timer);
    if (this.focusTimer) clearTimeout(this.focusTimer);
    this.timer = null;
    this.focusTimer = null;
    this.active = false;
    this.reverifyAttempts = 0;
    this.phase = "quick";
    // Lượt đang treo (nếu có) mất quyền: phản hồi của nó sẽ bị bỏ qua.
    this.inFlightAttempt = null;
    this.setFocusListening(false);
  }

  /**
   * Dừng TƯỜNG MINH (đăng xuất có chủ đích, test): như `stop()` và xoá luôn
   * trần tần suất của tab — phiên sau bắt đầu sạch.
   */
  reset() {
    this.stop();
    this.lastSentAt = null;
  }

  /** R33: chuỗi này còn là của phiên hiện tại không? */
  private sameSession(): boolean {
    // R41 / Codex Z1: thế hệ của TAB và kỷ nguyên đăng nhập DÙNG CHUNG — tab
    // khác đăng nhập (cookie mới) cũng làm chuỗi này hết quyền.
    return this.active && !isStaleSessionStamp(this.stamp);
  }

  private schedule(delay: number) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.run("scheduled");
    }, delay);
  }

  /**
   * R28 + R30: ở pha thưa, kiểm thêm mỗi khi tab được focus / hiện lại, sau
   * jitter 0..3 s. Chạy bằng timer RIÊNG nên không bao giờ thay lịch thưa đang
   * hẹn; đang có một lượt focus chờ thì bỏ qua sự kiện mới.
   */
  private readonly onFocus = () => {
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    if (isApiLoggedOut()) {
      this.stop();
      return;
    }
    if (this.focusTimer) return;
    this.focusTimer = setTimeout(() => {
      this.focusTimer = null;
      void this.run("focus");
    }, jitter(REALTIME_FOCUS_VERIFY_JITTER_MS));
  };

  private setFocusListening(on: boolean) {
    if (typeof window === "undefined" || on === this.focusListening) return;
    this.focusListening = on;
    if (on) {
      window.addEventListener("focus", this.onFocus);
      document.addEventListener("visibilitychange", this.onFocus);
    } else {
      window.removeEventListener("focus", this.onFocus);
      document.removeEventListener("visibilitychange", this.onFocus);
    }
  }

  /**
   * Một lượt.
   * - Tab đã đăng xuất ⇒ kết thúc chuỗi.
   * - Một tab (có thể chính tab này) vừa THỬ trong khoảng giãn ⇒ không gửi;
   *   lượt theo lịch hẹn lại ở (mốc + khoảng giãn + jitter); lượt focus thì
   *   thôi (lịch đang hẹn vẫn còn). KHÔNG bao giờ kết thúc chuỗi vì mốc.
   * - Gửi: 200 ⇒ xong. Chết sau refresh + gửi lại ⇒ `force_login`. Hỏng tạm ⇒
   *   lượt sau theo pha. Không bao giờ đăng xuất vì 503.
   */
  private async run(trigger: "scheduled" | "focus"): Promise<void> {
    if (!this.active) return;
    if (isApiLoggedOut() || !this.sameSession()) {
      this.stop();
      return;
    }
    if (this.inFlightAttempt !== null) return;

    const now = Date.now();

    // R34: trần tần suất TRONG TAB, không phụ thuộc storage. Cùng cách xử lý
    // với mốc dùng chung: lượt theo lịch thì hẹn lại, lượt focus thì thôi.
    // Hiệu âm (đồng hồ lùi) ⇒ không tin, như với mốc dùng chung.
    const sinceLastSent = this.lastSentAt === null ? null : now - this.lastSentAt;
    if (
      sinceLastSent !== null &&
      sinceLastSent >= 0 &&
      sinceLastSent < REALTIME_VERIFY_MIN_INTERVAL_MS
    ) {
      if (trigger === "scheduled") {
        this.schedule(
          REALTIME_VERIFY_MIN_INTERVAL_MS - sinceLastSent + jitter(REALTIME_COALESCE_JITTER_MS),
        );
      }
      return;
    }

    const last = readSessionVerifyAt();
    if (last !== null) {
      const spacingMs =
        trigger === "scheduled" && this.phase === "sparse"
          ? REALTIME_SPARSE_VERIFY_MS
          : REALTIME_VERIFY_MIN_INTERVAL_MS;
      const elapsed = now - last;
      // `elapsed < 0` = mốc ở tương lai (lệch đồng hồ) ⇒ không tin, kiểm luôn.
      if (elapsed >= 0 && elapsed < spacingMs) {
        if (trigger === "scheduled") {
          this.schedule(last + spacingMs - now + jitter(REALTIME_COALESCE_JITTER_MS));
        }
        return;
      }
    }

    writeSessionVerifyAt(now);
    this.lastSentAt = now;
    const attempt = ++this.attemptSeq;
    const sentStamp = this.stamp;
    this.inFlightAttempt = attempt;

    let failed = false;
    let failure: unknown;
    try {
      // Yêu cầu này tự quyết khi lần gửi lại vẫn 401 (R18 ⇒ `force_login`),
      // nên báo interceptor đừng đi lối reauth chung (R27).
      await api.get(API_ENDPOINTS.USERS.ME, { [SKIP_REPLAY_REAUTH]: true } as AxiosRequestConfig);
    } catch (error) {
      failed = true;
      failure = error;
    }

    // 🔴 R33: phản hồi về sau một lần đổi phiên (thế hệ đã khác), hoặc lượt
    // này đã bị bỏ (chuỗi dừng / bắt đầu lại) ⇒ KHÔNG quyết gì: không đăng
    // xuất, không hẹn lại. Một 401 của phiên CŨ không được đá phiên MỚI.
    // R41 / Codex Z1: "đổi phiên" gồm cả tab KHÁC đăng nhập (kỷ nguyên đổi) —
    // phiên mới được nhận im lặng: chuỗi cũ dừng, request kế tiếp chạy bằng
    // cookie mới.
    if (this.inFlightAttempt !== attempt || isStaleSessionStamp(sentStamp)) {
      if (this.inFlightAttempt === attempt) this.stop();
      return;
    }
    this.inFlightAttempt = null;

    if (!failed) {
      this.stop();
      return;
    }
    const verdict = classifySessionVerifyFailure(failure);
    if (verdict === "dead") {
      this.stop();
      forceLoginAfterDeadVerify();
      return;
    }
    if (verdict === "stop") {
      this.stop();
      return;
    }
    this.scheduleNextAfterTransient();
  }

  /** Pha nhanh: 60 s + jitter, tối đa 5 lần (R18). Hết ⇒ pha thưa 5 phút + jitter, cộng kiểm khi focus (R28). */
  private scheduleNextAfterTransient() {
    if (this.phase === "quick" && this.reverifyAttempts < REALTIME_REVERIFY_MAX_ATTEMPTS) {
      this.reverifyAttempts++;
      this.schedule(REALTIME_REVERIFY_DELAY_MS + jitter(REALTIME_REVERIFY_JITTER_MS));
      return;
    }
    this.phase = "sparse";
    this.setFocusListening(true);
    this.schedule(REALTIME_SPARSE_VERIFY_MS + jitter(REALTIME_SPARSE_VERIFY_JITTER_MS));
  }
}

/** MỘT chuỗi cho mỗi document (tab). */
const chain = new SessionVerifyChain();

/** Bắt đầu chuỗi kiểm cho một lần cắt tạm (no-op nếu chuỗi đang chạy). */
export function startSessionVerifyChain(): void {
  chain.start();
}

/** Dừng chuỗi tường minh (đăng xuất có chủ đích, test). Socket KHÔNG gọi hàm này. */
export function stopSessionVerifyChain(): void {
  chain.reset();
}
