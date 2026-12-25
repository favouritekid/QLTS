// src/components/kpi/RecheckNotice.tsx
"use client";

import type { ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/**
 * Lý do máy chủ chưa cho lưu, kèm nút hỏi lại.
 *
 * Nút lưu đang khoá theo một câu trả lời cũ, mà người khác có thể vừa gỡ xong chỗ vướng.
 * Không hỏi lại được thì người dùng phải sửa số đi rồi sửa về, hoặc đóng hộp và mất số đã gõ.
 */
export function RecheckNotice({
  children,
  checking,
  onRecheck,
}: {
  children: ReactNode;
  checking: boolean;
  onRecheck: () => void;
}) {
  return (
    <Alert variant="destructive">
      <AlertDescription className="space-y-2">
        <p>{children}</p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={checking}
          onClick={onRecheck}
        >
          {checking ? "Đang kiểm tra…" : "Kiểm tra lại"}
        </Button>
      </AlertDescription>
    </Alert>
  );
}
