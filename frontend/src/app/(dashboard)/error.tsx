"use client"

import { useEffect } from "react"

import { ErrorScreen } from "@/components/common/error-screen/ErrorScreen"
import { DASHBOARD_ERROR_COPY } from "@/components/common/error-screen/messages"

/** Màn lỗi chung của nhóm route bảng điều khiển — bảng câu chữ 4.4 (owner duyệt 26-11). R4: KHÔNG in câu kỹ thuật. */
export default function DashboardError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error("Dashboard error:", error)
  }, [error])

  return <ErrorScreen copy={DASHBOARD_ERROR_COPY} digest={error.digest} onRetry={reset} showReload />
}
