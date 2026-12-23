// src/lib/auth/clear-client-auth-state.ts
/**
 * Dọn state phía CLIENT của một phiên — và chỉ có thế.
 *
 * 🔴 Hàm này KHÔNG đụng tới cookie và KHÔNG đụng tới nhật ký refresh. Đó là
 * ranh giới quan trọng nhất ở đây:
 *
 *  - cookie chỉ do backend đặt / xoá (đăng nhập, `/auth/logout`, làm mới) —
 *    proxy không ghi cookie nào (việc 1);
 *  - nhật ký refresh chỉ được xoá qua `noteSessionTransition()` với một
 *    `ClearTrigger` nói rõ lối thoát nào đã THỰC SỰ hoàn tất.
 *
 * Gộp ba việc đó vào một hàm là cách chắc chắn nhất để `reauth` — lối CỐ Ý giữ
 * cookie refresh — vô tình xoá mất một bản ghi `ambiguous` đang cấm POST.
 *
 * Đồng bộ, không `async`: chỗ gọi quan trọng nhất (`LoginSessionResetGate`) cần
 * bảo đảm store đã sạch TRƯỚC khi `useAuth()` được gọi lần đầu. Một `await` ở
 * giữa là một cửa sổ để `useQuery(["auth","me"])` kịp phát request bằng danh
 * tính của phiên vừa chết.
 */
import {
  bumpAuthGeneration,
  clearThrottleAt,
  setApiLoggedOut,
} from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { clearConsultationDrafts } from "@/lib/stores/consultation-draft.store";
import { rememberShownUserFromStore } from "@/lib/auth/session-switch-notice";

export function clearClientAuthState(): void {
  if (typeof window === "undefined") return;

  // Chặn request TRƯỚC khi dọn store: thứ tự ngược lại để hở một khoảnh khắc
  // mà store đã trống nhưng interceptor vẫn cho request đi.
  setApiLoggedOut(true);
  // R33: sang thế hệ phiên mới — mọi việc đang chờ của phiên vừa dọn (lượt
  // kiểm phiên, lần gửi lại sau refresh) tới muộn sẽ bị bỏ qua, kể cả khi một
  // lần đăng nhập mới đã tắt cờ chặn ở trên.
  bumpAuthGeneration();

  // Việc 1 lượt 2 (I16): ghi dấu "người đang hiện" TRƯỚC khi kho rỗng — trang kế tiếp (có thể là trang chủ của một phiên
  // KHÁC còn sống, vì lớp đầu web không xoá cookie) không tin người trong kho chung và báo nếu đã chuyển tài khoản.
  // Không bao giờ ném.
  rememberShownUserFromStore();

  try {
    useAuthStore.getState().logout();
  } catch {
    // Best-effort: store hỏng thì cờ chặn request ở trên vẫn còn tác dụng.
  }

  // Ghi chú tư vấn đang ghi dở là dữ liệu cá nhân của người học: không để lại cho người dùng kế tiếp của máy này, và không
  // để lượt đang đếm được gửi bằng phiên sau. Không bao giờ ném.
  clearConsultationDrafts();

  // Mốc throttle của phiên cũ không còn nghĩa gì với phiên sau. Giữ lại thì lần
  // đăng nhập kế tiếp bị hoãn refresh chủ động tới 12 phút mà không vì lý do gì.
  clearThrottleAt();
}
