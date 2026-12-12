// src/lib/auth/delayed-force-login.ts
/**
 * Đăng xuất một phiên ĐÃ CHẾT rồi rời trang SAU một quãng trễ — MỘT nguồn cho ba chỗ (gói socket, việc 1 lượt 2, owner
 * chốt 12-12-2026):
 *  - `components/layouts/SocketHandler.tsx` (`logoutRevokedSession`): `force_logout_*` trễ 1,5 s, `user_deactivated` trễ 3 s;
 *  - hai màn hình "Bảo mật tài khoản" (Cài đặt › Bảo mật, Lịch sử đăng nhập) ở nhánh `relogin`, trễ 2 s — qua
 *    `startSecureAccountRelogin` (`lib/auth/secure-account-outcome.ts`).
 *
 * Quãng trễ để người dùng kịp đọc thông báo. Trong quãng ấy có thể đã có một lần đăng nhập mới (phiên B) — cookie lúc rời
 * trang có thể là của B. Vì vậy lúc hẹn giờ chạy phải quyết lại (`decideDelayedForceLogin`), không điều hướng mù.
 *
 * 🔴 Lượt 5 (owner chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): hẹn giờ KHÔNG còn lối nào tự xoá cookie. Mọi lần
 * rời trang — kể cả lối "tab khác đã đăng nhập" (trước tải `/`) và lối "khoá đăng nhập chưa rõ kết cục" (trước tải `/`) —
 * là tải TOÀN trang tới MỘT route được bảo vệ có gọi `/users/me` ở phía máy chủ (`SESSION_CHECK_PATH`,
 * `lib/auth/session-check-path.ts`), KỂ CẢ khi access token còn hạn. Owner: "lệnh thu hồi của A dù đến muộn cũng không
 * còn quyền tự xoá cookie đang thuộc B". Máy chủ quyết: cookie còn hiệu lực ⇒ trang dựng, phiên được giữ; cookie đã thu
 * hồi ⇒ 401 ⇒ `/session-refresh` ⇒ refresh 401 ⇒ lối xoá cookie hiện có; lỗi mạng / 5xx ⇒ màn lỗi có nút thử lại.
 *
 * Khoảng đua CÒN LẠI (ghi nhận, chưa có số đo; không nằm ở tệp này): từ lúc trang `/session-refresh` nhận kết quả terminal
 * của refresh (401) tới lúc phản hồi của `GET /login?force_login=true` (Set-Cookie xoá) về trình duyệt — gồm: phản hồi
 * refresh về, ghi nhật ký + nhả mutex, `location.replace`, request tới proxy, phản hồi xoá cookie. Một lần đăng nhập B
 * nhận cookie trong đúng quãng ấy sẽ bị phản hồi xoá cookie kia xoá theo.
 *
 * Lịch sử các luật (giữ để đọc lại lý do):
 *  - Lượt 3 A: người gọi có dấu phiên lúc GỬI (`sentStamp`) ⇒ quyết bằng CÙNG các luật với dấu ấy TRƯỚC khi dọn.
 *  - Lượt 3 B: lúc rời trang đang có lần đăng nhập giữ khoá ⇒ hoãn (luật 4). Lượt 5 GIỮ: rời trang lúc lần đăng nhập đang dở
 *    là đưa tab vào chuỗi kiểm phiên đúng lúc cookie có thể đổi — hoãn thu hẹp khoảng đua ở trên.
 *  - Lượt 4 T1 + lượt 4b K1 (khoá HẾT HẠN chưa rõ kết cục / đã thấy khoá rồi mất dấu ⇒ tải `/` thay vì `force_login`): BỎ ở
 *    lượt 5 — mọi lối rời trang nay là cùng một đích không xoá cookie, nên "chưa rõ" không còn đổi việc phải làm.
 *  - Lượt 4 T2: hẹn giờ giữ ĐÚNG kỷ nguyên đã kiểm (một lần đọc); "thế hệ đổi ⇒ thôi" chỉ áp khi một lần dọn MỚI HƠN đã đặt
 *    hẹn giờ tiếp quản (`takeoverGeneration`).
 *  - Lượt 4 T4: màn hình bị hẹn giờ của socket tiếp quản ⇒ đẩy lùi lúc rời trang tới ≥ 2 s sau lúc câu báo của màn hình
 *    xuất hiện (`leaveNotBefore`). Lượt 5 (SỬA a): mốc này áp cho MỌI lối rời trang của hẹn giờ, không chỉ lối cuối (một
 *    cổng — `decideWhenDue`); và (T4) trang còn chờ phản hồi "Bảo mật tài khoản" của CHÍNH phiên vừa dọn ⇒ chưa rời trang,
 *    có trần `SECURE_ACCOUNT_PENDING_CAP_MS`.
 *
 * CHỈ dùng khi phiên đã chết THẬT (backend chủ động thu hồi).
 */
import {
  captureSessionStamp,
  getAuthGeneration,
  getSessionOpenedGeneration,
  isApiLoggedOut,
  stampEpochProvesOtherSession,
  type SessionStamp,
} from "@/lib/api/session-flags";
import { LOGIN_HOLD_TTL_MS, probeLoginHold } from "@/lib/api/refresh-coordination/login-hold";
import { selectJournalStore } from "@/lib/api/refresh-coordination/storage";
import type { JournalStore } from "@/lib/api/refresh-coordination/types";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { hasPendingSecureAccountRequestOf } from "@/lib/auth/secure-account-in-flight";
import { SESSION_CHECK_PATH } from "@/lib/auth/session-check-path";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";

/**
 * Việc phải làm lúc quyết.
 *  - `check_session`: phiên của dấu đã đóng, không ai thay ⇒ (hết các cổng chờ) tải route kiểm phiên;
 *  - `other_login`: đã có lần đăng nhập khác ⇒ tải route kiểm phiên (cookie có thể là của B), KHÔNG dọn thêm gì;
 *  - `defer`: đang có lần đăng nhập giữ khoá — chưa quyết được, hẹn lại;
 *  - `taken_over`: một lần dọn MỚI HƠN đã đặt hẹn giờ của riêng nó — hẹn giờ ấy quyết, việc này thôi (luật 3);
 *  - `none`: phiên của dấu không còn là việc của tab — giữ nguyên trang (luật 1).
 * `check_session` và `other_login` cùng một đích (`leaveToSessionCheck`); tách hai giá trị vì bước kiểm TRƯỚC khi dọn của
 * màn hình làm hai việc khác nhau: `other_login` ⇒ không dọn, rời trang ngay; `check_session` ⇒ dọn rồi hẹn giờ.
 */
export type DelayedForceLoginDecision = "check_session" | "other_login" | "none" | "taken_over" | "defer";

/**
 * Khoá đăng nhập dùng chung lúc quyết: `held` = khoá còn hạn; `free` = còn lại (không có khoá, khoá hết hạn chưa rõ kết
 * cục, không đọc được). Lượt 5: "hết hạn chưa rõ kết cục" (`unresolved` của `probeLoginHold`) không còn là trạng thái
 * riêng — đích rời trang như nhau, máy chủ quyết cookie.
 */
export type LoginHoldState = "held" | "free";

/** Trạng thái phiên của tab ĐÚNG LÚC quyết (người gọi đọc rồi đưa vào — hàm quyết định không tự đọc gì). */
export interface DelayedForceLoginNow {
  /**
   * Phiên mà dấu nói tới đã đóng chưa. Hẹn giờ: `isApiLoggedOut()` lúc quyết. Bước kiểm trước khi dọn của màn hình:
   * `true` — chính phản hồi vừa nói phiên lúc gửi đã bị thu hồi.
   */
  loggedOut: boolean;
  /** `getSessionOpenedGeneration()` lúc quyết: thế hệ mà lần đăng nhập gần nhất TRONG tab này mở ra (0 = chưa có). */
  sessionOpenedGeneration: number;
  /** Thế hệ của lần dọn GẦN NHẤT đã đặt hẹn giờ (`clearAuthAndScheduleForceLogin`); 0 = chưa có. */
  takeoverGeneration: number;
  /** `captureSessionStamp()` lúc quyết — luật chỉ dùng vế kỷ nguyên đăng nhập dùng chung. */
  session: SessionStamp;
  /** Luật 4: khoá đăng nhập dùng chung. */
  loginHold: LoginHoldState;
}

/**
 * Quyết định — hàm THUẦN, MỘT nguồn cho mọi chỗ quyết (bước kiểm trước khi dọn của màn hình, và hẹn giờ). `stamp` là
 * dấu phiên tham chiếu: lúc GỬI yêu cầu (bước kiểm trước khi dọn), hoặc của chính lần dọn (hẹn giờ — thế hệ SAU bước
 * dọn + kỷ nguyên ĐÃ KIỂM trước bước dọn). Các luật, ĐÚNG thứ tự:
 *
 *  1. Phiên mà dấu nói tới KHÔNG còn là việc của tab ⇒ `none`: cờ chặn request đã TẮT (chỉ lối đăng nhập mở lại cờ), HOẶC
 *     tab đã MỞ phiên mới sau lúc chụp dấu (`sessionOpenedGeneration > stamp.generation`). Owner (lượt 5): "Nếu người dùng
 *     đã đăng nhập lại ngay trong tab và hẹn giờ phải tự bỏ, vẫn giữ nguyên trang họ đang dùng." Đứng TRƯỚC luật 2: đăng
 *     nhập lại trong chính tab cũng ghi kỷ nguyên mới.
 *  2. Kỷ nguyên đăng nhập CHỨNG MINH có lần đăng nhập khác sau lúc chụp dấu (`stampEpochProvesOtherSession`) ⇒
 *     `other_login`: cookie lúc này có thể là của B ⇒ tải route kiểm phiên để tab nhận phiên B; không dọn thêm gì. Kỷ
 *     nguyên đọc ĐỒNG BỘ từ `localStorage` ⇒ thấy lần đăng nhập ở tab khác kể cả khi tab này CHƯA xử lý sự kiện `storage`.
 *  3. Một lần dọn MỚI HƠN đã đặt hẹn giờ của riêng nó (`takeoverGeneration > stamp.generation`) ⇒ `taken_over`.
 *  4. Đang có lần đăng nhập giữ khoá (`held`) ⇒ `defer`.
 *  5. Còn lại (phiên đã đóng, không ai tiếp quản, không có lần đăng nhập đang dở) ⇒ `check_session`.
 *
 * Giới hạn (owner chấp nhận 12-12-2026): kỷ nguyên "không biết" (storage bị chặn) — lúc chụp dấu HOẶC lúc quyết — thì
 * luật 2 không chứng minh được gì; kỷ nguyên MẤT (`epoch: null` lúc quyết) cũng không phải bằng chứng (R48). Lượt 5: hai
 * ca ấy rơi xuống luật 5 — cùng đích với luật 2, máy chủ quyết cookie.
 */
export function decideDelayedForceLogin(
  stamp: SessionStamp,
  now: DelayedForceLoginNow,
): DelayedForceLoginDecision {
  if (!now.loggedOut || now.sessionOpenedGeneration > stamp.generation) return "none";
  if (stampEpochProvesOtherSession(stamp, now.session.epoch)) return "other_login";
  if (now.takeoverGeneration > stamp.generation) return "taken_over";
  if (now.loginHold === "held") return "defer";
  return "check_session";
}

/** Luật 4: đang có lần đăng nhập giữ khoá ⇒ hẹn quyết lại sau chừng này. */
export const LOGIN_PENDING_RECHECK_MS = 500;

/**
 * Luật 4: nắp tổng thời gian hoãn, tính từ lần hoãn ĐẦU TIÊN = hạn của khoá đăng nhập (`LOGIN_HOLD_TTL_MS`, 60 s). Tới nắp
 * mà khoá VẪN còn (các lần đăng nhập nối nhau) ⇒ vẫn rời trang tới route kiểm phiên (qua cùng cổng chờ như mọi lối khác).
 */
export const LOGIN_PENDING_DEFER_CAP_MS = LOGIN_HOLD_TTL_MS;

/**
 * T4 (lượt 5): trang "Bảo mật tài khoản" còn chờ phản hồi của CHÍNH phiên vừa dọn ⇒ hẹn giờ hỏi lại sau chừng này. Nhỏ hơn
 * nhiều so với 2 s của câu báo: phản hồi về ⇒ lần hỏi kế tiếp thấy mốc `leaveNotBefore` mới và hẹn ĐÚNG mốc ấy.
 */
export const SECURE_ACCOUNT_PENDING_RECHECK_MS = 250;

/**
 * T4 (lượt 5): TRẦN chờ phản hồi ấy, tính từ lần chờ đầu tiên của hẹn giờ = 30 s. API client không đặt `timeout`
 * (`lib/api/client.ts`), một yêu cầu treo có thể giữ tab mãi; quá trần ⇒ vẫn rời trang tới route kiểm phiên (cổng mốc
 * `leaveNotBefore` vẫn áp). Con số kỹ thuật (không phải số nghiệp vụ), chọn ở lượt 5 — xem bàn giao.
 */
export const SECURE_ACCOUNT_PENDING_CAP_MS = 30_000;

export interface ScheduleForceLoginOptions {
  /**
   * Dấu phiên chụp NGAY TRƯỚC khi gửi yêu cầu mà phản hồi của nó dẫn tới đây (`sendSecureAccountRequest`). Có dấu này
   * ⇒ quyết bằng nó TRƯỚC khi dọn (xem `clearAuthAndScheduleForceLogin`).
   */
  sentStamp?: SessionStamp;
}

/**
 * Lần dọn GẦN NHẤT đã đặt hẹn giờ trong tab này (luật 3) và mốc SỚM NHẤT hẹn giờ ấy được rời trang (T4). Trên `window`
 * như các cờ phiên khác (sống qua HMR: hẹn giờ do bản module cũ đặt vẫn thấy lần tiếp quản của bản mới).
 */
interface ScheduledCleanup {
  generation: number;
  leaveNotBefore: number;
}

const SCHEDULED_CLEANUP_KEY = "__qlts_delayed_force_login_cleanup";

function readScheduledCleanup(): ScheduledCleanup {
  const value = (window as unknown as Record<string, unknown>)[SCHEDULED_CLEANUP_KEY] as
    | Partial<ScheduledCleanup>
    | undefined;
  if (value && typeof value.generation === "number" && typeof value.leaveNotBefore === "number") {
    return { generation: value.generation, leaveNotBefore: value.leaveNotBefore };
  }
  return { generation: 0, leaveNotBefore: 0 };
}

function writeScheduledCleanup(value: ScheduledCleanup): void {
  (window as unknown as Record<string, unknown>)[SCHEDULED_CLEANUP_KEY] = value;
}

/**
 * T4: màn hình vừa đặt câu báo của nó và bị hẹn giờ của lần dọn đang chờ (socket) tiếp quản ⇒ hẹn giờ ấy không được rời
 * trang trước `Date.now() + delayMs`. Chỉ ĐẨY LÙI (lấy mốc muộn hơn), không kéo sớm; gắn với ĐÚNG thế hệ của lần dọn ấy —
 * lần dọn sau đặt hẹn giờ mới với mốc riêng.
 */
function postponeTakeoverLeave(delayMs: number): void {
  const cleanup = readScheduledCleanup();
  writeScheduledCleanup({
    generation: cleanup.generation,
    leaveNotBefore: Math.max(cleanup.leaveNotBefore, Date.now() + delayMs),
  });
}

function leaveNotBeforeFor(generation: number): number {
  const cleanup = readScheduledCleanup();
  return cleanup.generation === generation ? cleanup.leaveNotBefore : 0;
}

function readNow(loginHold: LoginHoldState): DelayedForceLoginNow {
  return {
    loggedOut: isApiLoggedOut(),
    sessionOpenedGeneration: getSessionOpenedGeneration(),
    takeoverGeneration: readScheduledCleanup().generation,
    session: captureSessionStamp(),
    loginHold,
  };
}

/**
 * MỘT lối rời trang của tệp này (hẹn giờ và bước kiểm trước khi dọn): tải TOÀN trang (gán `window.location.href`) tới
 * route kiểm phiên. Không còn lối nào ở đây tới `/login?force_login=true` hay `/`.
 */
function leaveToSessionCheck(): void {
  window.location.href = SESSION_CHECK_PATH;
}

/**
 * Bước kiểm theo dấu lúc GỬI, TRƯỚC khi dọn — CÙNG các luật (không chép lại). `checked` là lần đọc phiên DUY NHẤT của lời
 * gọi này. `loggedOut: true`: phản hồi vừa nói phiên lúc gửi đã chết. `loginHold: "free"`: bước này chỉ dọn state của tab;
 * khoá đăng nhập chỉ cần hỏi lúc hẹn giờ rời trang.
 *
 *  - `other_login` (tab khác đã đăng nhập sau lúc gửi): KHÔNG dọn, rời trang NGAY tới route kiểm phiên;
 *  - `taken_over` (socket đã dọn + đặt hẹn giờ sau lúc gửi): KHÔNG dọn lần hai, KHÔNG hẹn giờ thứ hai — đẩy lùi lúc rời
 *    trang của hẹn giờ ấy để câu báo của màn hình đọc được đủ `delayMs` (T4);
 *  - `none` (tab đã mở phiên mới sau lúc gửi): KHÔNG làm gì.
 */
function mayCleanUpFor(sentStamp: SessionStamp, checked: SessionStamp, delayMs: number): boolean {
  const decision = decideDelayedForceLogin(sentStamp, {
    loggedOut: true,
    sessionOpenedGeneration: getSessionOpenedGeneration(),
    takeoverGeneration: readScheduledCleanup().generation,
    session: checked,
    loginHold: "free",
  });
  if (decision === "other_login") {
    leaveToSessionCheck();
    return false;
  }
  if (decision === "taken_over") {
    postponeTakeoverLeave(delayMs);
    console.warn("[delayed-force-login] A newer cleanup already scheduled its redirect; postponing it instead");
    return false;
  }
  if (decision === "none") {
    console.warn("[delayed-force-login] Session changed before the response arrived; not cleaning up again");
    return false;
  }
  return true;
}

/**
 * Luật 4: đọc khoá đăng nhập; chọn kho MỘT lần cho mỗi lần hẹn (chỉ khi cần — `selectJournalStore` mở kết nối mới).
 * "Không đọc được" và "khoá hết hạn chưa rõ kết cục" ⇒ `free` (lượt 5: cùng đích, máy chủ quyết cookie).
 */
function createLoginHoldReader(): () => Promise<LoginHoldState> {
  let store: Promise<JournalStore | null> | null = null;
  return async () => {
    if (store === null) store = selectJournalStore().catch(() => null);
    const probe = await probeLoginHold(await store);
    return probe === "held" ? "held" : "free";
  };
}

/** Một lần hẹn giờ đang chờ rời trang — kể cả mọi lần hẹn lại của nó. */
interface DelayedLeave {
  /** Dấu của hẹn giờ: thế hệ SAU bước dọn + kỷ nguyên ĐÃ KIỂM trước bước dọn (T2). */
  stamp: SessionStamp;
  /** Dấu chụp NGAY TRƯỚC bước dọn — phiên mà trang "Bảo mật tài khoản" có thể còn đang chờ phản hồi (T4). */
  sessionBeforeCleanup: SessionStamp;
  readLoginHold: () => Promise<LoginHoldState>;
  /** Lần hoãn đầu tiên vì khoá đăng nhập (luật 4); `null` = chưa hoãn. */
  deferredSince: number | null;
  /** Lần chờ đầu tiên vì yêu cầu "Bảo mật tài khoản" còn treo (T4); `null` = chưa chờ. */
  awaitingResponseSince: number | null;
}

function recheckLater(leave: DelayedLeave, delayMs: number): void {
  window.setTimeout(() => {
    void decideWhenDue(leave);
  }, delayMs);
}

/**
 * Lúc hẹn giờ (hoặc một lần hẹn lại) chạy: quyết lại TỪ ĐẦU, rồi mọi lối rời trang đi qua MỘT cổng chờ.
 *
 *  1. Quyết với khoá "free"; chỉ khi ra `check_session` mới hỏi khoá — đọc khoá TRƯỚC, đọc lại trạng thái phiên SAU: khoá
 *     "free" mà lần đăng nhập đã xong ⇒ kỷ nguyên mới đã ghi trước khi gỡ khoá (`login-hold.ts`, `commit`) ⇒ luật 2 thấy.
 *  2. `none` / `taken_over` ⇒ thôi. `defer` ⇒ hẹn lại mỗi `LOGIN_PENDING_RECHECK_MS`; tới nắp ⇒ đi tiếp vào cổng.
 *  3. Cổng (lượt 5 — SỬA a + T4), CHUNG cho `check_session`, `other_login` và nắp hoãn:
 *     a. chưa tới mốc màn hình xin (`leaveNotBefore`) ⇒ hẹn ĐÚNG mốc, rồi quyết lại;
 *     b. trang "Bảo mật tài khoản" còn chờ phản hồi của chính phiên vừa dọn ⇒ hỏi lại mỗi
 *        `SECURE_ACCOUNT_PENDING_RECHECK_MS`, tối đa `SECURE_ACCOUNT_PENDING_CAP_MS` từ lần chờ đầu. Phản hồi về:
 *        `relogin_required` ⇒ màn hình bị tiếp quản ⇒ mốc = lúc câu báo xuất hiện + 2 s (bước a lo); không có câu báo
 *        (yêu cầu hỏng) ⇒ lần hỏi kế tiếp rời trang luôn;
 *     c. rời trang tới route kiểm phiên.
 */
async function decideWhenDue(leave: DelayedLeave): Promise<void> {
  let decision = decideDelayedForceLogin(leave.stamp, readNow("free"));
  if (decision === "check_session") {
    const loginHold = await leave.readLoginHold();
    decision = decideDelayedForceLogin(leave.stamp, readNow(loginHold));
  }
  if (decision === "none" || decision === "taken_over") {
    console.warn("[delayed-force-login] Session changed during the logout delay; staying on this page");
    return;
  }
  let next = leave;
  if (decision === "defer") {
    const since = leave.deferredSince ?? Date.now();
    next = { ...leave, deferredSince: since };
    if (Date.now() - since < LOGIN_PENDING_DEFER_CAP_MS) {
      recheckLater(next, LOGIN_PENDING_RECHECK_MS);
      return;
    }
    console.warn("[delayed-force-login] Login still in progress at the defer cap; leaving to the session check");
  }
  const wait = leaveNotBeforeFor(next.stamp.generation) - Date.now();
  if (wait > 0) {
    recheckLater(next, wait);
    return;
  }
  if (hasPendingSecureAccountRequestOf(next.sessionBeforeCleanup)) {
    const since = next.awaitingResponseSince ?? Date.now();
    if (Date.now() - since < SECURE_ACCOUNT_PENDING_CAP_MS) {
      recheckLater({ ...next, awaitingResponseSince: since }, SECURE_ACCOUNT_PENDING_RECHECK_MS);
      return;
    }
    console.warn("[delayed-force-login] Secure-account response still pending at the cap; leaving to the session check");
  }
  if (decision === "check_session") {
    window.location.href = buildLoginRedirect(null, { forceLogin: true });
    return;
  }
  leaveToSessionCheck();
}

/**
 * Dọn phiên NGAY rồi hẹn giờ rời trang theo `decideDelayedForceLogin`.
 *
 *  0. Đọc phiên MỘT lần (`checked`, T2). Lối socket không có `sentStamp`: kỷ nguyên tham chiếu là kỷ nguyên đọc ở đây.
 *  1. (chỉ khi có `options.sentStamp`) Quyết bằng dấu lúc GỬI trước khi đụng vào gì (`mayCleanUpFor`).
 *  2. `clearClientAuthState()`: bật cờ chặn request, sang thế hệ mới, dọn store (lượt 5: store chỉ xoá bản persist khi bản
 *     ấy còn là của người vừa dọn — `lib/stores/auth.store.ts`).
 *  3. Dấu của hẹn giờ = thế hệ SAU bước dọn + kỷ nguyên ĐÃ KIỂM ở bước 0 (T2). Ghi lại thế hệ ấy là lần dọn đã đặt hẹn giờ
 *     (luật 3).
 *  4. Hẹn giờ: `decideWhenDue`.
 *
 * Hệ quả: hai lần dọn liên tiếp ⇒ hẹn giờ thứ nhất rơi vào luật 3 ⇒ chỉ hẹn giờ sau rời trang, đúng MỘT lần. Màn hình nhận
 * kết quả SAU khi socket đã dọn ⇒ bước 1 trả `taken_over` ⇒ chỉ hẹn giờ của socket rời trang, không sớm hơn 2 s sau lúc câu
 * báo của màn hình xuất hiện — kể cả khi phản hồi về SAU hạn của socket (T4, lượt 5: hẹn giờ chờ yêu cầu còn treo).
 *
 * Giới hạn ghi nhận (lượt 5):
 *  - khoảng đua giữa kết quả refresh terminal và phản hồi xoá cookie (đầu tệp) — không thuộc tệp này;
 *  - "cùng phiên" của bước chờ T4 là phép so của `secure-account-in-flight.ts` (`sameSession`: cùng thế hệ + kỷ nguyên): một
 *    sự kiện `storage` của CHÍNH kỷ nguyên tới muộn đẩy thế hệ lên GIỮA lúc gửi yêu cầu và lúc socket dọn ⇒ bước chờ không
 *    nhận ra yêu cầu ấy ⇒ hẹn giờ rời trang ở hạn của nó (đích vẫn là route kiểm phiên).
 */
export function clearAuthAndScheduleForceLogin(delayMs: number, options: ScheduleForceLoginOptions = {}): void {
  const checked = captureSessionStamp();
  if (options.sentStamp && !mayCleanUpFor(options.sentStamp, checked, delayMs)) return;
  clearClientAuthState();
  const stamp: SessionStamp = { generation: getAuthGeneration(), epoch: checked.epoch };
  writeScheduledCleanup({ generation: stamp.generation, leaveNotBefore: 0 });
  const leave: DelayedLeave = {
    stamp,
    sessionBeforeCleanup: checked,
    readLoginHold: createLoginHoldReader(),
    deferredSince: null,
    awaitingResponseSince: null,
  };
  window.setTimeout(() => {
    void decideWhenDue(leave);
  }, delayMs);
}
