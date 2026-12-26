// src/components/kpi/RecheckNotice.tsx
"use client";

import type { ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/**
 * Lý do chưa lưu được, kèm nút hỏi lại. `quiet` dùng khi chưa có gì sai, chỉ là chưa chọn.
 *
 * Nút lưu đang khoá theo một câu trả lời cũ, mà người khác có thể vừa gỡ xong chỗ vướng.
 * Không hỏi lại được thì người dùng phải sửa số đi rồi sửa về, hoặc đóng hộp và mất số đã gõ.
 */
export function RecheckNotice({
  children,
  checking,
  onRecheck,
  quiet = false,
}: {
  children: ReactNode;
  checking: boolean;
  onRecheck: () => void;
  quiet?: boolean;
}) {
  return (
    <Alert variant={quiet ? "default" : "destructive"}>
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
