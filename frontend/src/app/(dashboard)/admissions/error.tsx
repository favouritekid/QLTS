"use client"

import { useEffect } from "react"

import { ErrorScreen } from "@/components/common/error-screen/ErrorScreen"
import { ADMISSIONS_ERROR_COPY } from "@/components/common/error-screen/messages"

/** Màn lỗi khu Hồ sơ tuyển sinh — bảng câu chữ 4.3 (owner duyệt 26-11). R4: KHÔNG in câu kỹ thuật; câu kỹ thuật chỉ vào nhật ký. */
export default function AdmissionsError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error("Admissions error:", error)
  }, [error])

  return <ErrorScreen copy={ADMISSIONS_ERROR_COPY} digest={error.digest} onRetry={reset} showGoHome />
}
