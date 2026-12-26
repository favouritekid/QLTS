// src/components/officer/dashboard/PriorityActionCard.tsx
/**
 * Priority Action Card - Enhanced version
 * Compact action item with phone number, call / Zalo / navigation buttons
 *
 * ✅ PERFORMANCE: React.memo prevents re-renders when sibling actions update
 */

"use client";

import { memo } from "react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PhoneCopyButton, PhoneLink } from "@/components/common/PhoneLink";
import { useDialNumber } from "@/hooks/useDialNumber";
import {
  Flame,
  AlertTriangle,
  Calendar,
  MessageSquare,
  Sparkles,
  Phone,
  ChevronRight,
  Clock,
  MessageCircle,
} from "lucide-react";
import Link from "next/link";
import { formatDistanceToNow } from "date-fns";
import { vi } from "date-fns/locale";
import { hhmmFromMs } from "@/lib/leads/appointment-clock";
import { formatNgayVN } from "@/lib/utils/vn-date";

// Canonical PriorityAction type lives in useDashboardStats.ts
import type { PriorityAction } from "@/hooks/useDashboardStats";
export type { PriorityAction };

interface PriorityActionCardProps {
  action: PriorityAction;
  onZalo?: (leadId: number, phone?: string) => void;
}

const typeConfig = {
  hot_lead: {
    icon: Flame,
    color: "text-error-500",
    label: "Hot",
  },
  overdue: {
    icon: AlertTriangle,
    color: "text-warning-500",
    label: "Quá hạn",
  },
  scheduled: {
    icon: Calendar,
    color: "text-info-500",
    label: "Đã hẹn",
  },
  follow_up: {
    icon: MessageSquare,
    color: "text-purple-500",
    label: "Follow up",
  },
  new_lead: {
    icon: Sparkles,
    color: "text-success-500",
    label: "Mới",
  },
};

// Lead score badge color based on score (handles null/undefined)
const getScoreBadgeClass = (score?: number | null) => {
  if (score == null) return "bg-muted text-muted-foreground dark:bg-muted dark:text-muted-foreground";
  if (score >= 80) return "bg-error-100 text-error-700 dark:bg-error-900/30 dark:text-error-400";
  if (score >= 60) return "bg-warning-100 text-warning-700 dark:bg-warning-900/30 dark:text-warning-400";
  return "bg-muted text-muted-foreground dark:bg-muted dark:text-muted-foreground";
};

/**
 * "HH:mm dd/MM" theo giờ Việt Nam của `due_at`, hoặc null khi không cần hiện:
 * việc loại lịch hẹn đã có giờ trong `reason`, và câu lý do nào đã nêu đúng giờ
 * ấy thì không lặp lại.
 */
function getDueDisplay(action: PriorityAction): string | null {
  if (!action.due_at || action.type === "scheduled") return null;
  const ms = new Date(action.due_at).getTime();
  if (Number.isNaN(ms)) return null;
  const time = hhmmFromMs(ms);
  if (action.reason.includes(time)) return null;
  return `${time} ${formatNgayVN(action.due_at).slice(0, 5)}`;
}

export const PriorityActionCard = memo(function PriorityActionCard({
  action,
  onZalo,
}: PriorityActionCardProps) {
  const config = typeConfig[action.type];
  const Icon = config.icon;
  const dialNumber = useDialNumber(action.phone);

  // Format last contact time
  const lastContactDisplay = action.last_contact_at && !isNaN(new Date(action.last_contact_at).getTime())
    ? formatDistanceToNow(new Date(action.last_contact_at), { addSuffix: true, locale: vi })
    : action.days_since_contact !== undefined && action.days_since_contact > 0
      ? `${action.days_since_contact} ngày trước`
      : null;

  const dueDisplay = getDueDisplay(action);

  return (
    <div
      className={cn(
        "group p-3 rounded-lg border bg-card transition-colors duration-200",
        "hover:border-primary/30 hover:bg-muted/50",
        action.priority === "urgent" && "border-l-2 border-l-error-500"
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 sm:flex-nowrap">
        {/* Type Icon */}
        <div className={cn("flex-shrink-0", config.color)}>
          <Icon className="h-4 w-4" />
        </div>

        {/* Content */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <Link
              href={`/leads/${action.lead_id}`}
              className="font-medium text-sm hover:text-primary truncate"
            >
              {action.lead_name}
            </Link>
            {/* Enhanced lead score badge (handles null/undefined) */}
            <Badge
              variant="secondary"
              className={cn("text-[10px] h-4 px-1.5 font-mono", getScoreBadgeClass(action.lead_score))}
            >
              {action.lead_score ?? "–"}
            </Badge>
          </div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-0.5">
            <p className="text-xs text-muted-foreground line-clamp-2 flex-1">
              {action.reason}
            </p>
            {dueDisplay && (
              <span className="text-[10px] text-muted-foreground flex items-center gap-1 flex-shrink-0">
                <Calendar className="h-3 w-3" aria-hidden="true" />
                Hẹn {dueDisplay}
              </span>
            )}
            {/* Last contact time */}
            {lastContactDisplay && (
              <span className="text-[10px] text-muted-foreground flex items-center gap-1 flex-shrink-0">
                <Clock className="h-3 w-3" />
                {lastContactDisplay}
              </span>
            )}
          </div>
        </div>

        {/* Số điện thoại + nút: ở màn hẹp xuống hàng riêng để không chèn tên */}
        <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:flex-nowrap sm:justify-end">
          {action.phone && (
            <div className="flex items-center gap-1">
              <PhoneLink
                phone={action.phone}
                contactName={action.lead_name}
                className="font-mono text-xs tabular-nums text-muted-foreground"
              />
              <PhoneCopyButton phone={action.phone} contactName={action.lead_name} />
            </div>
          )}
          {/* Chỉ ẩn chờ rê chuột trên thiết bị rê được; dùng bàn phím thì hiện theo tiêu điểm */}
          <div className="ml-auto flex items-center gap-1 transition-opacity [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100 [@media(hover:hover)]:group-focus-within:opacity-100">
            {dialNumber && (
              <Button size="icon" variant="ghost" className="h-11 w-11 sm:h-7 sm:w-7" asChild>
                <a href={`tel:${dialNumber}`} aria-label={`Gọi ${action.lead_name}`}>
                  <Phone className="h-3.5 w-3.5" aria-hidden="true" />
                </a>
              </Button>
            )}
            {/* Zalo button */}
            <Button
              size="icon"
              variant="ghost"
              className="h-11 w-11 sm:h-7 sm:w-7 text-info-500 hover:text-info-600 hover:bg-info-50"
              aria-label="Chat Zalo"
              onClick={(e) => {
                e.preventDefault();
                onZalo?.(action.lead_id, action.phone ?? undefined);
              }}
            >
              <MessageCircle className="h-3.5 w-3.5" />
            </Button>
            {/* View detail button */}
            <Button
              size="icon"
              variant="ghost"
              className="h-11 w-11 sm:h-7 sm:w-7"
              aria-label="Xem chi tiết"
              asChild
            >
              <Link href={`/leads/${action.lead_id}`}>
                <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
});

// ✅ Display name for React DevTools debugging
PriorityActionCard.displayName = "PriorityActionCard";
