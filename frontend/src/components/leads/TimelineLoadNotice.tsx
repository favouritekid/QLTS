// src/components/leads/TimelineLoadNotice.tsx
/**
 * Dòng thời gian của lead đang hiện có tin được không — dùng chung cho dòng thời gian, thẻ Lịch sử và form ghi nhận tư vấn. Lượt
 * lưu "chưa rõ" dặn cán bộ xem dòng thời gian rồi mới gửi lại: bản cũ mà trông như bản mới là mời ghi trùng.
 */
"use client";

import type { ReactNode } from "react";
import { RefreshCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** đã có và không biết là cũ · đang tải lần đầu · đang hiện bản cũ vì tải lại không được · chưa từng tải được */
export type TimelineLoadState = "ready" | "loading" | "outdated" | "unavailable";

export function getTimelineLoadState(query: {
  data: unknown;
  isError: boolean;
  fetchStatus: "fetching" | "paused" | "idle";
}): TimelineLoadState {
  if (query.data === undefined) return query.fetchStatus === "fetching" ? "loading" : "unavailable";
  return query.isError || query.fetchStatus === "paused" ? "outdated" : "ready";
}

interface TimelineReloadNoticeProps {
  isReloading: boolean;
  onReload: () => void;
  className?: string;
}

export function TimelineReloadNotice({
  children,
  isReloading,
  onReload,
  className,
}: TimelineReloadNoticeProps & { children: ReactNode }) {
  return (
    <div
      role="status"
      className={cn(
        "flex items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900",
        className
      )}
    >
      <span className="min-w-0">{children}</span>
      {/* Không khoá nút khi đang tải: lượt tải có thể đang chờ giữa hai lần thử, bấm là thử lại ngay. */}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-11 shrink-0 px-2 text-xs sm:h-7"
        onClick={onReload}
      >
        <RefreshCcw
          className={cn("mr-1.5 h-3.5 w-3.5", isReloading && "animate-spin motion-reduce:animate-none")}
        />
        {isReloading ? "Đang tải lại…" : "Tải lại"}
      </Button>
    </div>
  );
}

/** Câu báo của nơi HIỆN dòng thời gian; không có gì đáng báo thì không vẽ gì. */
export function TimelineLoadNotice({
  state,
  ...props
}: TimelineReloadNoticeProps & { state: TimelineLoadState }) {
  if (state === "outdated") {
    return (
      <TimelineReloadNotice {...props}>
        Chưa cập nhật được dòng thời gian, đang hiện dữ liệu cũ
      </TimelineReloadNotice>
    );
  }
  if (state === "unavailable") {
    return <TimelineReloadNotice {...props}>Chưa tải được dòng thời gian</TimelineReloadNotice>;
  }
  return null;
}
