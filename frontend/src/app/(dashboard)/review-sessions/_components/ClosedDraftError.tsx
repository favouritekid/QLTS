"use client"

import { Button } from "@/components/ui/button"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Câu từ chối của một bản soạn mà hộp hoặc ô soạn của nó không còn được vẽ: hiện trên trang cho tới khi người dùng bấm Đóng. */
export function ClosedDraftError({ testId, message, onClose }: { testId: string; message: string; onClose: () => void }) {
  return (
    <ReviewErrorAlert testId={testId} message={message}>
      <Button type="button" variant="outline" size="sm" onClick={onClose} data-testid={`${testId}-dong`}>
        Đóng
      </Button>
    </ReviewErrorAlert>
  )
}
