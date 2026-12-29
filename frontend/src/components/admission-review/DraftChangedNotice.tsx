"use client"

import { Button } from "@/components/ui/button"
import { DRAFT_CHANGED_ACCEPT, DRAFT_CHANGED_NOTICE } from "@/lib/review-selections/messages"

/** Khối ngay trên nút ghi khi dữ liệu đổi giữa chừng. Chữ đã gõ giữ nguyên. */
export function DraftChangedNotice({ testId, onAccept }: { testId: string; onAccept: () => void }) {
  return (
    <div role="alert" className="space-y-2 rounded-md border border-warning-500 p-2 text-sm" data-testid={testId}>
      <p>{DRAFT_CHANGED_NOTICE}</p>
      <Button type="button" variant="outline" size="sm" onClick={onAccept} data-testid={`${testId}-da-xem`}>
        {DRAFT_CHANGED_ACCEPT}
      </Button>
    </div>
  )
}
