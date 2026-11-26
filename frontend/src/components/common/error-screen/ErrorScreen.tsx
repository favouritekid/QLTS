"use client"

import type { ReactNode } from "react"
import { AlertTriangle, Home, RefreshCw } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"

import {
  ERROR_DETAILS_HEADING,
  GO_HOME_LABEL,
  HOME_PATH,
  RELOAD_LABEL,
  RETRY_LABEL,
  errorCodeLine,
  type ErrorScreenCopy,
} from "./messages"

export interface ErrorScreenProps {
  copy: ErrorScreenCopy
  /** `error.digest` của Next.js — chỉ hiện "Mã lỗi" khi CÓ. */
  digest?: string
  /** Nút "Thử lại" (4.8) — `reset` của error boundary; vắng ⇒ không có nút. */
  onRetry?: () => void
  /** Nút "Về trang chính" (4.9). */
  showGoHome?: boolean
  /** Nút "Tải lại trang" (4.10). */
  showReload?: boolean
  /** Biểu tượng riêng của màn (mặc định tam giác cảnh báo). */
  icon?: ReactNode
  /** Toàn màn hình (màn lỗi gốc của ứng dụng) thay vì trong khung bảng điều khiển. */
  fullScreen?: boolean
}

/**
 * Khuôn CHUNG của màn lỗi (bảng câu chữ nhóm 4, owner duyệt 26-11). R4: KHÔNG nhận và KHÔNG in câu kỹ thuật của lỗi — chỉ câu tiếng
 * Việt của màn + "Mã lỗi: {digest}" khi có (để người dùng báo quản trị). Ghi nhật ký là việc của từng `error.tsx`.
 */
export function ErrorScreen({ copy, digest, onRetry, showGoHome, showReload, icon, fullScreen }: ErrorScreenProps) {
  const card = (
    <Card className="mx-auto w-full max-w-2xl" role="alert" data-testid="error-screen">
      <CardHeader>
        <div className="flex items-center gap-4">
          {icon ?? <AlertTriangle className="h-10 w-10 shrink-0 text-destructive" aria-hidden="true" />}
          <CardTitle data-testid="error-screen-title">{copy.title}</CardTitle>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-muted-foreground" data-testid="error-screen-description">
          {copy.description}
        </p>

        {digest ? (
          <div className="rounded-md bg-muted p-3" data-testid="error-screen-details">
            <h3 className="text-sm font-semibold">{ERROR_DETAILS_HEADING}</h3>
            <p className="font-mono text-sm text-muted-foreground" data-testid="error-screen-digest">
              {errorCodeLine(digest)}
            </p>
          </div>
        ) : null}

        <div className="flex flex-wrap gap-3">
          {onRetry ? (
            <Button onClick={() => onRetry()} data-testid="error-screen-retry">
              <RefreshCw className="mr-2 h-4 w-4" aria-hidden="true" />
              {RETRY_LABEL}
            </Button>
          ) : null}
          {showReload ? (
            <Button variant="outline" onClick={() => window.location.reload()} data-testid="error-screen-reload">
              {RELOAD_LABEL}
            </Button>
          ) : null}
          {showGoHome ? (
            <Button
              variant="outline"
              onClick={() => {
                window.location.href = HOME_PATH
              }}
              data-testid="error-screen-home"
            >
              <Home className="mr-2 h-4 w-4" aria-hidden="true" />
              {GO_HOME_LABEL}
            </Button>
          ) : null}
        </div>
      </CardContent>
    </Card>
  )
  return fullScreen ? (
    <div className="flex min-h-screen items-center justify-center bg-background p-4">{card}</div>
  ) : (
    <div className="container mx-auto p-4 md:p-6">{card}</div>
  )
}
