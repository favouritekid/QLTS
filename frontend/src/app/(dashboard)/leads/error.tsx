"use client"

import { useEffect } from "react"

import { ErrorScreen } from "@/components/common/error-screen/ErrorScreen"
import {
  LEADS_ERROR_TITLE,
  LEADS_GENERIC_MESSAGE,
  LEADS_NETWORK_MESSAGE,
  LEADS_TIMEOUT_MESSAGE,
} from "@/components/common/error-screen/messages"

/**
 * Màn lỗi khu Lead. Câu tiếng Việt sẵn có (mất mạng / hết giờ / chung). R4 (owner 26-11): KHÔNG in câu kỹ thuật — trước đây mục
 * "Chi tiết lỗi" và câu dự phòng in nguyên `error.message`; nay chỉ "Mã lỗi" khi có, câu kỹ thuật chỉ vào nhật ký. Chữ của lỗi chỉ
 * được ĐỌC để chọn một trong ba câu cố định, không bao giờ được in ra.
 */
function friendlyDescription(error: Error): string {
  const msg = (error.message ?? "").toLowerCase()
  if (msg.includes("fetch failed")) return LEADS_NETWORK_MESSAGE
  if (msg.includes("timeout")) return LEADS_TIMEOUT_MESSAGE
  return LEADS_GENERIC_MESSAGE
}

export default function LeadsError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error("Leads error:", error)
  }, [error])

  return (
    <ErrorScreen
      copy={{ title: LEADS_ERROR_TITLE, description: friendlyDescription(error) }}
      digest={error.digest}
      onRetry={reset}
      showGoHome
    />
  )
}
