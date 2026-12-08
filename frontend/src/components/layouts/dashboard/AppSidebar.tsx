// src/components/layouts/dashboard/AppSidebar.tsx
"use client";

import { useUIStore } from "@/lib/stores/ui.store";
import { cn } from "@/lib/utils";
import { BookMarked } from "lucide-react";
import { NavUser } from "./NavUser";
import { NavGroup } from "./NavGroup";
import { RecentPages } from "./RecentPages";
import type { NavigationLink } from "@/types/layout.types";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useNotifications } from "@/hooks/useNotifications";
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation";
import { useFinanceDashboard } from "@/hooks/finance/useFinanceDashboard";
import { Skeleton } from "@/components/ui/skeleton";
import type { NavigationPermission } from "@/hooks/useNavigationPermissions";

/** Câu chữ owner đã duyệt (Q-L2-3, R145). */
export const MENU_LOAD_ERROR_TEXT = "Không tải được menu theo quyền của bạn.";
export const MENU_RETRY_TEXT = "Thử lại";
export const MENU_EMPTY_TEXT = "Tài khoản của bạn chưa được giao mục nào trong menu.";
export const MENU_LOADING_LABEL = "Đang tải menu";
/** Câu chữ owner duyệt 07-12 (phương án A, nguyên văn): tài khoản đang bị buộc đổi mật khẩu — chủ ý, không phải lỗi tải menu. */
export const MENU_PASSWORD_CHANGE_TEXT = "Hãy đổi mật khẩu để mở các chức năng.";

/**
 * Khối trạng thái quyền menu (kế hoạch L2 bản 4 §2.5): `loading` ⇒ khung chờ (không nút) · `error` ⇒ dòng báo + "Thử lại"
 * (gọi `retry()` của hook — đặt lại khoá rồi tải lại) · `password_change_required` ⇒ câu "đổi mật khẩu", KHÔNG nút (403 buộc
 * đổi mật khẩu thì thử lại vẫn 403; đường ra là form ở trang cài đặt tài khoản) · `ready` mà rỗng ⇒ câu "chưa có mục"
 * (không nút) · `idle` ⇒ trống.
 */
function MenuPermissionStatus({
  permission,
  isEmpty,
  isCollapsed,
  onRetry,
}: {
  permission: NavigationPermission;
  isEmpty: boolean;
  isCollapsed: boolean;
  onRetry: () => void;
}) {
  if (permission.status === "loading") {
    return (
      <div role="status" aria-label={MENU_LOADING_LABEL} className="space-y-2 px-1 py-2">
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-full" />
      </div>
    );
  }
  if (permission.status === "error") {
    return (
      <div role="alert" className="space-y-2 px-1 py-2 text-sm">
        {!isCollapsed && <p className="text-muted-foreground">{MENU_LOAD_ERROR_TEXT}</p>}
        <Button type="button" variant="outline" size="sm" onClick={onRetry} aria-label={MENU_RETRY_TEXT}>
          {MENU_RETRY_TEXT}
        </Button>
      </div>
    );
  }
  if (permission.status === "password_change_required") {
    // Thu gọn: không đủ chỗ cho câu ⇒ chỉ đọc được bằng trình đọc màn hình (`sr-only`), không nút nào.
    return (
      <div role="status" className="px-1 py-2 text-sm">
        <p className={isCollapsed ? "sr-only" : "text-muted-foreground"}>{MENU_PASSWORD_CHANGE_TEXT}</p>
      </div>
    );
  }
  if (permission.status === "ready" && isEmpty && !isCollapsed) {
    return <p className="px-1 py-2 text-sm text-muted-foreground">{MENU_EMPTY_TEXT}</p>;
  }
  return null;
}

/** Huy hiệu theo `href` (không theo tên nhóm — L2). */
export const NOTIFICATIONS_HREF = "/notifications";
export const PENDING_PAYMENTS_HREF = "/finance/invoices";
const FINANCE_HREF = "/finance";

const AppTitle = ({ isCollapsed }: { isCollapsed: boolean }) => (
  <TooltipProvider delayDuration={0}>
    <div className="flex h-16 items-center gap-2 border-b px-3">
      {isCollapsed ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="icon" asChild className="flex-shrink-0 h-11 w-11" aria-label="QLTS - Trang chủ">
              <Link href="/dashboard">
                <BookMarked className="h-6 w-6" />
              </Link>
            </Button>
          </TooltipTrigger>
          <TooltipContent
            side="right"
            className="bg-popover text-popover-foreground border shadow-md"
          >
            QLTS
          </TooltipContent>
        </Tooltip>
      ) : (
        <>
          <Button variant="ghost" size="icon" asChild className="flex-shrink-0" aria-label="QLTS - Trang chủ">
            <Link href="/dashboard">
              <BookMarked className="h-6 w-6" />
            </Link>
          </Button>
          <h1
            className={cn(
              "text-lg font-bold font-display transition-opacity duration-300",
              isCollapsed ? "w-0 opacity-0" : "opacity-100"
            )}
          >
            QLTS
          </h1>
        </>
      )}
    </div>
  </TooltipProvider>
);

export function AppSidebar() {
  const { isSidebarCollapsed } = useUIStore();
  // Lượt L2: MỘT chuỗi lọc — vai → cờ máy chủ (F238) → quyền máy chủ (`useVisibleNavigation`); chưa `ready` ⇒ không mục nào.
  const { navigation, permission, retry } = useVisibleNavigation();

  // Số chưa đọc CHỈ tải khi danh sách ĐÃ LỌC có mục "Thông báo của tôi" (theo `href`, đúng mẫu `hasFinanceAccess` dưới đây):
  // menu chưa `ready` / lỗi ⇒ danh sách rỗng ⇒ không gọi; vai bị máy chủ bỏ mục này (vd. Cộng tác viên) ⇒ không gọi
  // `/api/notifications` (gói 403 chuông, owner 08-12). Thanh dưới di động dùng CHUNG khoá truy vấn này ⇒ chặn ở cả hai nơi.
  const hasNotificationsAccess = navigation.some((group) =>
    group.items.some((item) => item.href === NOTIFICATIONS_HREF),
  );
  const { data: notificationsData } = useNotifications(
    {
      page: 1,
      page_size: 1, // We only need the count, not the notifications
      unread_only: true,
    },
    { enabled: hasNotificationsAccess },
  );

  // Số tài chính chỉ tải khi danh sách ĐÃ LỌC có mục tài chính — theo `href`, KHÔNG theo tên nhóm (L2: đổi tên nhóm sang
  // tiếng Việt từng âm thầm làm mất huy hiệu).
  const hasFinanceAccess = navigation.some((group) => group.items.some((item) => item.href === FINANCE_HREF));
  const { data: financeStats } = useFinanceDashboard({ enabled: hasFinanceAccess });

  const unreadCount = notificationsData?.unread_count || 0;
  const pendingPaymentsCount = financeStats?.pending_payments_count || 0;

  // Huy hiệu số gắn theo `href` của mục (ở nhóm nào cũng được):
  //  - "/notifications" ⇒ số thông báo chưa đọc;
  //  - "/finance/invoices" ("Thu học phí", H8) ⇒ số phiếu thanh toán chờ duyệt (trước gắn vào "/finance/payments" — mục đã
  //    rời menu nên số không bao giờ hiện, L1).
  const badgeByHref: Record<string, number> = {
    [NOTIFICATIONS_HREF]: unreadCount,
    [PENDING_PAYMENTS_HREF]: pendingPaymentsCount,
  };
  const navigationWithBadges = navigation.map((group) => ({
    ...group,
    items: group.items.map((item) => {
      const count = badgeByHref[item.href];
      if (count === undefined) return item as NavigationLink;
      return { ...item, badge: count > 0 ? count : undefined } as NavigationLink;
    }),
  }));

  return (
    <aside
      className={cn(
        // Base styles
        "bg-background fixed inset-y-0 left-0 z-50 flex h-full flex-col border-r",
        // Smooth transition
        "transition-[width,transform] duration-300 ease-in-out",
        // Width based on collapsed state - uses CSS vars
        isSidebarCollapsed ? "w-[var(--sidebar-width-collapsed)]" : "w-[var(--sidebar-width)]",
        // Mobile: Slide in/out from left
        "lg:translate-x-0",
        isSidebarCollapsed ? "-translate-x-full lg:translate-x-0" : "translate-x-0"
      )}
    >
      {/* App Title with Tooltip */}
      <AppTitle isCollapsed={isSidebarCollapsed} />

      {/* Navigation - Config-driven */}
      <nav className="scrollbar-thin flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <MenuPermissionStatus
          permission={permission}
          isEmpty={navigationWithBadges.length === 0}
          isCollapsed={isSidebarCollapsed}
          onRetry={retry}
        />
        {navigationWithBadges.map((group, index) => (
          <div key={group.title}>
            {/* Add divider between groups (except before first group) */}
            {index > 0 && <div className="bg-border my-4 h-px w-full" />}
            <NavGroup
              links={group.items}
              isCollapsed={isSidebarCollapsed}
              title={group.title}
            />
          </div>
        ))}

        {/* Recent Pages - below main navigation */}
        <div className="mt-4">
          <RecentPages isCollapsed={isSidebarCollapsed} />
        </div>
      </nav>

      {/* User Section */}
      <div className="mt-auto border-t p-3">
        <NavUser isCollapsed={isSidebarCollapsed} />
      </div>
    </aside>
  );
}
