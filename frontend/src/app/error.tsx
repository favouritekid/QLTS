'use client'

import { useEffect } from 'react'

import { ErrorScreen } from '@/components/common/error-screen/ErrorScreen'
import { APP_ERROR_COPY } from '@/components/common/error-screen/messages'

/**
 * Root Error Boundary for Next.js App
 *
 * Catches unhandled errors in the entire application.
 * This is a Next.js convention - error.tsx files create error boundaries.
 *
 * Security Note: Never expose sensitive error details to users (owner R4 26-11: không in `error.message`, chỉ "Mã lỗi").
 *
 * @see https://nextjs.org/docs/app/building-your-application/routing/error-handling
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    // Log error to console in development
    console.error('Application error:', error)

    // ✅ TECHNICAL DEBT FIX: Send to Sentry if configured
    // To enable: Set NEXT_PUBLIC_SENTRY_DSN in your .env file
    // Then install: npm install @sentry/nextjs
    const sentryDsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
    if (sentryDsn) {
      // Dynamic import to avoid loading Sentry if not configured
      import('@sentry/nextjs').then((Sentry) => {
        Sentry.captureException(error, {
          tags: {
            errorBoundary: 'global',
            digest: error.digest || 'unknown',
          },
          extra: {
            errorMessage: error.message,
            errorStack: error.stack,
          },
        });
      }).catch(() => {
        // Sentry not installed - this is expected in dev without @sentry/nextjs
        console.warn('Sentry is configured but @sentry/nextjs is not installed');
      });
    }
  }, [error])

  // Bảng câu chữ 4.5 / 4.7–4.9 (owner duyệt 26-11). R4: KHÔNG in `error.message` — chỉ câu tiếng Việt + "Mã lỗi" khi có; câu kỹ
  // thuật đi vào nhật ký / công cụ theo dõi lỗi ở trên.
  return <ErrorScreen copy={APP_ERROR_COPY} digest={error.digest} onRetry={reset} showGoHome fullScreen />
}
