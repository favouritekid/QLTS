// src/lib/auth/login-exchange.ts
/**
 * MỘT đường cho mọi lần gửi thông tin đăng nhập có thể mở phiên (gói C R41 +
 * R42, owner 28-11-2026): `POST /auth/login` và `POST /auth/verify-mfa`.
 *
 * Trình tự (mỗi bước có lý do riêng, đừng đảo):
 *  1. Giành khoá đăng nhập dùng chung (`login-hold.ts`) — mọi refresh đang bay
 *     ở mọi tab xong trước, không refresh mới nào mở trong lúc đăng nhập
 *     (Codex E2). Hết giờ chờ, hoặc CÓ kho mà lỗi (R48 / Codex Q3 + F4) ⇒
 *     KHÔNG gửi (fail-closed, `LoginBlockedError`).
 *  2. Gửi, có `timeout` ngắn hơn hạn khoá.
 *  3. Không mở phiên (lỗi, hoặc mới tới bước MFA) ⇒ gỡ khoá, nhật ký như cũ.
 *  4. `commit`: TRONG mutex, khoá còn là của mình ⇒ ghi kỷ nguyên đăng nhập
 *     mới (kèm id người dùng) + dọn nhật ký (`login-success`). Khoá đã mất ⇒
 *     callback về muộn của một lần đăng nhập cũ: KHÔNG mở phiên (Codex Z2).
 *  5. Mở phiên trong tab (`markAuthenticatedSession`: thế hệ mới + bỏ chặn),
 *     rồi chụp DẤU PHIÊN của lần đăng nhập này: thế hệ của tab + ĐÚNG kỷ
 *     nguyên mà bước 4 vừa ghi (R48).
 *  6. Kiểm danh tính `/users/me` ↔ người dùng vừa đăng nhập.
 *     🔴 R48 / Codex Q1: phản hồi `/users/me` có thể về SAU một lần đăng nhập
 *     khác (tab khác, cookie đã là của người khác). Nên NGAY SAU `await` phải
 *     kiểm lại dấu phiên; đã đổi ⇒ BỎ kết quả: không mở phiên, KHÔNG đăng xuất
 *     (lần đăng nhập mới hơn tự kiểm danh tính của nó). Chỉ khi dấu còn nguyên:
 *     lệch ⇒ dọn state client + tải tài liệu mới ở trang kiểm phiên
 *     (`force_login` — việc 1: lớp đầu web KHÔNG xoá cookie nào; cookie đang
 *     là của người khác còn sống ⇒ trang chủ của người ấy). Việc 1 lượt 2
 *     (lối hỏng b): ghi dấu "người đang hiện" = người VỪA đăng nhập TRƯỚC khi
 *     rời trang ⇒ tài liệu sau ở chế độ chuyển phiên (không tin kho chung) và
 *     Hồ sơ báo "Phiên đăng nhập đã chuyển sang tài khoản khác."; không kiểm
 *     được ⇒ coi như đăng nhập hỏng: dọn state client, báo lỗi chung.
 *     Danh tính khớp ⇒ ghi mốc throttle của hook làm mới chủ động (gói socket
 *     sau đăng nhập, 11-12-2026): token vừa cấp còn mới, không cần POST
 *     `/auth/refresh` ngay khi trang dashboard mount.
 *  7. Người gọi (`hooks/useAuth.ts`) kiểm lại dấu phiên MỘT LẦN NỮA ngay trước
 *     `setAuth` (`assertLoginResultCurrent`) — giữa lúc hàm này trả về và lúc
 *     `onSuccess` chạy vẫn còn những lần chờ của React Query.
 */
import type { LoginResponse } from "@/types/api.types";
import {
  acquireLoginHold,
  LOGIN_REQUEST_TIMEOUT_MS,
} from "@/lib/api/refresh-coordination/login-hold";
import {
  getAuthGeneration,
  isStaleSessionStamp,
  markAuthenticatedSession,
  writeNewLoginEpoch,
  writeThrottleAt,
  type SessionStamp,
} from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import {
  compareSessionIdentity,
  hardLogoutSessionMismatch,
} from "@/lib/auth/session-identity";
import { rememberShownUser } from "@/lib/auth/session-switch-notice";

export type LoginBlockedReason =
  | "lock-timeout"
  | "store-error"
  | "hold-lost"
  | "session-changed"
  | "identity-mismatch"
  | "identity-unknown";

/**
 * Đăng nhập bị chặn ở phía client. Không phải `AxiosError` ⇒ form đăng nhập
 * hiện câu lỗi chung có sẵn ("Đã xảy ra lỗi. Vui lòng thử lại.").
 */
export class LoginBlockedError extends Error {
  constructor(readonly reason: LoginBlockedReason) {
    super(`Đăng nhập bị chặn: ${reason}`);
    this.name = "LoginBlockedError";
  }
}

export interface LoginExchangeDeps {
  /** `GET /api/users/me` bằng cookie hiện tại; trả thân phản hồi, lỗi thì ném. */
  fetchMe: () => Promise<unknown>;
  /** Chạy NGAY TRƯỚC khi mở phiên trong tab (vd dọn cache React Query của phiên cũ). */
  onSessionCommitted?: () => void;
}

/** Dấu phiên của từng kết quả đăng nhập đã mở phiên (cho bước 7). */
const loginStamps = new WeakMap<object, SessionStamp>();

/**
 * Bước 7: kết quả đăng nhập này còn thuộc phiên hiện tại không? Ném
 * `LoginBlockedError("session-changed")` khi không — kể cả khi không tìm thấy
 * dấu (kết quả không đi qua `performLoginExchange`): fail-closed.
 */
export function assertLoginResultCurrent(response: LoginResponse): void {
  const stamp = loginStamps.get(response);
  if (!stamp || isStaleSessionStamp(stamp)) {
    throw new LoginBlockedError("session-changed");
  }
}

export async function performLoginExchange(
  send: (opts: { timeout: number }) => Promise<LoginResponse>,
  deps: LoginExchangeDeps,
): Promise<LoginResponse> {
  const acquired = await acquireLoginHold();
  if (acquired.status === "timeout") throw new LoginBlockedError("lock-timeout");
  if (acquired.status === "error") throw new LoginBlockedError("store-error");
  const hold = acquired.status === "held" ? acquired.hold : null;

  let response: LoginResponse;
  try {
    response = await send({ timeout: LOGIN_REQUEST_TIMEOUT_MS });
  } catch (error) {
    await hold?.release();
    throw error;
  }

  // Mới qua bước mật khẩu, còn chờ MFA: backend CHƯA cấp cookie phiên.
  if (response.mfa_required && response.mfa_token) {
    await hold?.release();
    return response;
  }

  const userId = typeof response.user?.id === "number" ? response.user.id : null;
  let epoch: string | null;
  if (hold) {
    const committed = await hold.commit(userId);
    if (committed.status !== "committed") throw new LoginBlockedError("hold-lost");
    epoch = committed.epoch;
  } else {
    // Trình duyệt không có kho nhật ký nào ⇒ không refresh nào POST được ⇒
    // không có gì để xếp thứ tự với; ghi kỷ nguyên best-effort để tab khác vẫn
    // thấy đổi phiên.
    epoch = writeNewLoginEpoch(userId);
  }

  deps.onSessionCommitted?.();
  markAuthenticatedSession();
  // Ghi kỷ nguyên hỏng (storage chặn) ⇒ không biết kỷ nguyên ⇒ chỉ còn so thế
  // hệ của tab (đúng quy tắc của `isStaleSessionStamp`).
  const stamp: SessionStamp = {
    generation: getAuthGeneration(),
    epoch: epoch !== null ? { known: true, epoch, userId } : { known: false },
  };

  let me: unknown;
  try {
    me = await deps.fetchMe();
  } catch {
    me = undefined;
  }
  // 🔴 R48 / Codex Q1: kiểm lại dấu NGAY SAU lần chờ, TRƯỚC mọi quyết định.
  if (isStaleSessionStamp(stamp)) throw new LoginBlockedError("session-changed");

  const verdict = compareSessionIdentity(me, userId);
  if (verdict === "mismatch") {
    rememberShownUser(userId);
    hardLogoutSessionMismatch();
    throw new LoginBlockedError("identity-mismatch");
  }
  if (verdict === "unknown") {
    clearClientAuthState();
    throw new LoginBlockedError("identity-unknown");
  }
  // Đăng nhập vừa cấp một access token MỚI, cùng loại bằng chứng mà `refresh.ts`
  // ghi mốc sau POST thành công. Ghi mốc ở đây (CHỈ khi danh tính đã khớp) để
  // hook làm mới chủ động không POST `/auth/refresh` ngay sau đăng nhập — lượt
  // refresh ấy đổi cookie đúng lúc socket đang bắt tay bằng cookie cũ. Mốc này
  // chỉ dành cho hook chủ động; phần tự lành của socket KHÔNG đọc nó.
  // Không ghi ở các lối bị chặn phía trên (MFA chưa xong, hold-lost,
  // session-changed, mismatch, unknown): lối nào không mở phiên thì không có
  // token nào để "vừa làm mới".
  writeThrottleAt(Date.now());
  loginStamps.set(response, stamp);
  return response;
}
