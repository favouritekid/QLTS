/**
 * Breadcrumbs Component
 * Displays navigation breadcrumb trail based on current route
 *
 * Lượt L2 (kế hoạch bản 4 §2.6, owner Q-L2-7): crumb KHÔNG cuối chỉ là liên kết khi mục SỞ HỮU đích hiệu lực của nó đang
 * hiện trong menu của người này (`isPathShownInMenu` — cùng hàm với cổng lối tắt `useNavPathGate`: lớp đường trên ĐƯỜNG GỐC rồi
 * mục sở hữu đích hiệu lực trong danh sách máy chủ; NỢ-2 sau L3b); ngược lại chữ thường. Crumb đầu `/dashboard` (trang chủ —
 * PV-4) giữ liên kết. Crumb của bậc không có trang (`hasNoPage`) luôn là chữ thường.
 */

"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { useNavigation } from "@/hooks/useNavigation";
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation";
import { isPathShownInMenu } from "@/lib/navigation/visibility";

interface BreadcrumbsProps {
  className?: string;
}

const HOME_CRUMB_PATH = "/dashboard";

export function Breadcrumbs({ className }: BreadcrumbsProps) {
  const { breadcrumbs } = useNavigation();
  const { navigation, role } = useVisibleNavigation();

  if (breadcrumbs.length === 0) {
    return null;
  }

  return (
    <nav
      className={cn(
        "flex items-center space-x-1 text-sm",
        "animate-in fade-in-0 slide-in-from-top-2 duration-500",
        className
      )}
      aria-label="Breadcrumb"
    >
      {breadcrumbs.map((crumb, index) => {
        const isLast = index === breadcrumbs.length - 1;
        const isHome = index === 0 && crumb.path === HOME_CRUMB_PATH;
        const linkable = !crumb.hasNoPage && (isHome || isPathShownInMenu(crumb.path, navigation, role));

        return (
          <div
            key={crumb.path}
            className="flex items-center animate-in fade-in-0 slide-in-from-left-1 duration-300"
            style={{ animationDelay: `${index * 50}ms` }}
          >
            {index > 0 && (
              <ChevronRight aria-hidden="true" className="mx-1 h-4 w-4 text-muted-foreground opacity-60" />
            )}
            {isLast ? (
              <span className="font-semibold text-foreground px-2 py-1 rounded-md bg-muted/50">
                {crumb.label}
              </span>
            ) : linkable ? (
              <Link
                href={crumb.path}
                className={cn(
                  "text-muted-foreground hover:text-foreground",
                  "transition-colors duration-200 ease-in-out",
                  "px-2 py-1 rounded-md hover:bg-muted/50",
                  "hover:scale-105 active:scale-95"
                )}
              >
                {crumb.label}
              </Link>
            ) : (
              <span className="text-muted-foreground px-2 py-1">{crumb.label}</span>
            )}
          </div>
        );
      })}
    </nav>
  );
}
