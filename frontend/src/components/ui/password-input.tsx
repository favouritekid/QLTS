// src/components/ui/password-input.tsx
"use client";

import * as React from "react";
import { Eye, EyeOff } from "lucide-react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export type PasswordInputProps = Omit<React.ComponentProps<"input">, "type">;

/**
 * Ô nhập mật khẩu có nút hiện / ẩn (biểu tượng `Eye` / `EyeOff`).
 *
 * - Trạng thái hiện nằm TRONG từng ô ⇒ mỗi ô một nút, bấm ô này không đổi ô khác (như trang
 *   đăng nhập `LoginForm`; không phải một công tắc chung cho cả form).
 * - Mọi prop còn lại (`id`, `aria-*`, `autoComplete`, `{...field}` của react-hook-form…) đi thẳng
 *   vào thẻ `<input>`, nên đặt bên trong `<FormControl>` vẫn gắn đúng `id` cho nhãn.
 * - Nút `type="button"` (không gửi form), không đổi `autoComplete`; `aria-label` cùng chữ với
 *   `LoginForm` / `SetPasswordDialog`.
 * - `type` bị cấm ở prop: ô luôn do trạng thái hiện quyết định.
 */
const PasswordInput = React.forwardRef<HTMLInputElement, PasswordInputProps>(
  ({ className, disabled, ...props }, ref) => {
    const [visible, setVisible] = React.useState(false);

    return (
      <div className="relative">
        <Input
          {...props}
          ref={ref}
          type={visible ? "text" : "password"}
          disabled={disabled}
          className={cn("pr-10", className)}
        />
        <button
          type="button"
          className="text-muted-foreground hover:text-foreground absolute right-3 top-1/2 -translate-y-1/2"
          onClick={() => setVisible((prev) => !prev)}
          disabled={disabled}
          aria-label={visible ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
        >
          {visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
        </button>
      </div>
    );
  },
);
PasswordInput.displayName = "PasswordInput";

export { PasswordInput };
