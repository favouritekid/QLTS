// src/components/layouts/dashboard/NavUser.tsx
"use client";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from "@/components/ui/button"; // Import Button
import { useAuth } from "@/hooks/useAuth";
import { useHasMounted } from "@/hooks/useHasMounted";
import { useSessionSwitchPending } from "@/lib/auth/session-switch-notice";
import { useAuthStore } from "@/lib/stores/auth.store";
import { LogOut, Settings, User as UserIcon, ChevronsUpDown } from "lucide-react";
import Link from "next/link";
import { cn, getAvatarUrl } from "@/lib/utils";
import { routes } from "@/lib/navigation/routes";

export function NavUser({ isCollapsed }: { isCollapsed: boolean }) {
  const { user: persistedUser, logout, isLoading } = useAuth();
  // Readiness RIÊNG của instance này. Trước khi mount, `user` là null — giống
  // hệt điều kiện server — nên avatar/tên/email KHÔNG được đọc từ store đã
  // rehydrate ở lần render client đầu tiên (nếu đọc: `??` ↔ `VO`, và nhánh
  // skeleton ↔ nhánh button, đều là mismatch).
  //
  // Không dùng `isLoading` thô để chọn cây trước khi đã mount: `isLoading` do
  // react-query quyết định và khác nhau giữa server với client.
  const hasMounted = useHasMounted();
  const storedUser = useAuthStore((s) => s.user);
  const user = hasMounted && persistedUser ? (storedUser ?? persistedUser) : null;
  // Việc 1 lượt 2 (I18): chế độ chuyển phiên — `useAuth().user` đã bỏ người trong kho chung; chưa có `/users/me` thì giữ
  // khung chờ (không có lúc nào hiện người cũ, cũng không hiện "??" như một người lạ).
  const switchPending = useSessionSwitchPending();

  if (!hasMounted || (!user && (isLoading || switchPending))) {
    return (
      <div className="flex items-center gap-2 px-3 py-2">
        <div className="bg-muted h-8 w-8 animate-pulse rounded-full" />
        {!isCollapsed && <div className="bg-muted h-6 w-24 animate-pulse rounded-md" />}
      </div>
    );
  }

  const fallback = user?.username ? user.username.slice(0, 2).toUpperCase() : "??";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className={cn(
            "flex w-full items-center justify-between px-3 py-2 text-left",
            isCollapsed && "h-10 w-10 justify-center p-0"
          )}
          {...(isCollapsed ? { "aria-label": "Menu người dùng" } : {})}
        >
          {/* Phần nội dung button */}
          <div className="flex items-center gap-2">
            <Avatar className="h-8 w-8">
              <AvatarImage src={getAvatarUrl(user?.avatar_url)} alt={user?.username} />
              <AvatarFallback>{fallback}</AvatarFallback>
            </Avatar>
            <div className={cn("flex flex-col", isCollapsed && "hidden")}>
              <span className="text-sm font-medium">{user?.full_name || user?.username}</span>
              <span className="text-muted-foreground text-xs">{user?.email}</span>
            </div>
          </div>
          {/* Icon expand/collapse (chỉ hiển thị khi mở rộng) */}
          {!isCollapsed && <ChevronsUpDown aria-hidden="true" className="text-muted-foreground h-4 w-4" />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-56" align="end" forceMount>
        <DropdownMenuLabel className="font-normal">
          <div className="flex flex-col space-y-1">
            <p className="text-sm leading-none font-medium">{user?.full_name || user?.username}</p>
            <p className="text-muted-foreground text-xs leading-none">{user?.email}</p>
          </div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link href="/profile">
            {" "}
            {/* Cần tạo trang /profile sau */}
            <UserIcon className="mr-2 h-4 w-4" />
            <span>{routes.profile.label}</span>
          </Link>
        </DropdownMenuItem>
        <DropdownMenuItem asChild>
          <Link href="/settings">
            {" "}
            {/* Cần tạo trang /settings sau */}
            <Settings className="mr-2 h-4 w-4" />
            <span>Cài đặt</span>
          </Link>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => logout()} className="text-destructive">
          <LogOut className="mr-2 h-4 w-4" />
          <span>Đăng xuất</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
