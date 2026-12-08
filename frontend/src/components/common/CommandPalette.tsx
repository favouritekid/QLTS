// src/components/common/CommandPalette.tsx
"use client";

import { useCommandPalette } from "@/hooks/useCommandPalette";
import type { CommandItem } from "@/hooks/useCommandPalette";
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem as CommandItemUI,
  CommandList,
} from "@/components/ui/command";
import { Badge } from "@/components/ui/badge";
import { Clock, Hash } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Command Palette Component
 *
 * Keyboard-first navigation interface inspired by Vercel, Linear, and Raycast
 *
 * Features:
 * - Cmd/Ctrl+K to open
 * - Fuzzy search across all pages
 * - Recent pages integration
 * - Arrow keys navigation
 * - Enter to navigate
 * - Esc to close
 * - Categories and grouping
 *
 * @example
 * <CommandPalette />
 */
export function CommandPalette() {
  const {
    isOpen,
    close,
    query,
    setQuery,
    filteredItems,
    executeCommand,
  } = useCommandPalette();

  // MỘT trạng thái "đang chọn" duy nhất — của cmdk. Mũi tên, Home / End, rê chuột (`onPointerMove`), Enter và việc chọn lại mục đầu
  // khi đổi truy vấn đều do cmdk xử lý; phần TÔ SÁNG đọc thẳng `data-selected` của nó (xem `renderItem`). Trước đây khung tự đếm thêm
  // `selectedIndex` + bộ nghe `keydown` trên `window` để tô màu: rê chuột làm HAI mục cùng sáng (mục theo số đếm riêng + mục chuột) và
  // Enter mở mục chuột. (Codex 08-12-2026, nợ 1.)

  // Group items by category
  const groupedItems = {
    recent: filteredItems.filter((item) => item.category === "recent"),
    navigation: filteredItems.filter((item) => item.category === "navigation"),
    actions: filteredItems.filter((item) => item.category === "action"),
  };

  // Render command item
  const renderItem = (item: CommandItem) => {
    const Icon = item.icon;

    return (
      // `value` là ĐỊNH DANH của mục (`item.id`: `href` với mục menu, `recent-<đường>` với "Gần đây" — duy nhất), KHÔNG phải nhãn:
      // cmdk coi các mục cùng `value` là MỘT (cùng được chọn, mũi tên không rời mục đầu). Hai trang "Gần đây" thường cùng nhãn
      // (`/leads/12` và `/admissions/12` đều "12"). `shouldFilter={false}` nên `value` không dùng để lọc — chỉ để định danh.
      //
      // TÔ SÁNG theo trạng thái chọn của cmdk: `data-selected="true"` gắn trên chính mục (`ui/command.tsx` đã tô nền `bg-accent` qua
      // `data-[selected=true]:`), mục con đọc lại bằng `group-data-[selected=true]:` — KHÔNG lớp tô cứng nào (`bg-accent`, `shadow-sm`
      // không kèm biến thể), nếu không rê chuột sẽ làm hai mục cùng sáng.
      <CommandItemUI
        key={item.id}
        value={item.id}
        onSelect={() => executeCommand(item)}
        className={cn(
          "group flex items-center gap-3 px-4 py-3 cursor-pointer",
          "transition-colors duration-200 ease-in-out",
          "hover:scale-[1.02] active:scale-[0.98]",
          "data-[selected=true]:shadow-sm"
        )}
      >
        {/* Icon */}
        <div className={cn(
          "flex items-center justify-center w-8 h-8 rounded-md bg-muted flex-shrink-0",
          "transition-colors duration-200",
          "group-data-[selected=true]:bg-accent-foreground/10 group-data-[selected=true]:scale-110"
        )}>
          {Icon ? (
            <Icon className={cn(
              "h-4 w-4 text-muted-foreground transition-colors duration-200",
              "group-data-[selected=true]:text-foreground"
            )} />
          ) : item.category === "recent" ? (
            <Clock className={cn(
              "h-4 w-4 text-muted-foreground transition-colors duration-200",
              "group-data-[selected=true]:text-foreground"
            )} />
          ) : (
            <Hash className={cn(
              "h-4 w-4 text-muted-foreground transition-colors duration-200",
              "group-data-[selected=true]:text-foreground"
            )} />
          )}
        </div>

        {/* Label */}
        <div className="flex-1 flex items-center justify-between gap-2">
          <span className={cn(
            "font-medium transition-colors duration-200",
            "group-data-[selected=true]:text-foreground"
          )}>
            {item.label}
          </span>

          {/* Badge */}
          {item.badge && (
            <Badge
              variant="secondary"
              className={cn(
                "flex-shrink-0 transition-colors duration-200",
                "group-data-[selected=true]:scale-105"
              )}
            >
              {item.badge}
            </Badge>
          )}
        </div>

        {/* Path hint */}
        {item.href && (
          <span className={cn(
            "text-xs text-muted-foreground truncate max-w-[200px]",
            "transition-opacity duration-200",
            "opacity-60 group-data-[selected=true]:opacity-100"
          )}>
            {item.href}
          </span>
        )}
      </CommandItemUI>
    );
  };

  return (
    <CommandDialog open={isOpen} onOpenChange={close}>
      <Command
        shouldFilter={false}
        disablePointerSelection
        className="rounded-lg border shadow-md animate-in fade-in-0 zoom-in-95 duration-200"
      >
        {/* Search Input */}
        <CommandInput
          placeholder="Tìm kiếm trang, thao tác, hoặc nhập lệnh..."
          value={query}
          onValueChange={setQuery}
          className="h-14 border-none focus-visible:ring-0 transition-colors duration-200"
        />

        {/* Results List */}
        <CommandList className="max-h-[400px] animate-in fade-in-0 slide-in-from-bottom-2 duration-300">
          {/* Empty State */}
          <CommandEmpty className="py-8 text-center">
            <div className="text-muted-foreground space-y-2 animate-in fade-in-0 zoom-in-95 duration-500">
              <div className="text-4xl">🔍</div>
              <p className="text-sm font-medium">Không tìm thấy kết quả cho &ldquo;{query}&rdquo;</p>
              <p className="text-xs">Thử tìm kiếm trang hoặc tính năng</p>
            </div>
          </CommandEmpty>

          {/* Recent Pages Group */}
          {groupedItems.recent.length > 0 && (
            <CommandGroup heading="Trang Gần Đây">
              {groupedItems.recent.map((item) => renderItem(item))}
            </CommandGroup>
          )}

          {/* Navigation Group */}
          {groupedItems.navigation.length > 0 && (
            <CommandGroup heading={query ? "Trang" : "Tất cả Trang"}>
              {groupedItems.navigation.map((item) => renderItem(item))}
            </CommandGroup>
          )}

          {/* Actions Group (Future) */}
          {groupedItems.actions.length > 0 && (
            <CommandGroup heading="Thao tác">
              {groupedItems.actions.map((item) => renderItem(item))}
            </CommandGroup>
          )}
        </CommandList>

        {/* Footer with keyboard hints */}
        <div className="border-t px-4 py-2 text-xs text-muted-foreground flex items-center justify-between">
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-1">
              <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium">
                ↑↓
              </kbd>
              <span>Điều hướng</span>
            </div>
            <div className="flex items-center gap-1">
              <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium">
                ↵
              </kbd>
              <span>Chọn</span>
            </div>
            <div className="flex items-center gap-1">
              <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium">
                ESC
              </kbd>
              <span>Đóng</span>
            </div>
          </div>
          <div className="flex items-center gap-1">
            <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium">
              ⌘K
            </kbd>
            <span>để mở</span>
          </div>
        </div>
      </Command>
    </CommandDialog>
  );
}
