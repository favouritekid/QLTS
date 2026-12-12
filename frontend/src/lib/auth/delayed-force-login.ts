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
 * CHỈ dùng khi phiên đã chết THẬT (backend chủ động thu hồi / đã xoá cookie). Lỗi tạm thời (mạng, Redis chập) không được
 * đi lối này — `force_login` xoá cả refresh token 30 ngày.
 */
import {
  captureSessionStamp,
  isApiLoggedOut,
  stampEpochProvesOtherSession,
  type SessionStamp,
} from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { SESSION_SWITCH_RELOAD_PATH } from "@/lib/auth/login-epoch-listener";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";

/** Việc phải làm lúc hẹn giờ chạy. */
export type DelayedForceLoginDecision = "force_login" | "reload_home" | "none";

/** Trạng thái phiên của tab ĐÚNG LÚC hẹn giờ chạy (người gọi đọc rồi đưa vào — hàm quyết định không tự đọc gì). */
export interface DelayedForceLoginNow {
  /** `isApiLoggedOut()` lúc hẹn giờ chạy. */
  loggedOut: boolean;
  /** `captureSessionStamp()` lúc hẹn giờ chạy: thế hệ của tab + kỷ nguyên đăng nhập dùng chung. */
  session: SessionStamp;
}

/**
 * Quyết định lúc hẹn giờ chạy — hàm THUẦN. `stamp` là dấu phiên chụp NGAY SAU bước dọn. Bốn luật, ĐÚNG thứ tự:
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
 *  4. Còn lại (dấu còn hiệu lực, tab vẫn đăng xuất) ⇒ `force_login`: không ai đăng nhập lại trong quãng chờ.
 *
 * Giới hạn (giữ như lượt 1, không tệ hơn trước bản vá): kỷ nguyên "không biết" (storage bị chặn) — lúc chụp dấu HOẶC lúc
 * hẹn giờ chạy — thì luật 2 không chứng minh được gì ⇒ rơi xuống luật 3 / 4: lần đăng nhập ở TAB KHÁC không để lại dấu nào
 * ở tab này ⇒ vẫn `force_login`. Kỷ nguyên MẤT (`epoch: null` lúc hẹn giờ chạy) cũng không phải bằng chứng (R48).
 */
export function decideDelayedForceLogin(
  stamp: SessionStamp,
  now: DelayedForceLoginNow,
): DelayedForceLoginDecision {
  if (!now.loggedOut) return "none";
  if (stampEpochProvesOtherSession(stamp, now.session.epoch)) return "reload_home";
  if (stamp.generation !== now.session.generation) return "reload_home";
  return "force_login";
}

/**
 * Dọn phiên NGAY rồi hẹn giờ rời trang theo `decideDelayedForceLogin`.
 *
 *  1. `clearClientAuthState()` ĐẦU TIÊN: bật cờ chặn request (mọi request, kể cả refresh chủ động, dừng ngay trong quãng
 *     chờ), sang thế hệ mới (mọi việc đang chờ của phiên vừa chết bị bỏ qua), dọn store.
 *  2. Chụp dấu phiên NGAY SAU bước dọn, không trước: chính bước dọn sang thế hệ mới. Chụp trước thì dấu mang thế hệ cũ,
 *     lúc hẹn giờ chạy luôn rơi vào luật 3 ⇒ không bao giờ `force_login` ⇒ F127 quay lại (proxy thấy `access_token` còn
 *     hạn, giữ người dùng ở dashboard). Chụp sau thì dấu là của đúng trạng thái "phiên cũ đã dọn, chưa ai đăng nhập lại".
 *  3. Hẹn giờ: đọc trạng thái phiên LÚC ĐÓ rồi làm đúng việc hàm quyết định trả về. Tải lại / điều hướng là tải TOÀN
 *     trang (gán `window.location.href`).
 *
 * Hệ quả: hai lần gọi liên tiếp (vd hai sự kiện thu hồi, hoặc socket báo thu hồi đúng lúc màn hình "Bảo mật tài khoản"
 * nhận kết quả) ⇒ lần dọn thứ hai sang thế hệ mới ⇒ hẹn giờ thứ nhất rơi vào luật 3 ⇒ chỉ hẹn giờ sau rời trang, đúng
 * MỘT lần.
 */
export function clearAuthAndScheduleForceLogin(delayMs: number): void {
  clearClientAuthState();
  const stamp = captureSessionStamp();
  window.setTimeout(() => {
    const decision = decideDelayedForceLogin(stamp, {
      loggedOut: isApiLoggedOut(),
      session: captureSessionStamp(),
    });
    if (decision === "force_login") {
      window.location.href = buildLoginRedirect(null, { forceLogin: true });
      return;
    }
    if (decision === "reload_home") {
      window.location.href = SESSION_SWITCH_RELOAD_PATH;
      return;
    }
    console.warn("[delayed-force-login] Session changed during the logout delay; skipping force_login redirect");
  }, delayMs);
}
