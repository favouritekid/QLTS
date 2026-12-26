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
 *     request, ghi dấu "người đang hiện" (việc 1 lượt 2, I16 — tài liệu sau ở
 *     chế độ chuyển phiên và báo đã chuyển tài khoản), CHE màn hình (R49 —
 *     trang cũ còn hiện tới khi trang mới vẽ xong), rồi tải tài liệu mới ở
 *     `/login?force_login=true` — trang kiểm phiên của lớp đầu web (việc 1: lớp
 *     đầu web không xoá cookie nào ⇒ phiên mới còn sống thì về trang chủ theo
 *     vai của người mới). KHÔNG `clearClientAuthState` (store được persist
 *     chung — xoá ở đây là xoá luôn người dùng mà tab kia vừa lưu). Q-4: cờ
 *     chặn request bật TRƯỚC bước 1, để `SocketHandler` (nghe bước 1) không
 *     dựng socket cho người mới.
 *
 * 🔴 R48 / Codex Q2 + F5: kỷ nguyên MẤT (`localStorage.clear()` ⇒ `key ===
 * null`; `removeItem` ⇒ `newValue === null`) KHÔNG phải một lần đăng nhập.
 * Cùng quy tắc với `epochProvesOtherSession`: chỉ một giá trị MỚI do lần đăng
 * nhập đã xong ghi ra mới là bằng chứng. Nên ở đây KHÔNG sang thế hệ mới —
 * sang thế hệ là bỏ im lặng mọi việc đang chờ của tab (kể cả 401 thật của
 * phiên đang sống) như thể đã đổi phiên.
 */
import {
  bumpAuthGeneration,
  LOGIN_EPOCH_KEY,
  parseLoginEpoch,
  setApiLoggedOut,
} from "@/lib/api/session-flags";
import { coverScreenForSessionSwitch } from "@/lib/auth/session-switch-cover";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";
import { rememberShownUserFromStore } from "@/lib/auth/session-switch-notice";
import { useAuthStore } from "@/lib/stores/auth.store";
import { clearConsultationDrafts } from "@/lib/stores/consultation-draft.store";

export function handleLoginEpochStorageEvent(event: StorageEvent): void {
  // `key === null` ⇒ tab khác gọi `localStorage.clear()`: kỷ nguyên MẤT, không
  // phải đăng nhập mới (R48) ⇒ không làm gì.
  if (event.key === null) return;
  if (event.key !== LOGIN_EPOCH_KEY) return;
  // `removeItem` ⇒ cũng chỉ là MẤT.
  if (event.newValue === null) return;
  if (event.oldValue === event.newValue) return;

  // Q-4 (Codex rà phần chênh lần 3): quyết "người KHÁC" và bật cờ chặn request
  // TRƯỚC khi sang thế hệ mới. Sang thế hệ là tín hiệu cho `SocketHandler` dựng
  // socket cho phiên mới; nó chỉ dựng khi cờ chặn TẮT. Cờ đã bật từ trước ⇒ mọi
  // người nghe thế hệ — kể cả người nghe chạy đồng bộ — đều thấy "người khác,
  // không dựng": listener nghiệp vụ không được nhận dữ liệu của người mới trên
  // trang cũ trong lúc chờ tải lại.
  const switchesUser = loginSwitchesShownUser(event.newValue);
  if (switchesUser) setApiLoggedOut(true);

  bumpAuthGeneration();

  if (switchesUser) {
    // I16: dấu "người đang hiện" có TRƯỚC lúc điều hướng (kho chưa bị dọn ở đây).
    rememberShownUserFromStore();
    // Kho ghi dở chỉ của tab này (khác kho người dùng dùng chung giữa các tab) nên xoá tại chỗ được: ghi chú của người cũ
    // không được nằm lại, và không được gửi bằng cookie của người mới. Không bao giờ ném.
    clearConsultationDrafts();
    // R49: che TRƯỚC khi điều hướng — dữ liệu người cũ không còn thấy được
    // trong lúc chờ trang mới.
    coverScreenForSessionSwitch();
    window.location.href = buildLoginRedirect(null, { forceLogin: true });
  }
}

/**
 * Lần đăng nhập ghi `newValue` là của người KHÁC người tab này đang hiển thị
 * không. Không biết (không có `window`, kỷ nguyên rác, thiếu `u`, store hỏng,
 * store chưa có người) ⇒ `false` — như bản trước: chỉ sang thế hệ mới.
 */
function loginSwitchesShownUser(newValue: string): boolean {
  if (typeof window === "undefined") return false;
  const next = parseLoginEpoch(newValue);
  if (!next.known || next.userId === null) return false;
  let shownUserId: unknown;
  try {
    shownUserId = useAuthStore.getState().user?.id;
  } catch {
    return false;
  }
  return typeof shownUserId === "number" && shownUserId !== next.userId;
}

/** Cài một lần cho mỗi tab (`app/providers.tsx`). Trả hàm gỡ. */
export function installLoginEpochListener(): () => void {
  if (typeof window === "undefined") return () => undefined;
  window.addEventListener("storage", handleLoginEpochStorageEvent);
  return () => window.removeEventListener("storage", handleLoginEpochStorageEvent);
}
