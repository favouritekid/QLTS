// src/components/layouts/dashboard/Header.tsx
"use client";

import { useState } from "react";
import { useUIStore } from "@/lib/stores/ui.store";
import { cn } from "@/lib/utils";
import { Menu, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import Link from "next/link";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { NotificationDropdown } from "@/components/notifications/NotificationDropdown";
import { AppointmentReminder } from "@/components/leads/AppointmentReminder";
import { useShouldShowSecurityBanner, SECURITY_BANNER_HEIGHT } from "@/components/layouts/SecurityBanner";
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation";
import { flattenNavigation } from "@/lib/navigation/visibility";

/**
 * Lối tắt trên thanh đầu trang (R121.2). Chỉ là NHÃN NGẮN theo `href` — hiện / ẩn KHÔNG tự quyết theo vai ở đây: một lối
 * tắt chỉ hiện khi CHÍNH mục ấy đang hiện trong thanh bên của người này (`useVisibleNavigation` — cùng hàm lọc một nguồn
 * `lib/navigation/visibility.ts`). Không thêm luật ẩn riêng.
 */
export const TOP_NAV_LINKS: ReadonlyArray<{ href: string; label: string }> = [
  { href: "/dashboard", label: "Bảng điều khiển" },
  { href: "/leads", label: "Lead" },
  { href: "/admin/users", label: "Người dùng" },
];

const TopNav = () => {
  // `Header` nằm trong một biên <Suspense> RIÊNG (DashboardLayout.tsx:224), nên nó có thể hydrate ở một pha khác với
  // sidebar. `useAppNavigation` (bên trong `useVisibleNavigation`) giữ cổng hydrate THEO TỪNG INSTANCE: lần render client
  // đầu tiên thấy `user = null`, đúng như HTML server (chỉ mục công khai) — không mismatch.
  const { navigation } = useVisibleNavigation();
  const visible = new Set(flattenNavigation(navigation).map((i) => i.href));
  const links = TOP_NAV_LINKS.filter((l) => visible.has(l.href));

  return (
    <nav className="hidden items-center gap-4 text-sm font-medium lg:flex" aria-label="Lối tắt">
      {links.map((l) => (
        <Link
          key={l.href}
          href={l.href}
          className="text-muted-foreground hover:text-foreground transition-colors"
        >
          {l.label}
        </Link>
      ))}
    </nav>
  );
};

export function Header() {
  // R121.3 (H9): nút tìm mở ĐÚNG trạng thái mà hộp tìm (`CommandPalette`) đọc — kho giao diện chung, không gọi
  // `useCommandPalette()` thứ hai (bản thứ hai giữ `isOpen` riêng ⇒ bấm nút không mở hộp).
  const { isSidebarCollapsed, toggleSidebar, openCommandPalette } = useUIStore();
  const showSecurityBanner = useShouldShowSecurityBanner();
  const [isMac, setIsMac] = useState(() =>
    typeof navigator !== "undefined"
      ? /Mac|iPod|iPhone|iPad/.test(navigator.platform)
      : false
  );

  return (
    <header
      className={cn(
        // Base styles - z-index cao để luôn ở trên main content
        "bg-background/95 fixed right-0 z-40 flex h-14 items-center gap-4 border-b px-4 backdrop-blur-sm md:px-6",
        // Smooth transition
        "transition-colors duration-300 ease-in-out",
        // Left position based on sidebar state
        "left-0",
        "lg:left-[72px]",
        !isSidebarCollapsed && "lg:left-64"
      )}
      style={{
        // Adjust top position when security banner is visible
        top: showSecurityBanner ? `${SECURITY_BANNER_HEIGHT}px` : 0,
      }}
    >
      {/* Toggle Button */}
      <Button
        variant="ghost"
        size="icon"
        className="h-9 w-9 shrink-0"
        onClick={toggleSidebar}
        aria-label="Bật/tắt thanh bên"
      >
        <Menu className="h-5 w-5" />
      </Button>

      {/* Top Navigation */}
      <TopNav />

      {/* Right Section */}
      <div className="ml-auto flex items-center gap-2 md:gap-3">
        {/* Command Palette Trigger */}
        <Button
          variant="outline"
          onClick={openCommandPalette}
          aria-label="Tìm kiếm trang và thao tác"
          className={cn(
            "relative h-9 w-9 p-0 md:w-auto md:px-3 md:justify-start md:gap-2 text-sm text-muted-foreground",
            "transition-colors duration-200 ease-in-out",
            "hover:shadow-md",
            "group"
          )}
        >
          <Search className="h-4 w-4 md:h-4 md:w-4" />
          <span className="hidden md:inline-flex transition-colors duration-200 group-hover:text-foreground">
            Tìm kiếm…
          </span>
          <kbd className={cn(
            "pointer-events-none ml-auto hidden h-5 select-none items-center gap-1",
            "rounded border bg-muted px-1.5 font-mono text-[10px] font-medium opacity-100 md:inline-flex",
            "transition-colors duration-200 group-hover:bg-accent"
          )}>
            <span className="text-xs" suppressHydrationWarning>{isMac ? "⌘" : "Ctrl+"}</span>K
          </kbd>
        </Button>

        {/* Theme Toggle */}
        <ThemeToggle />

        {/* Nhắc lịch hẹn ("Nhịp hẹn") */}
        <AppointmentReminder />

        {/* Notification Dropdown */}
        <NotificationDropdown />
      </div>
    </header>
  );
}
