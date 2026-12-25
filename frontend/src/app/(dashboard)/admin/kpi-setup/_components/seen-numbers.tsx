"use client";

import { useState, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/**
 * Nhớ con số người dùng đang nhìn trong hộp, để biết khi nào nó đã đổi khác.
 *
 * Bảng phía sau tự tải lại được trong lúc hộp mở. Thay số âm thầm thì số đang gõ dựa trên
 * con số cũ, còn máy chủ lại nhận con số mới nên không cảnh báo nữa. Vì vậy đổi khác thì
 * hộp nói ra (`ChangedNotice`) và khoá nút lưu tới khi người dùng xem số mới.
 *
 * `latest` là `undefined` khi chưa so được: đang hỏi máy chủ, đang lưu.
 */
export function useSeenNumbers<T extends string | number>(latest: T | undefined) {
  const [seen, setSeen] = useState(latest);
  if (seen === undefined && latest !== undefined) setSeen(latest);
  return {
    seen,
    changed: seen !== undefined && latest !== undefined && seen !== latest,
    accept: () => setSeen(latest),
    /** Người dùng tự hỏi một bảng khác, nên số tới sau đó không phải là bị đổi. */
    forget: () => setSeen(undefined),
  };
}

export function ChangedNotice({
  children,
  onAccept,
}: {
  children: ReactNode;
  onAccept: () => void;
}) {
  return (
    <Alert>
      <AlertDescription className="space-y-2">
        <p>{children}</p>
        <Button type="button" size="sm" variant="outline" onClick={onAccept}>
          Tiếp tục với số mới
        </Button>
      </AlertDescription>
    </Alert>
  );
}
