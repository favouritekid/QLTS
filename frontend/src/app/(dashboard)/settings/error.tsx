"use client"

import { useEffect } from "react"
import { AlertTriangle, Settings } from "lucide-react"

import { ErrorScreen } from "@/components/common/error-screen/ErrorScreen"
import { SETTINGS_ERROR_COPY } from "@/components/common/error-screen/messages"

/** Màn lỗi khu `settings` — câu tiếng Việt sẵn có, khuôn chung nhóm 4. R4 (owner 26-11): KHÔNG in câu kỹ thuật; chỉ vào nhật ký. */
export default function SettingsError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error("Settings error:", error)
  }, [error])

  return (
    <ErrorScreen
      copy={SETTINGS_ERROR_COPY}
      digest={error.digest}
      onRetry={reset}
      showReload
      icon={
        <div className="relative shrink-0">
          <Settings className="h-10 w-10 text-muted-foreground" aria-hidden="true" />
          <AlertTriangle className="absolute -bottom-1 -right-1 h-5 w-5 text-destructive" aria-hidden="true" />
        </div>
      }
    />
  )
}
