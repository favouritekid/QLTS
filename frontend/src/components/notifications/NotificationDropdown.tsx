// src/components/notifications/NotificationDropdown.tsx
"use client";

import React, { useState } from "react";
import { Bell, Check, CheckCheck, X } from "lucide-react";
import { formatDistanceToNow } from "date-fns";
import { vi } from "date-fns/locale";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { cn, resolveSafeUrl } from "@/lib/utils";
import {
  useNotifications,
  useMarkAsRead,
  useMarkAllAsRead,
} from "@/hooks/useNotifications";
import type { Notification } from "@/types/api.types";
import { useNavPathGate } from "@/hooks/useNavPathGate";

/** A7 — "Xem tất cả thông báo": lối tắt tương đương menu, chỉ hiện khi mục "Thông báo của tôi" đang hiện (lượt L2). */
const ALL_NOTIFICATIONS_HREF = "/notifications";

/**
 * Người này có được dùng hộp thông báo không — đúng câu hỏi của cổng menu (`useNavPathGate`: lớp đường → danh sách máy chủ) về mục
 * "Thông báo của tôi". Menu chưa sẵn sàng / lỗi (kể cả 403 buộc đổi mật khẩu) ⇒ `false` (đóng an toàn). MỘT nguồn cho chuông
 * (dưới đây) và cho truy vấn tuỳ chọn thông báo của `SocketHandler`: không được ⇒ không vẽ chuông và KHÔNG gọi
 * `/api/notifications*` (gói 403 chuông, quyết định owner 08-12). Quyền thật vẫn do Casbin ở máy chủ giữ; đây chỉ bớt hỏi thừa.
 */
export function useNotificationsAccess(): boolean {
  const canGo = useNavPathGate();
  return canGo(ALL_NOTIFICATIONS_HREF);
}

export function NotificationDropdown() {
  const [isOpen, setIsOpen] = useState(false);
  const canUseInbox = useNotificationsAccess();
  // Only fetch unread notifications for the dropdown
  const { data, isLoading, isError } = useNotifications(
    { page_size: 10, unread_only: true },
    { enabled: canUseInbox }
  );
  const markAsRead = useMarkAsRead();
  const markAllAsRead = useMarkAllAsRead();

  const notifications = data?.notifications || [];
  const unreadCount = data?.unread_count || 0;

  const handleMarkAsRead = (notification: Notification) => {
    if (!notification.is_read) {
      markAsRead.mutate({ notification_ids: [notification.id] });
    }
  };

  const handleMarkAllAsRead = () => {
    markAllAsRead.mutate();
  };

  const getNotificationIcon = (type: Notification["type"]) => {
    const iconClass = "h-4 w-4";
    switch (type) {
      case "success":
        return <Check className={cn(iconClass, "text-success-500")} />;
      case "error":
        return <X className={cn(iconClass, "text-error-500")} />;
      case "warning":
        return <Bell className={cn(iconClass, "text-warning-500")} />;
      case "admin_update":
        return <Bell className={cn(iconClass, "text-info-500")} />;
      default:
        return <Bell className={cn(iconClass, "text-muted-foreground")} />;
    }
  };

  // Sau MỌI hook (thứ tự hook ổn định). Không được vào hộp thông báo ⇒ không có chuông.
  if (!canUseInbox) return null;

  return (
    <DropdownMenu open={isOpen} onOpenChange={setIsOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="relative h-11 w-11 md:h-9 md:w-9 rounded-full"
          aria-label="Thông báo"
        >
          <Bell className="h-5 w-5" />
          {unreadCount > 0 && (
            <span className="bg-destructive text-destructive-foreground absolute -top-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold">
              {unreadCount > 9 ? "9+" : unreadCount}
            </span>
          )}
          <span className="sr-only">Thông báo</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-[380px] p-0"
        sideOffset={8}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b p-4">
          <div className="flex items-center gap-2">
            <DropdownMenuLabel className="p-0 text-base font-semibold">
              Thông báo
            </DropdownMenuLabel>
            {unreadCount > 0 && (
              <Badge variant="secondary" className="text-xs">
                {unreadCount} mới
              </Badge>
            )}
          </div>
          {unreadCount > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="h-9 md:h-7 text-xs"
              onClick={handleMarkAllAsRead}
              disabled={markAllAsRead.isPending}
            >
              <CheckCheck className="mr-1 h-3 w-3" />
              Đánh dấu đã đọc
            </Button>
          )}
        </div>

        {/* Notifications List */}
        {/* ✅ PERFORMANCE: virtual-list enables content-visibility for off-screen items */}
        <ScrollArea className="h-[400px] virtual-list">
          {isLoading ? (
            <div className="space-y-2 p-2">
              {[1, 2, 3].map((i) => (
                <div key={i} className="p-3">
                  <Skeleton className="h-4 w-3/4" />
                  <Skeleton className="mt-2 h-3 w-full" />
                  <Skeleton className="mt-2 h-3 w-1/2" />
                </div>
              ))}
            </div>
          ) : isError ? (
            <div className="flex flex-col items-center justify-center py-12 text-center">
              <Bell className="text-destructive mb-2 h-10 w-10" />
              <p className="text-destructive text-sm">
                Không thể tải thông báo
              </p>
            </div>
          ) : notifications.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-12 text-center">
              <Bell className="text-muted-foreground mb-2 h-10 w-10" />
              <p className="text-muted-foreground text-sm">
                Chưa có thông báo
              </p>
            </div>
          ) : (
            <div className="divide-y">
              {notifications.map((notification) => {
                const wrapperClassName = cn(
                  // ✅ PERFORMANCE: virtual-notification for content-visibility
                  "block transition-colors hover:bg-muted/50 virtual-notification",
                  !notification.is_read && "bg-muted/30"
                );

                const notificationContent = (
                  <div className="flex items-start gap-3 p-3">
                    {/* Icon */}
                    <div
                      className={cn(
                        "bg-muted flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
                        !notification.is_read && "bg-primary/10"
                      )}
                    >
                      {getNotificationIcon(notification.type)}
                    </div>

                    {/* Content */}
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-start justify-between gap-2">
                        <p
                          className={cn(
                            "text-sm leading-tight",
                            !notification.is_read && "font-semibold"
                          )}
                        >
                          {notification.title}
                        </p>
                        {!notification.is_read && (
                          <div className="bg-primary mt-1 h-2 w-2 shrink-0 rounded-full" />
                        )}
                      </div>
                      <p className="text-muted-foreground text-xs leading-snug line-clamp-2">
                        {notification.message}
                      </p>
                      <div className="flex items-center gap-2 mt-1">
                        <p className="text-muted-foreground text-xs">
                          {formatDistanceToNow(
                            new Date(notification.created_at),
                            { addSuffix: true, locale: vi }
                          )}
                        </p>
                        {/* ✅ Show "Tự động" badge for automatic assignments */}
                        {Boolean((notification.data as Record<string, unknown>)?.is_automatic) && (
                          <Badge variant="outline" className="text-[10px] h-4 px-1.5 bg-info-50 text-info-600 border-info-200">
                            Tự động
                          </Badge>
                        )}
                      </div>
                    </div>
                  </div>
                );

                // Render with Link if notification has a SAFE link, otherwise
                // render as div. `href` PHẢI là đích đã chuẩn hoá — sink này
                // trước đây không gọi guard nào, nên một `notification.link`
                // ngoài site đi thẳng vào DOM.
                const linkTarget = resolveSafeUrl(notification.link);
                return linkTarget ? (
                  <Link
                    key={notification.id}
                    href={linkTarget}
                    onClick={() => handleMarkAsRead(notification)}
                    className={wrapperClassName}
                  >
                    {notificationContent}
                  </Link>
                ) : (
                  <div
                    key={notification.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => handleMarkAsRead(notification)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        handleMarkAsRead(notification);
                      }
                    }}
                    className={wrapperClassName}
                  >
                    {notificationContent}
                  </div>
                );
              })}
            </div>
          )}
        </ScrollArea>

        {/* Footer */}
        {notifications.length > 0 && (
          <>
            <DropdownMenuSeparator />
            <div className="p-2">
              <Link href={ALL_NOTIFICATIONS_HREF} onClick={() => setIsOpen(false)}>
                <Button
                  variant="ghost"
                  className="h-10 md:h-8 w-full text-xs font-medium"
                >
                  Xem tất cả thông báo
                </Button>
              </Link>
            </div>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
