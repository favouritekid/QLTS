// src/components/common/PhoneLink.tsx
/**
 * Số điện thoại ở màn hình cán bộ tư vấn.
 *   - Máy chạm: chạm vào số là gọi; `PhoneCopyButton` đặt cạnh để chép.
 *   - Chuột: bấm vào số là chép số liền, không mở trình gọi.
 * Nhãn đọc màn hình và hành vi bấm dùng cùng một giá trị của `useFinePointer`.
 */
"use client";

import * as React from "react";
import { Check, Copy, Phone } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useFinePointer } from "@/hooks/useFinePointer";
import { copyToClipboard } from "@/lib/clipboard";
import { formatPhone, toDialNumber } from "@/lib/phone";
import { cn } from "@/lib/utils";

async function copyPhone(phone: string): Promise<boolean> {
  const ok = await copyToClipboard(toDialNumber(phone) ?? phone);
  if (ok) toast.success(`Đã chép ${formatPhone(phone)}`);
  else toast.error("Không thể chép số");
  return ok;
}

interface PhoneLinkProps extends Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, "href" | "children"> {
  phone: string | null | undefined;
  /** Tên người có số này, đưa vào nhãn vì một danh sách có nhiều người. */
  contactName: string;
  /** Kèm chữ "Gọi" / "Chép" và biểu tượng (dùng làm nút bấm). */
  showAction?: boolean;
  /** Chỉ chạy khi bấm thật sự mở trình gọi (máy chạm). */
  onDial?: () => void;
  ref?: React.Ref<HTMLElement>;
}

export function PhoneLink({
  phone,
  contactName,
  showAction = false,
  onDial,
  onClick,
  className,
  ref,
  ...props
}: PhoneLinkProps) {
  const finePointer = useFinePointer();
  if (!phone) return null;

  const dial = toDialNumber(phone);
  const shown = formatPhone(phone);
  // Số không gọi được thì máy nào cũng chỉ chép.
  const copies = finePointer || !dial;
  const Icon = copies ? Copy : Phone;

  const handleClick = (e: React.MouseEvent<HTMLElement>) => {
    // Dòng bảng, thẻ, khung bật lên có cú bấm riêng.
    e.stopPropagation();
    onClick?.(e as React.MouseEvent<HTMLAnchorElement>);
    if (copies) {
      e.preventDefault();
      void copyPhone(phone);
      return;
    }
    onDial?.();
  };

  const shared = {
    ...props,
    draggable: false,
    onClick: handleClick,
    className: cn(
      "inline-flex items-center gap-1.5 whitespace-nowrap rounded-sm",
      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
      !finePointer && "min-h-11",
      !showAction && "cursor-pointer hover:underline",
      className,
    ),
    "aria-label": copies ? `Chép số của ${contactName}, ${shown}` : `Gọi ${contactName}, ${shown}`,
  };
  const content = (
    <>
      {showAction && <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />}
      {showAction ? `${copies ? "Chép" : "Gọi"} ${shown}` : shown}
    </>
  );

  if (!dial) {
    return (
      <button {...(shared as React.ButtonHTMLAttributes<HTMLButtonElement>)} ref={ref as React.Ref<HTMLButtonElement>} type="button">
        {content}
      </button>
    );
  }

  return (
    <a {...shared} ref={ref as React.Ref<HTMLAnchorElement>} href={`tel:${dial}`}>
      {content}
    </a>
  );
}

/** Nút chép đặt cạnh số trên máy chạm. Trên máy chuột, bấm vào chính số đã là chép nên không vẽ. */
export function PhoneCopyButton({
  phone,
  contactName,
  className,
}: {
  phone: string | null | undefined;
  contactName: string;
  className?: string;
}) {
  const finePointer = useFinePointer();
  const [copied, setCopied] = React.useState(false);
  if (finePointer || !phone) return null;

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className={cn("h-11 w-11 sm:h-6 sm:w-6 p-0 text-muted-foreground shrink-0", className)}
      aria-label={`Chép số của ${contactName}, ${formatPhone(phone)}`}
      onClick={(e) => {
        e.stopPropagation();
        void copyPhone(phone).then((ok) => {
          if (!ok) return;
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        });
      }}
    >
      {copied ? (
        <Check className="h-3.5 w-3.5 text-success-600" aria-hidden="true" />
      ) : (
        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
      )}
    </Button>
  );
}
