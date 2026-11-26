"use client"

import { useEffect } from "react"
import { ShieldAlert } from "lucide-react"

import { ErrorScreen } from "@/components/common/error-screen/ErrorScreen"
import {
  ADMIN_ERROR_COPY,
  ADMIN_FORBIDDEN_COPY,
  isPermissionDeniedError,
} from "@/components/common/error-screen/messages"

/**
 * Màn lỗi khu Quản trị — bảng câu chữ 4.1 / 4.2 (owner duyệt 26-11). R4: KHÔNG in câu kỹ thuật; câu kỹ thuật chỉ vào nhật ký.
 * Nhánh "không có quyền" (4.2) quyết theo mã trạng thái CÓ CẤU TRÚC (`isPermissionDeniedError`), không đọc chữ tiếng Anh của lỗi;
 * không có quyền thì không hiện "Thử lại" (thử lại cũng bị từ chối).
 */
export default function AdminError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error("Admin error:", error)
  }, [error])

  const forbidden = isPermissionDeniedError(error)

  return (
    <ErrorScreen
      copy={forbidden ? ADMIN_FORBIDDEN_COPY : ADMIN_ERROR_COPY}
      digest={error.digest}
      onRetry={forbidden ? undefined : reset}
      showGoHome
      icon={<ShieldAlert className="h-10 w-10 shrink-0 text-destructive" aria-hidden="true" />}
    />
  )
}
