"use client";

/**
 * Việc 1 bước 7 (I14) — hộp thoại "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại." với MỘT nút "Thử lại".
 *
 * Mở khi lệnh đăng xuất chưa được máy chủ xác nhận (`lib/auth/logout-attempt.ts`). Không có nút đóng, Esc không đóng: người
 * dùng đã chủ ý thoát, trang phía sau đã dọn trạng thái đăng nhập. Dựng ở layout dashboard (mọi trang đã đăng nhập).
 */
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { LOGOUT_NOT_CONFIRMED_MESSAGE, retryLogout } from "@/lib/auth/logout-attempt";
import { useLogoutRetry } from "@/lib/stores/logout-retry.store";

export function LogoutNotConfirmedDialog() {
  const open = useLogoutRetry((s) => s.open);
  const sending = useLogoutRetry((s) => s.sending);

  return (
    <AlertDialog open={open}>
      <AlertDialogContent aria-describedby={undefined} onEscapeKeyDown={(event) => event.preventDefault()}>
        <AlertDialogHeader>
          <AlertDialogTitle>{LOGOUT_NOT_CONFIRMED_MESSAGE}</AlertDialogTitle>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <Button type="button" onClick={() => retryLogout()} disabled={sending}>
            Thử lại
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
