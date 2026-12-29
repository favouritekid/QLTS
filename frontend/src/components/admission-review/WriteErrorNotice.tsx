"use client"

import { Button } from "@/components/ui/button"
import { RELOAD_BUTTON } from "@/lib/review-sessions/member-messages"

/** Câu từ chối của một lần ghi. `onReload` khác `null` ⇒ bản mới chưa về, có nút tải lại. */
export function WriteErrorNotice({ testId, message, onReload }: { testId: string; message: string; onReload: (() => void) | null }) {
  return (
    <div role="alert" className="space-y-1 text-sm text-destructive" data-testid={testId}>
      <p>{message}</p>
      {onReload !== null ? (
        <Button type="button" variant="outline" size="sm" onClick={onReload} data-testid={`${testId}-tai-lai`}>
          {RELOAD_BUTTON}
        </Button>
      ) : null}
    </div>
  )
}
