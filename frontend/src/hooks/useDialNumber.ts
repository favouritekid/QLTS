// src/hooks/useDialNumber.ts
"use client";

import { useFinePointer } from "@/hooks/useFinePointer";
import { toDialNumber } from "@/lib/phone";

/**
 * Số cho các nút gọi viết tay (đặt ngoài `PhoneLink`). `null` thì không vẽ nút: máy chuột bấm vào chính số là chép, còn số
 * không gọi được thì máy nào cũng chỉ chép.
 */
export function useDialNumber(phone: string | null | undefined): string | null {
  const finePointer = useFinePointer();
  return finePointer || !phone ? null : toDialNumber(phone);
}
