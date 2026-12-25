"use client";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/**
 * Những gì đã đổi khác so với lúc người dùng nhìn vào hộp. Không có gì thì không hiện.
 *
 * Bảng phía sau tự tải lại được trong lúc hộp mở. Đổi số hay đổi tháng âm thầm thì người
 * dùng bấm lưu theo thứ mình đã thấy, còn máy chủ nhận thứ khác mà không cảnh báo được. Vì
 * vậy mỗi hộp nhớ thứ người dùng đã thấy; khác đi thì nói ra ở đây và khoá nút lưu tới khi
 * họ xem xong.
 */
export function ChangedNotice({
  changes,
  onAccept,
}: {
  changes: string[];
  onAccept: () => void;
}) {
  if (changes.length === 0) return null;
  return (
    <Alert>
      <AlertDescription className="space-y-2">
        {changes.map((change) => (
          <p key={change}>{change}</p>
        ))}
        <Button type="button" size="sm" variant="outline" onClick={onAccept}>
          Tiếp tục với số mới
        </Button>
      </AlertDescription>
    </Alert>
  );
}
