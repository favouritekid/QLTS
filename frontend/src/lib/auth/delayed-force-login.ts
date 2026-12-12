// src/lib/auth/delayed-force-login.ts
/**
 * Đăng xuất một phiên ĐÃ CHẾT rồi rời trang SAU một quãng trễ — MỘT nguồn cho ba chỗ (gói socket, việc 1 lượt 2, owner
 * chốt 12-12-2026):
 *  - `components/layouts/SocketHandler.tsx` (`logoutRevokedSession`): `force_logout_*` trễ 1,5 s, `user_deactivated` trễ 3 s;
 *  - hai màn hình "Bảo mật tài khoản" (Cài đặt › Bảo mật, Lịch sử đăng nhập) ở nhánh `relogin`, trễ 2 s — qua
 *    `startSecureAccountRelogin` (`lib/auth/secure-account-outcome.ts`).
 *
 * Quãng trễ để người dùng kịp đọc thông báo. Nhưng đích cuối (`/login?force_login=true`) làm proxy xoá cả access lẫn
 * refresh token đang nằm trong cookie — nếu trong quãng chờ đã có một lần đăng nhập mới (phiên B) thì đó là token VỪA
 * cấp cho B. Vì vậy lúc hẹn giờ chạy phải quyết lại (`decideDelayedForceLogin`), không điều hướng mù.
 *
 * Lượt 3 (owner 12-12-2026, Codex rà phần chênh lần 7):
 *  - A (Q-1 CHẶN): người gọi có dấu phiên lúc GỬI yêu cầu (`sentStamp`, màn hình "Bảo mật tài khoản") ⇒ quyết bằng CÙNG
 *    các luật với dấu ấy TRƯỚC khi dọn — phản hồi về muộn sau khi tab khác đã đăng nhập B không được dọn tab của B;
 *  - B (Q-1 PHẢI-ĐO): ngay trước bước `force_login`, hỏi khoá đăng nhập dùng chung (`probeLoginHold`) — đang có lần đăng
 *    nhập giữ khoá ⇒ hoãn, quyết lại sau.
 *
 * Lượt 4 (owner 12-12-2026, Codex rà phần chênh lần 8 — tiêu chí T1, T2, T4):
 *  - T1: khoá đăng nhập HẾT HẠN mà chưa rõ kết cục (`unresolved`) ⇒ giữ cookie, tải lại `/` — không `force_login`;
 *  - T2: hẹn giờ giữ ĐÚNG kỷ nguyên đã kiểm (một lần đọc), và "thế hệ đổi ⇒ thôi" chỉ còn áp khi một lần dọn MỚI HƠN đã
 *    THẬT SỰ đặt hẹn giờ tiếp quản (`takeoverGeneration`) — thế hệ bị đẩy lên vì sự kiện `storage` không nuốt bước dọn;
 *  - T4: màn hình bị hẹn giờ của socket tiếp quản (socket báo thu hồi TRƯỚC HTTP) ⇒ đẩy lùi lúc rời trang của hẹn giờ ấy
 *    tới ≥ 2 s sau lúc câu báo của màn hình xuất hiện (`leaveNotBefore`).
 *
 * Lượt 4b (K1 — vẫn tiêu chí T1 của owner): trong MỘT lần hẹn giờ, đã thấy dấu khoá đăng nhập (`held` / `unresolved`) mà
 * lần đọc sau không còn thấy (bản ghi bị một lần giành khoá / attempt refresh ghi đè, bị gỡ, hoặc đọc hỏng) trong khi kỷ
 * nguyên chưa đổi ⇒ kết cục lần đăng nhập ấy vẫn KHÔNG RÕ ⇒ giữ cookie, tải lại `/` — không `force_login`
 * (`createLoginHoldReader`).
 *
 * CHỈ dùng khi phiên đã chết THẬT (backend chủ động thu hồi). Lỗi tạm thời (mạng, Redis chập) không được đi lối này —
 * `force_login` xoá cả refresh token 30 ngày.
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
import { SESSION_SWITCH_RELOAD_PATH } from "@/lib/auth/login-epoch-listener";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";

/**
 * Việc phải làm lúc quyết.
 *  - `defer`: đang có lần đăng nhập giữ khoá — chưa quyết được, hẹn lại (B);
 *  - `taken_over`: một lần dọn MỚI HƠN đã đặt hẹn giờ của riêng nó — hẹn giờ ấy quyết, việc này thôi (luật 3).
 */
export type DelayedForceLoginDecision = "force_login" | "reload_home" | "none" | "taken_over" | "defer";

/**
 * Khoá đăng nhập dùng chung lúc quyết, theo những gì CHÍNH lần hẹn giờ này đã đọc được (`createLoginHoldReader`):
 *  - `held`: khoá còn hạn;
 *  - `unresolved`: có một lần đăng nhập mà kết cục chưa rõ — bản ghi còn dấu khoá đã hết hạn (`probeLoginHold`), HOẶC
 *    lần hẹn giờ này đã từng thấy dấu khoá mà nay không còn thấy (K1, lượt 4b);
 *  - `free`: chưa lần đọc nào của lần hẹn giờ này thấy dấu khoá. "Không đọc được" được người gọi quy về `free` (giới hạn
 *    đã được owner chấp nhận, xem `clearAuthAndScheduleForceLogin`) — trừ khi đã từng thấy dấu khoá (khi ấy `unresolved`).
 */
export type LoginHoldState = "held" | "unresolved" | "free";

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
  /** B + T1: khoá đăng nhập dùng chung. */
  loginHold: LoginHoldState;
}

/**
 * Quyết định — hàm THUẦN, MỘT nguồn cho mọi chỗ quyết (bước kiểm trước khi dọn của màn hình, và hẹn giờ). `stamp` là
 * dấu phiên tham chiếu: lúc GỬI yêu cầu (bước kiểm trước khi dọn, A), hoặc của chính lần dọn (hẹn giờ — thế hệ SAU bước
 * dọn + kỷ nguyên ĐÃ KIỂM trước bước dọn, T2). Các luật, ĐÚNG thứ tự:
 *
 *  1. Phiên mà dấu nói tới KHÔNG còn là việc của tab ⇒ `none`: cờ chặn request đã TẮT (chỉ lối đăng nhập mở lại cờ), HOẶC
 *     tab đã MỞ phiên mới sau lúc chụp dấu (`sessionOpenedGeneration > stamp.generation` — đăng nhập lại trong chính tab,
 *     kể cả khi về sau cờ lại bật vì phiên mới ấy bị dọn: việc của phiên mới do lối của phiên mới lo). Tải lại /
 *     `force_login` lúc này là cắt ngang người dùng (hoặc xoá phiên vừa mở). Đứng TRƯỚC luật 2: đăng nhập lại trong chính
 *     tab cũng ghi kỷ nguyên mới.
 *  2. Kỷ nguyên đăng nhập CHỨNG MINH có lần đăng nhập khác sau lúc chụp dấu (`stampEpochProvesOtherSession`) ⇒
 *     `reload_home`. Cookie lúc này là của phiên mới (B) ⇒ tải lại toàn trang để tab nhận phiên B; KHÔNG `force_login`
 *     (xoá cookie của B), KHÔNG dọn thêm gì (owner chốt "tự tải lại về trang chủ"). Kỷ nguyên đọc ĐỒNG BỘ từ
 *     `localStorage` ⇒ thấy lần đăng nhập ở tab khác kể cả khi tab này CHƯA xử lý sự kiện `storage`.
 *  3. (T2, lượt 4) Một lần dọn MỚI HƠN đã đặt hẹn giờ của riêng nó (`takeoverGeneration > stamp.generation`) ⇒
 *     `taken_over`: hẹn giờ ấy tự quyết (vd hai sự kiện thu hồi liên tiếp; socket dọn trước khi màn hình nhận phản hồi).
 *     Lượt 3 dùng "thế hệ của tab đổi" — nhưng thế hệ còn bị listener kỷ nguyên đẩy lên khi sự kiện `storage` tới, kể cả
 *     sự kiện của CHÍNH kỷ nguyên dấu đang mang (tới muộn): khi ấy không ai tiếp quản, "thôi" là nuốt mất bước dọn ⇒
 *     cookie đã thu hồi không bị xoá ⇒ F127.
 *  4. (B, lượt 3) Đang có lần đăng nhập giữ khoá (`held`) ⇒ `defer`: cookie có thể đã là của lần đăng nhập ấy mà kỷ
 *     nguyên chưa ghi (luật 2 chưa thấy).
 *  5. (T1, lượt 4) Khoá HẾT HẠN mà chưa rõ kết cục (`unresolved` — chưa commit, chưa release) ⇒ `reload_home`: lần đăng
 *     nhập ấy có thể đã nhận cookie rồi treo trước bước ghi kỷ nguyên. Giữ cookie, tải lại `/`. Nếu cookie hoá ra vẫn là
 *     của phiên đã thu hồi, lối tải lại tự về trang đăng nhập (401 → refresh 401 → `force_login`, xem bàn giao lượt 4).
 *     Lượt 4b (K1): `unresolved` còn gồm "lần hẹn giờ này đã thấy dấu khoá, nay dấu ấy mất mà kỷ nguyên chưa đổi" — luật
 *     không đổi, chỉ đầu vào (`LoginHoldState`).
 *  6. Còn lại (dấu còn hiệu lực, phiên đã đóng, không ai tiếp quản, không có lần đăng nhập dở) ⇒ `force_login`.
 *
 * Luật 4–5 đứng SAU ba luật đầu (chúng không phá gì nên không cần chờ) và ngay TRƯỚC bước phá duy nhất.
 *
 * Giới hạn (owner chấp nhận 12-12-2026): kỷ nguyên "không biết" (storage bị chặn) — lúc chụp dấu HOẶC lúc quyết — thì
 * luật 2 không chứng minh được gì; kỷ nguyên MẤT (`epoch: null` lúc quyết) cũng không phải bằng chứng (R48).
 */
export function decideDelayedForceLogin(
  stamp: SessionStamp,
  now: DelayedForceLoginNow,
): DelayedForceLoginDecision {
  if (!now.loggedOut || now.sessionOpenedGeneration > stamp.generation) return "none";
  if (stampEpochProvesOtherSession(stamp, now.session.epoch)) return "reload_home";
  if (now.takeoverGeneration > stamp.generation) return "taken_over";
  if (now.loginHold === "held") return "defer";
  if (now.loginHold === "unresolved") return "reload_home";
  return "force_login";
}

/** B: đang có lần đăng nhập giữ khoá ⇒ hẹn quyết lại sau chừng này. */
export const LOGIN_PENDING_RECHECK_MS = 500;

/**
 * B: nắp tổng thời gian hoãn, tính từ lần hoãn ĐẦU TIÊN = hạn của khoá đăng nhập (`LOGIN_HOLD_TTL_MS`, 60 s). Một khoá bị
 * bỏ rơi (tab đăng nhập chết giữa chừng) tự hết hạn trong quãng này ⇒ lần quyết sau đó thấy `unresolved` (T1) ⇒ tải lại
 * `/`. Tới nắp mà khoá VẪN còn (các lần đăng nhập nối nhau) ⇒ `reload_home`, KHÔNG BAO GIỜ `force_login` mù.
 */
export const LOGIN_PENDING_DEFER_CAP_MS = LOGIN_HOLD_TTL_MS;

export interface ScheduleForceLoginOptions {
  /**
   * A: dấu phiên chụp NGAY TRƯỚC khi gửi yêu cầu mà phản hồi của nó dẫn tới đây (`sendSecureAccountRequest`). Có dấu này
   * ⇒ quyết bằng nó TRƯỚC khi dọn (xem `clearAuthAndScheduleForceLogin`).
   */
  sentStamp?: SessionStamp;
}

/**
 * Lần dọn GẦN NHẤT đã đặt hẹn giờ trong tab này (T2 luật 3) và mốc SỚM NHẤT hẹn giờ ấy được `force_login` (T4). Trên
 * `window` như các cờ phiên khác (sống qua HMR: hẹn giờ do bản module cũ đặt vẫn thấy lần tiếp quản của bản mới).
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
 * T4: màn hình vừa đặt câu báo của nó và bị hẹn giờ của lần dọn đang chờ (socket) tiếp quản ⇒ hẹn giờ ấy không được
 * `force_login` trước `Date.now() + delayMs`. Chỉ ĐẨY LÙI (lấy mốc muộn hơn), không kéo sớm; gắn với ĐÚNG thế hệ của lần
 * dọn ấy — lần dọn sau đặt hẹn giờ mới với mốc riêng.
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

/** Rời trang theo quyết định — tải TOÀN trang (gán `window.location.href`). */
function leaveFor(decision: "force_login" | "reload_home"): void {
  window.location.href =
    decision === "force_login" ? buildLoginRedirect(null, { forceLogin: true }) : SESSION_SWITCH_RELOAD_PATH;
}

/**
 * A: được dọn phiên của tab không, xét theo dấu lúc GỬI — CÙNG các luật (không chép lại). `checked` là lần đọc phiên DUY
 * NHẤT của lời gọi này (T2). `loggedOut: true`: phản hồi vừa nói phiên lúc gửi đã chết; tab đã MỞ phiên mới sau lúc gửi
 * thì luật 1 vẫn bắt (`sessionOpenedGeneration`) — thế hệ bị listener kỷ nguyên đẩy lên thì KHÔNG (lượt 3 dùng "thế hệ
 * đổi" ở đây nên bỏ mất bước dọn, T2). `loginHold: "free"`: bước này chỉ dọn state của tab, không phá cookie — khoá đăng
 * nhập chỉ cần hỏi ngay trước `force_login` (hẹn giờ).
 *
 *  - `reload_home` (tab khác đã đăng nhập sau lúc gửi): KHÔNG dọn, tải lại `/` NGAY — cookie là của phiên mới;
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
  if (decision === "reload_home") {
    leaveFor("reload_home");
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
 * B + T1: đọc khoá đăng nhập; chọn kho MỘT lần cho mỗi lần hẹn (chỉ khi cần — `selectJournalStore` mở kết nối mới).
 *
 * Một bộ đọc sống suốt MỘT lần hẹn giờ — kể cả mọi lần hẹn lại của nó (hoãn vì khoá, chờ mốc T4) — và NHỚ đã từng thấy dấu
 * khoá chưa (K1, lượt 4b — tiêu chí T1). Vì sao phải nhớ: dấu khoá nằm trên bản ghi nhật ký DÙNG CHUNG, và bản ghi ấy bị
 * ghi đè được — sau khi khoá hết hạn, một attempt refresh (`acquireRefreshLock`, nhánh "`acquired` quá hạn ⇒ cướp được")
 * hay một lần giành khoá mới thay cả bản ghi ⇒ dấu của lần đăng nhập cũ mất mà kết cục của nó vẫn không ai biết. Đọc lần
 * sau ra `free` ⇒ `force_login` ⇒ có thể xoá cookie của lần đăng nhập đã nhận cookie rồi treo (đúng loại T1). Lần đăng nhập
 * đã kết thúc ĐÚNG LỐI bằng `commit()` thì kỷ nguyên đã đổi ⇒ luật 2 (`reload_home`) đứng trước, không cần tới đây.
 *
 * Giá phải trả (ghi rõ): một lần đăng nhập HỎNG ở tab khác (`release()` gỡ dấu khoá) trong quãng chờ cũng làm tab tải lại
 * `/` thay vì `force_login` — thêm một bước; cookie của phiên đã thu hồi vẫn bị xoá ở lối 401 → refresh 401 →
 * `force_login` của lần tải ấy (bàn giao lượt 4 §5, Codex lần 8 Q-3).
 */
function createLoginHoldReader(): () => Promise<LoginHoldState> {
  let store: Promise<JournalStore | null> | null = null;
  let sawLoginHold = false;
  return async () => {
    if (store === null) store = selectJournalStore().catch(() => null);
    const probe = await probeLoginHold(await store);
    if (probe === "held" || probe === "unresolved") {
      sawLoginHold = true;
      return probe;
    }
    // K1: đã thấy dấu khoá trong CHÍNH lần hẹn giờ này, nay không còn (ghi đè / gỡ / đọc hỏng) ⇒ kết cục vẫn không rõ.
    if (sawLoginHold) return "unresolved";
    // "Không đọc được" ⇒ `free` (giới hạn owner chấp nhận: không đọc được khoá đăng nhập).
    return "free";
  };
}

async function decideWhenDue(
  stamp: SessionStamp,
  readLoginHold: () => Promise<LoginHoldState>,
  deferredSince: number | null,
): Promise<void> {
  let decision = decideDelayedForceLogin(stamp, readNow("free"));
  if (decision === "force_login") {
    // B: chỉ bước PHÁ mới cần hỏi khoá. Đọc khoá TRƯỚC, đọc lại trạng thái phiên SAU (`readNow` dưới đây): khoá "free" mà
    // lần đăng nhập đã xong ⇒ kỷ nguyên mới đã ghi trước khi gỡ khoá (`login-hold.ts`, `commit`) ⇒ luật 2 thấy.
    const loginHold = await readLoginHold();
    decision = decideDelayedForceLogin(stamp, readNow(loginHold));
  }
  if (decision === "defer") {
    const since = deferredSince ?? Date.now();
    if (Date.now() - since >= LOGIN_PENDING_DEFER_CAP_MS) {
      console.warn("[delayed-force-login] Login still in progress at the defer cap; reloading instead of force_login");
      leaveFor("reload_home");
      return;
    }
    window.setTimeout(() => {
      void decideWhenDue(stamp, readLoginHold, since);
    }, LOGIN_PENDING_RECHECK_MS);
    return;
  }
  if (decision === "none" || decision === "taken_over") {
    console.warn("[delayed-force-login] Session changed during the logout delay; skipping force_login redirect");
    return;
  }
  if (decision === "force_login") {
    // T4: câu báo của màn hình (bị hẹn giờ này tiếp quản) phải đọc được đủ thời gian của nó ⇒ chờ tới mốc, rồi quyết LẠI
    // từ đầu (trong quãng chờ có thể đã có lần đăng nhập mới). Cờ chặn request đã bật từ lúc dọn — không request nào đi.
    const wait = leaveNotBeforeFor(stamp.generation) - Date.now();
    if (wait > 0) {
      window.setTimeout(() => {
        void decideWhenDue(stamp, readLoginHold, deferredSince);
      }, wait);
      return;
    }
  }
  leaveFor(decision);
}

/**
 * Dọn phiên NGAY rồi hẹn giờ rời trang theo `decideDelayedForceLogin`.
 *
 *  0. Đọc phiên MỘT lần (`checked`, T2). Lối socket không có `sentStamp`: kỷ nguyên tham chiếu là kỷ nguyên đọc ở đây,
 *     trong CÙNG nhịp đồng bộ mà `SocketService` vừa kiểm sự kiện còn thuộc phiên hiện tại (`eventBelongsToCurrentSession`:
 *     dấu gốc của socket so với thế hệ + kỷ nguyên lúc này) rồi gọi handler — tức đúng kỷ nguyên đã được kiểm.
 *  1. (A, chỉ khi có `options.sentStamp`) Quyết bằng dấu lúc GỬI trước khi đụng vào gì (`mayCleanUpFor`): tab khác đã đăng
 *     nhập ⇒ tải lại `/`, không dọn; lần dọn khác đã đặt hẹn giờ ⇒ đẩy lùi hẹn giờ ấy (T4), thôi; phiên mới trong tab ⇒ thôi.
 *  2. `clearClientAuthState()`: bật cờ chặn request (mọi request, kể cả refresh chủ động, dừng ngay trong quãng chờ), sang
 *     thế hệ mới (mọi việc đang chờ của phiên vừa chết bị bỏ qua), dọn store.
 *  3. Dấu của hẹn giờ = thế hệ SAU bước dọn + kỷ nguyên ĐÃ KIỂM ở bước 0 (T2). Thế hệ phải là thế hệ sau dọn: dấu mang thế
 *     hệ cũ thì lúc hẹn giờ chạy, chính lần dọn này bị coi là "lần dọn mới hơn" ⇒ không bao giờ `force_login` ⇒ F127. Kỷ
 *     nguyên KHÔNG được đọc lại sau bước dọn: B ghi kỷ nguyên đúng giữa hai lần đọc thì dấu mang kỷ nguyên B ⇒ hết hạn dấu
 *     vẫn "khớp" ⇒ `force_login` xoá cookie của B. Ghi lại thế hệ ấy là lần dọn đã đặt hẹn giờ (luật 3).
 *  4. Hẹn giờ: đọc trạng thái phiên LÚC ĐÓ rồi làm đúng việc hàm quyết định trả về. `force_login` ⇒ hỏi khoá đăng nhập
 *     trước (B, T1); có khoá ⇒ quyết lại mỗi `LOGIN_PENDING_RECHECK_MS`, tối đa `LOGIN_PENDING_DEFER_CAP_MS` rồi
 *     `reload_home`; chưa tới mốc màn hình xin (T4) ⇒ chờ tới mốc rồi quyết lại. MỘT bộ đọc khoá cho cả chuỗi ấy: đã thấy
 *     dấu khoá một lần thì không bao giờ `force_login` trong lần hẹn giờ này nữa (K1, `createLoginHoldReader`).
 *
 * Hệ quả: hai lần dọn liên tiếp (vd hai sự kiện thu hồi) ⇒ hẹn giờ thứ nhất rơi vào luật 3 ⇒ chỉ hẹn giờ sau rời trang,
 * đúng MỘT lần. Màn hình nhận kết quả SAU khi socket đã dọn ⇒ bước 1 trả `taken_over` ⇒ chỉ hẹn giờ của socket rời trang,
 * không sớm hơn 2 s sau lúc câu báo của màn hình xuất hiện.
 *
 * Ba giới hạn owner chấp nhận (12-12-2026), ghi nhận, không đo được ở đây:
 *  - Không đọc được khoá (không có kho nhật ký, kho hỏng, JSON hỏng) ⇒ coi như không ai đang đăng nhập ⇒ `force_login` như
 *    trước bản vá — cùng loại với "storage bị chặn" ở trên.
 *  - Lần đăng nhập BẮT ĐẦU (giành khoá) sau lần đọc khoá cuối: lệnh điều hướng `force_login` của tab này đã đi trước.
 *  - Lan truyền `localStorage` giữa tiến trình của trình duyệt có độ trễ — giả định sẵn có của cả lớp phối hợp.
 * Khoá ĐÃ ĐỌC ĐƯỢC rồi hết hạn khi chưa rõ kết cục KHÔNG thuộc giới hạn: đó là luật 5 (T1).
 */
export function clearAuthAndScheduleForceLogin(delayMs: number, options: ScheduleForceLoginOptions = {}): void {
  const checked = captureSessionStamp();
  if (options.sentStamp && !mayCleanUpFor(options.sentStamp, checked, delayMs)) return;
  clearClientAuthState();
  const stamp: SessionStamp = { generation: getAuthGeneration(), epoch: checked.epoch };
  writeScheduledCleanup({ generation: stamp.generation, leaveNotBefore: 0 });
  const readLoginHold = createLoginHoldReader();
  window.setTimeout(() => {
    void decideWhenDue(stamp, readLoginHold, null);
  }, delayMs);
}
