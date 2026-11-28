// src/lib/auth/login-exchange.ts
/**
 * MỘT đường cho mọi lần gửi thông tin đăng nhập có thể mở phiên (gói C R41 +
 * R42, owner 28-11-2026): `POST /auth/login` và `POST /auth/verify-mfa`.
 *
 * Trình tự (mỗi bước có lý do riêng, đừng đảo):
 *  1. Giành khoá đăng nhập dùng chung (`login-hold.ts`) — mọi refresh đang bay
 *     ở mọi tab xong trước, không refresh mới nào mở trong lúc đăng nhập
 *     (Codex E2). Hết giờ chờ ⇒ KHÔNG gửi (fail-closed, `LoginBlockedError`).
 *  2. Gửi, có `timeout` ngắn hơn hạn khoá.
 *  3. Không mở phiên (lỗi, hoặc mới tới bước MFA) ⇒ gỡ khoá, nhật ký như cũ.
 *  4. `commit`: TRONG mutex, khoá còn là của mình ⇒ ghi kỷ nguyên đăng nhập
 *     mới (kèm id người dùng) + dọn nhật ký (`login-success`). Khoá đã mất ⇒
 *     callback về muộn của một lần đăng nhập cũ: KHÔNG mở phiên (Codex Z2).
 *  5. Mở phiên trong tab (`markAuthenticatedSession`: thế hệ mới + bỏ chặn).
 *  6. Kiểm danh tính `/users/me` ↔ người dùng vừa đăng nhập. Lệch ⇒ đăng xuất
 *     hẳn (`force_login`). Không kiểm được ⇒ coi như đăng nhập hỏng: dọn state
 *     client, báo lỗi chung, KHÔNG xoá cookie (rất có thể là cookie đúng).
 */
import type { LoginResponse } from "@/types/api.types";
import {
  acquireLoginHold,
  LOGIN_REQUEST_TIMEOUT_MS,
} from "@/lib/api/refresh-coordination/login-hold";
import { markAuthenticatedSession, writeNewLoginEpoch } from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import {
  compareSessionIdentity,
  hardLogoutSessionMismatch,
} from "@/lib/auth/session-identity";

export type LoginBlockedReason =
  | "lock-timeout"
  | "hold-lost"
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

export async function performLoginExchange(
  send: (opts: { timeout: number }) => Promise<LoginResponse>,
  deps: LoginExchangeDeps,
): Promise<LoginResponse> {
  const acquired = await acquireLoginHold();
  if (acquired.status === "timeout") throw new LoginBlockedError("lock-timeout");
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
  if (hold) {
    const committed = await hold.commit(userId);
    if (committed !== "committed") throw new LoginBlockedError("hold-lost");
  } else {
    // Không có kho nhật ký ⇒ không refresh nào POST được ⇒ không có gì để xếp
    // thứ tự với; ghi kỷ nguyên best-effort để tab khác vẫn thấy đổi phiên.
    writeNewLoginEpoch(userId);
  }

  deps.onSessionCommitted?.();
  markAuthenticatedSession();

  let me: unknown;
  try {
    me = await deps.fetchMe();
  } catch {
    me = undefined;
  }
  const verdict = compareSessionIdentity(me, userId);
  if (verdict === "mismatch") {
    hardLogoutSessionMismatch();
    throw new LoginBlockedError("identity-mismatch");
  }
  if (verdict === "unknown") {
    clearClientAuthState();
    throw new LoginBlockedError("identity-unknown");
  }
  return response;
}
