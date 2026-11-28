// src/lib/auth/login-epoch-listener.ts
/**
 * Tab này phản ứng khi TAB KHÁC đăng nhập (gói C R41 / Codex Z1).
 *
 * Kỷ nguyên đăng nhập nằm ở `localStorage` (`qlts_login_epoch`), nên mỗi lần
 * một tab khác đăng nhập xong, trình duyệt phát sự kiện `storage` ở MỌI tab còn
 * lại. Ở đây:
 *  1. Sang thế hệ phiên mới (`bumpAuthGeneration`) ⇒ mọi việc đang chờ của
 *     phiên trước trong tab này (lượt kiểm phiên, lần gửi lại sau refresh) bị
 *     bỏ qua im lặng. Không chặn request: request kế tiếp chạy bằng cookie mới.
 *     Đây là lớp thứ hai bên cạnh việc so kỷ nguyên lúc phản hồi về (sự kiện
 *     `storage` tới bất đồng bộ, phản hồi cũ có thể về trước nó).
 *  2. Lần đăng nhập mới là của NGƯỜI KHÁC so với người tab này đang hiển thị
 *     ⇒ không được tiếp tục hiện người cũ trên cookie của người mới: chặn
 *     request rồi tải lại về `/` (proxy + store đọc lại theo phiên mới). KHÔNG
 *     `force_login` (sẽ xoá cookie hợp lệ của lần đăng nhập vừa xong) và KHÔNG
 *     `clearClientAuthState` (store được persist chung — xoá ở đây là xoá luôn
 *     người dùng mà tab kia vừa lưu).
 */
import {
  bumpAuthGeneration,
  LOGIN_EPOCH_KEY,
  parseLoginEpoch,
  setApiLoggedOut,
} from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";

export function handleLoginEpochStorageEvent(event: StorageEvent): void {
  // `key === null` ⇒ tab khác gọi `localStorage.clear()` — kỷ nguyên cũng mất.
  if (event.key !== null && event.key !== LOGIN_EPOCH_KEY) return;
  if (event.key !== null && event.oldValue === event.newValue) return;

  bumpAuthGeneration();

  if (event.key === null || typeof window === "undefined") return;
  const next = parseLoginEpoch(event.newValue);
  if (!next.known || next.userId === null) return;
  let shownUserId: unknown;
  try {
    shownUserId = useAuthStore.getState().user?.id;
  } catch {
    return;
  }
  if (typeof shownUserId === "number" && shownUserId !== next.userId) {
    setApiLoggedOut(true);
    window.location.href = "/";
  }
}

/** Cài một lần cho mỗi tab (`app/providers.tsx`). Trả hàm gỡ. */
export function installLoginEpochListener(): () => void {
  if (typeof window === "undefined") return () => undefined;
  window.addEventListener("storage", handleLoginEpochStorageEvent);
  return () => window.removeEventListener("storage", handleLoginEpochStorageEvent);
}
