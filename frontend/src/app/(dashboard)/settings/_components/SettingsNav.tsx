// src/app/(dashboard)/settings/_components/SettingsNav.tsx
"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { routes } from "@/lib/navigation/routes";

/**
 * Các tab điều hướng. Ba tab sau đọc đường + nhãn từ `routes.ts` (MỘT nguồn với breadcrumb, "Trang gần đây" và Ctrl+K — owner duyệt chữ
 * 08-12). Dựng MỖI LẦN vẽ (không giữ ở mức mô-đun) để đổi nhãn ở `routes.ts` là thẻ đổi theo. Thanh tab cuộn ngang
 * (`overflow-x-auto` + `whitespace-nowrap` bên dưới) nên chữ dài hơn không làm vỡ bố cục. "Mật khẩu" là tên tab của chính `/settings`
 * (trang "Đổi Mật Khẩu"), khác nhãn "Cài đặt tài khoản" của route ấy ⇒ giữ nguyên chữ riêng.
 */
function buildNavItems(): Array<{ name: string; href: string }> {
  return [
    { name: "Mật khẩu", href: "/settings" },
    { name: routes.settingsSecurity.label, href: routes.settingsSecurity.path },
    { name: routes.settingsMfa.label, href: routes.settingsSecurity.path },
    { name: routes.settingsNotifications.label, href: routes.settingsNotifications.path },
  ];
}

export function SettingsNav() {
  const pathname = usePathname();
  const navItems = buildNavItems();

  return (
    <nav
      className="scrollbar-hide flex space-x-2 overflow-x-auto border-b"
      aria-label="Settings navigation"
    >
      {navItems.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          className={cn(
            // Style chung cho tất cả các tab
            "ring-offset-background focus-visible:ring-ring inline-flex items-center justify-center rounded-t-sm border-b-2 px-3 py-1.5 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:outline-none",
            // Style cho tab KHÔNG active
            "text-muted-foreground hover:border-border hover:text-primary border-transparent",
            // Style cho tab ĐANG active
            pathname === item.href && "border-primary text-primary"
          )}
        >
          {item.name}
        </Link>
      ))}
    </nav>
  );
}
