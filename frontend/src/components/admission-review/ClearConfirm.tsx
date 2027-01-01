"use client"

import { Button } from "@/components/ui/button"
import { CLEAR_CANCEL, CLEAR_CONFIRM } from "@/lib/review-selections/messages"

/** Bước hai của một nút bỏ: hỏi lại ngay tại chỗ. */
export function ClearConfirm({
  testId,
  question,
  disabled,
  onConfirm,
  onCancel,
}: {
  testId: string
  question: string
  disabled: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm" role="group" aria-label={question} data-testid={`${testId}-hoi`}>
      <span>{question}</span>
      <Button type="button" variant="destructive" size="sm" disabled={disabled} onClick={onConfirm} data-testid={`${testId}-dong-y`}>
        {CLEAR_CONFIRM}
      </Button>
      <Button type="button" variant="outline" size="sm" onClick={onCancel} data-testid={`${testId}-khong`}>
        {CLEAR_CANCEL}
      </Button>
    </div>
  )
}
