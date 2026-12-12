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
 *    bốn luật với dấu ấy TRƯỚC khi dọn — phản hồi về muộn sau khi tab khác đã đăng nhập B không được dọn rồi chụp dấu
 *    của B;
 *  - B (Q-1 PHẢI-ĐO): ngay trước bước `force_login`, hỏi khoá đăng nhập dùng chung (`probeLoginHold`) — đang có lần đăng
 *    nhập giữ khoá ⇒ hoãn, quyết lại sau.
 *
 * CHỈ dùng khi phiên đã chết THẬT (backend chủ động thu hồi). Lỗi tạm thời (mạng, Redis chập) không được đi lối này —
 * `force_login` xoá cả refresh token 30 ngày.
 */
import {
  captureSessionStamp,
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

/** Việc phải làm lúc hẹn giờ chạy. `defer`: đang có lần đăng nhập giữ khoá — chưa quyết được, hẹn lại (B). */
export type DelayedForceLoginDecision = "force_login" | "reload_home" | "none" | "defer";

/** Trạng thái phiên của tab ĐÚNG LÚC quyết (người gọi đọc rồi đưa vào — hàm quyết định không tự đọc gì). */
export interface DelayedForceLoginNow {
  /** `isApiLoggedOut()` lúc quyết. */
  loggedOut: boolean;
  /** `captureSessionStamp()` lúc quyết: thế hệ của tab + kỷ nguyên đăng nhập dùng chung. */
  session: SessionStamp;
  /**
   * B: có lần đăng nhập nào (bất kỳ tab nào) đang giữ khoá đăng nhập dùng chung (`probeLoginHold`) không — quãng "cookie
   * mới có thể đã áp, kỷ nguyên mới CHƯA ghi". Không đọc được ⇒ `false` (giới hạn, xem `clearAuthAndScheduleForceLogin`).
   */
  loginPending: boolean;
}

/**
 * Quyết định — hàm THUẦN. `stamp` là dấu phiên tham chiếu: chụp NGAY SAU bước dọn (hẹn giờ), hoặc lúc GỬI yêu cầu (bước
 * kiểm trước khi dọn, A). Bốn luật, ĐÚNG thứ tự, cộng một luật hoãn đứng ngay trước bước phá:
 *
 *  1. Cờ chặn request đã TẮT ⇒ `none`. Chỉ một lối đăng nhập (`markAuthenticatedSession`) mở lại cờ cho tab này: chính
 *     tab đã có phiên sống lại. Tải lại / `force_login` lúc này là cắt ngang người dùng (hoặc xoá phiên vừa mở). Luật này
 *     đứng TRƯỚC luật 2: đăng nhập lại trong chính tab cũng ghi kỷ nguyên mới.
 *  2. Kỷ nguyên đăng nhập CHỨNG MINH có lần đăng nhập khác sau lúc chụp dấu (`stampEpochProvesOtherSession`) ⇒
 *     `reload_home`. Cookie lúc này là của phiên mới (B) ⇒ tải lại toàn trang để tab nhận phiên B; KHÔNG `force_login`
 *     (xoá cookie của B), KHÔNG dọn thêm gì (owner chốt "tự tải lại về trang chủ"). Kỷ nguyên đọc ĐỒNG BỘ từ
 *     `localStorage` ⇒ thấy lần đăng nhập ở tab khác kể cả khi tab này CHƯA xử lý sự kiện `storage`. Luật này đứng TRƯỚC
 *     luật 3: tab đã xử lý sự kiện `storage` thì thế hệ cũng đổi.
 *  3. Thế hệ của tab đổi mà KHÔNG có bằng chứng đăng nhập khác ⇒ `none`. Đó là một lần dọn MỚI HƠN trong chính tab (vd hai
 *     sự kiện thu hồi liên tiếp): hẹn giờ của lần dọn ấy sẽ tự quyết. Nếu ở đây tải lại `/` thì trang rời đi trước khi hẹn
 *     giờ sau kịp `force_login` ⇒ cookie của phiên đã thu hồi không được xoá ⇒ F127 quay lại.
 *  4. (B, lượt 3) Đang có lần đăng nhập giữ khoá ⇒ `defer`: cookie có thể đã là của lần đăng nhập ấy mà kỷ nguyên chưa ghi
 *     (luật 2 chưa thấy). Đứng SAU ba luật trên — chúng không phá gì nên không cần chờ — và ngay TRƯỚC bước phá duy nhất.
 *  5. Còn lại (dấu còn hiệu lực, tab vẫn đăng xuất, không ai đang đăng nhập) ⇒ `force_login`.
 *
 * Giới hạn (giữ như lượt 1, không tệ hơn trước bản vá): kỷ nguyên "không biết" (storage bị chặn) — lúc chụp dấu HOẶC lúc
 * quyết — thì luật 2 không chứng minh được gì ⇒ rơi xuống luật 3 / 5: lần đăng nhập ở TAB KHÁC không để lại dấu nào ở tab
 * này ⇒ vẫn `force_login`. Kỷ nguyên MẤT (`epoch: null` lúc quyết) cũng không phải bằng chứng (R48).
 */
export function decideDelayedForceLogin(
  stamp: SessionStamp,
  now: DelayedForceLoginNow,
): DelayedForceLoginDecision {
  if (!now.loggedOut) return "none";
  if (stampEpochProvesOtherSession(stamp, now.session.epoch)) return "reload_home";
  if (stamp.generation !== now.session.generation) return "none";
  if (now.loginPending) return "defer";
  return "force_login";
}

/** B: đang có lần đăng nhập giữ khoá ⇒ hẹn quyết lại sau chừng này. */
export const LOGIN_PENDING_RECHECK_MS = 500;

/**
 * B: nắp tổng thời gian hoãn, tính từ lần hoãn ĐẦU TIÊN = hạn của khoá đăng nhập (`LOGIN_HOLD_TTL_MS`, 60 s). Một khoá bị
 * bỏ rơi (tab đăng nhập chết giữa chừng) tự hết hạn trong quãng này ⇒ lần quyết sau đó đi tiếp bình thường. Tới nắp mà khoá
 * VẪN còn (các lần đăng nhập nối nhau) ⇒ `reload_home`, KHÔNG BAO GIỜ `force_login` mù.
 */
export const LOGIN_PENDING_DEFER_CAP_MS = LOGIN_HOLD_TTL_MS;

export interface ScheduleForceLoginOptions {
  /**
   * A: dấu phiên chụp NGAY TRƯỚC khi gửi yêu cầu mà phản hồi của nó dẫn tới đây (`sendSecureAccountRequest`). Có dấu này
   * ⇒ quyết bằng nó TRƯỚC khi dọn (xem `clearAuthAndScheduleForceLogin`).
   */
  sentStamp?: SessionStamp;
}

function readNow(loginPending: boolean): DelayedForceLoginNow {
  return { loggedOut: isApiLoggedOut(), session: captureSessionStamp(), loginPending };
}

/** Rời trang theo quyết định — tải TOÀN trang (gán `window.location.href`). */
function leaveFor(decision: "force_login" | "reload_home"): void {
  window.location.href =
    decision === "force_login" ? buildLoginRedirect(null, { forceLogin: true }) : SESSION_SWITCH_RELOAD_PATH;
}

/**
 * A: được dọn phiên của tab không, xét theo dấu lúc GỬI. CÙNG bốn luật (không chép lại), chỉ khác nguồn của "cờ chặn":
 * phản hồi vừa nói phiên lúc gửi đã chết, nên tab còn ở ĐÚNG thế hệ lúc gửi thì coi như đã đăng xuất (luật 1 không áp);
 * thế hệ đã đổi mà cờ tắt ⇒ tab đã mở phiên khác sau lúc gửi ⇒ luật 1. `loginPending: false`: bước này chỉ dọn state của
 * tab, không phá cookie — khoá đăng nhập chỉ cần hỏi ngay trước `force_login` (hẹn giờ).
 *
 *  - `reload_home` (tab khác đã đăng nhập sau lúc gửi): KHÔNG dọn, tải lại `/` NGAY — cookie là của phiên mới; chờ thêm chỉ
 *    để tab tiếp tục gửi request dưới giao diện của phiên cũ.
 *  - `none` (lần dọn khác trong tab đã xảy ra sau lúc gửi — socket báo thu hồi; hoặc tab đã mở phiên mới): KHÔNG dọn,
 *    KHÔNG hẹn giờ — hẹn giờ của lần dọn ấy tự quyết.
 */
function mayCleanUpFor(sentStamp: SessionStamp): boolean {
  const session = captureSessionStamp();
  const decision = decideDelayedForceLogin(sentStamp, {
    loggedOut: isApiLoggedOut() || session.generation === sentStamp.generation,
    session,
    loginPending: false,
  });
  if (decision === "reload_home") {
    leaveFor("reload_home");
    return false;
  }
  if (decision === "none") {
    console.warn("[delayed-force-login] Session changed before the response arrived; not cleaning up again");
    return false;
  }
  return true;
}

/** B: đọc khoá đăng nhập; chọn kho MỘT lần cho mỗi lần hẹn (chỉ khi cần — `selectJournalStore` mở kết nối mới mỗi lần). */
function createLoginHoldReader(): () => Promise<boolean> {
  let store: Promise<JournalStore | null> | null = null;
  return async () => {
    if (store === null) store = selectJournalStore().catch(() => null);
    return (await probeLoginHold(await store)) === "held";
  };
}

async function decideWhenDue(
  stamp: SessionStamp,
  readLoginPending: () => Promise<boolean>,
  deferredSince: number | null,
): Promise<void> {
  let decision = decideDelayedForceLogin(stamp, readNow(false));
  if (decision === "force_login") {
    // B: chỉ bước PHÁ mới cần hỏi khoá. Đọc khoá TRƯỚC, đọc lại trạng thái phiên SAU (`readNow` dưới đây): khoá "free" mà
    // lần đăng nhập đã xong ⇒ kỷ nguyên mới đã ghi trước khi gỡ khoá (`login-hold.ts`, `commit`) ⇒ luật 2 thấy.
    const loginPending = await readLoginPending();
    decision = decideDelayedForceLogin(stamp, readNow(loginPending));
  }
  if (decision === "defer") {
    const since = deferredSince ?? Date.now();
    if (Date.now() - since >= LOGIN_PENDING_DEFER_CAP_MS) {
      console.warn("[delayed-force-login] Login still in progress at the defer cap; reloading instead of force_login");
      leaveFor("reload_home");
      return;
    }
    window.setTimeout(() => {
      void decideWhenDue(stamp, readLoginPending, since);
    }, LOGIN_PENDING_RECHECK_MS);
    return;
  }
  if (decision === "none") {
    console.warn("[delayed-force-login] Session changed during the logout delay; skipping force_login redirect");
    return;
  }
  leaveFor(decision);
}

/**
 * Dọn phiên NGAY rồi hẹn giờ rời trang theo `decideDelayedForceLogin`.
 *
 *  0. (A, chỉ khi có `options.sentStamp`) Quyết bằng dấu lúc GỬI trước khi đụng vào gì (`mayCleanUpFor`): tab khác đã đăng
 *     nhập ⇒ tải lại `/`, không dọn; lần dọn khác / phiên mới trong tab ⇒ thôi. Thiếu bước này, phản hồi về sau khi B đã
 *     đăng nhập sẽ dọn tab rồi chụp dấu MANG kỷ nguyên B ⇒ hết 2 s dấu vẫn "khớp" ⇒ `force_login` xoá cookie của B.
 *  1. `clearClientAuthState()`: bật cờ chặn request (mọi request, kể cả refresh chủ động, dừng ngay trong quãng chờ), sang
 *     thế hệ mới (mọi việc đang chờ của phiên vừa chết bị bỏ qua), dọn store.
 *  2. Chụp dấu phiên NGAY SAU bước dọn, không trước — và cũng KHÔNG dùng lại dấu lúc gửi: chính bước dọn sang thế hệ mới.
 *     Dấu mang thế hệ cũ thì lúc hẹn giờ chạy luôn rơi vào luật 3 ⇒ không bao giờ `force_login` ⇒ F127 quay lại (proxy
 *     thấy `access_token` còn hạn, giữ người dùng ở dashboard). Dấu sau bước dọn ĐÚNG vì bước 0 đã chứng minh, ngay lúc
 *     dọn, chưa có lần đăng nhập nào sau lúc gửi (Codex Q-1 ý 1: dấu ban đầu đúng thì bốn luật đúng).
 *  3. Hẹn giờ: đọc trạng thái phiên LÚC ĐÓ rồi làm đúng việc hàm quyết định trả về. `force_login` ⇒ hỏi khoá đăng nhập
 *     trước (B); có khoá ⇒ quyết lại mỗi `LOGIN_PENDING_RECHECK_MS`, tối đa `LOGIN_PENDING_DEFER_CAP_MS` rồi `reload_home`.
 *
 * Hệ quả: hai lần gọi liên tiếp (vd hai sự kiện thu hồi, hoặc socket báo thu hồi đúng lúc màn hình "Bảo mật tài khoản"
 * nhận kết quả) ⇒ lần dọn thứ hai sang thế hệ mới ⇒ hẹn giờ thứ nhất rơi vào luật 3 ⇒ chỉ hẹn giờ sau rời trang, đúng
 * MỘT lần. Màn hình nhận kết quả SAU khi socket đã dọn ⇒ bước 0 trả "thôi" ⇒ chỉ hẹn giờ của socket rời trang.
 *
 * Giới hạn của B (ghi nhận, không đo được ở đây):
 *  - Không đọc được khoá (không có kho nhật ký, kho hỏng, JSON hỏng) ⇒ coi như không ai đang đăng nhập ⇒ `force_login` như
 *    trước bản vá — cùng loại với "storage bị chặn" ở trên.
 *  - Lần đăng nhập BẮT ĐẦU (giành khoá) sau lúc đọc khoá: lệnh điều hướng `force_login` của tab này đã đi trước; chỉ còn
 *    đua nếu phản hồi đăng nhập (đặt cookie B) về TRƯỚC phản hồi của proxy (xoá cookie) — đăng nhập phải qua giành khoá +
 *    kiểm mật khẩu nên chậm hơn nhiều; không đóng được hẳn mà không bắt mọi lần đăng nhập chờ tab này.
 *  - Lan truyền `localStorage` giữa tiến trình của trình duyệt (kho nhật ký `localStorage`) có độ trễ — giả định sẵn có của
 *    cả lớp phối hợp, không riêng bản vá này.
 */
export function clearAuthAndScheduleForceLogin(delayMs: number, options: ScheduleForceLoginOptions = {}): void {
  if (options.sentStamp && !mayCleanUpFor(options.sentStamp)) return;
  if (isApiLoggedOut()) return;
  clearClientAuthState();
  const stamp = captureSessionStamp();
  const readLoginPending = createLoginHoldReader();
  window.setTimeout(() => {
    void decideWhenDue(stamp, readLoginPending, null);
  }, delayMs);
}
