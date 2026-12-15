/**
 * Việc 1 lượt 2 (I20 / W4.3 / ĐC1 owner) — khôi phục trạng thái đăng nhập của tab từ `/users/me` trong CHẾ ĐỘ CHUYỂN PHIÊN.
 *
 * Lần dọn phiên trước (`clearClientAuthState`) đã lưu kho chung `user: null` ⇒ tài liệu mới nạp với `isAuthenticated = false`
 * dù lớp đầu web đã cho vào trang (cookie của một phiên còn sống). Không khôi phục thì socket không mở, danh tính không chạy lại.
 *
 * Khôi phục CHỈ khi đủ cả (W4.3), xét theo thứ tự:
 *  1. đang ở chế độ chuyển (ngoài chế độ: như hôm nay — owner D9);
 *  2. cờ chặn request tắt (tab không đang rời phiên);
 *  3. tab chưa đăng nhập;
 *  4. CHÍNH request `/users/me` mang dấu phiên (do bộ chặn đóng lúc gửi) — không rơi về dấu "bây giờ";
 *  5. dấu ấy CHỨNG MINH vẫn là phiên bây giờ (`provesSameSession`: cùng thế hệ tab, kỷ nguyên đọc được, khác rỗng, bằng nhau);
 *  6. kỷ nguyên mang id người dùng;
 *  7. id trả về KHỚP id ấy.
 * Khôi phục = `restoreSession(me)` của kho: KHÔNG sang thế hệ mới, KHÔNG đổi cờ chặn (khác `markAuthenticatedSession` +
 * `setAuth` của lối đăng nhập). Nơi DUY NHẤT gọi `.restoreSession(` (khoá tĩnh RS-i).
 *
 * ĐC1: `useAuth` kích ĐÚNG MỘT lượt `/users/me` có dấu cho cả tài liệu, bất kể bộ đệm (`initialData` của Hồ sơ làm truy vấn
 * "tươi" 5 phút ⇒ observer không tự gọi). Chốt ở CẤP MÔ-ĐUN: `useAuth` có nhiều instance.
 */
import { readStampOnConfig } from "@/lib/api/client";
import { isApiLoggedOut, markAuthenticatedSession, provesSameSession } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

import { compareSessionIdentity } from "./session-identity";
import { isSessionSwitchPending } from "./session-switch-notice";

export function restoreAuthenticatedFromServer(me: User, config: unknown): boolean {
  if (!isSessionSwitchPending()) return false;
  if (isApiLoggedOut()) return false;
  if (useAuthStore.getState().isAuthenticated) return false;
  const stamp = readStampOnConfig(config);
  if (stamp === null) return false;
  if (!provesSameSession(stamp)) return false;
  const expectedUserId = stamp.epoch.known ? stamp.epoch.userId : null;
  if (expectedUserId === null) return false;
  if (compareSessionIdentity(me, expectedUserId) !== "match") return false;
  markAuthenticatedSession();
  useAuthStore.getState().setAuth(me);
  return true;
}

/** Tài liệu cần một lượt `/users/me` để khôi phục? (chế độ chuyển, cờ chặn tắt, chưa đăng nhập) */
export function needsSessionRestore(): boolean {
  return isSessionSwitchPending() && !isApiLoggedOut() && !useAuthStore.getState().isAuthenticated;
}

let kicked = false;

/** Chạy `kick` đúng MỘT lần cho cả tài liệu. Lỗi bị nuốt (lượt kích chỉ là cơ hội khôi phục, không phải điều kiện). */
export function kickSessionRestoreOnce(kick: () => Promise<unknown>): void {
  if (kicked) return;
  kicked = true;
  void kick().catch(() => undefined);
}

/** Chỉ cho test. */
export function _resetSessionRestoreForTests(): void {
  kicked = false;
}
