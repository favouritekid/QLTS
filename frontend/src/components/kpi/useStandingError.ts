// src/components/kpi/useStandingError.ts
"use client";

import { useState } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import type { AxiosError } from "axios";

/**
 * Lỗi còn hiệu lực của câu hỏi `key`, giữ nguyên trong lúc hỏi lại.
 *
 * Câu hỏi chưa từng được trả lời thì React Query quên lỗi cũ ngay khi hỏi lại. Màn hình mà
 * quên theo thì lý do biến mất, nút lưu mở ra, và người dùng tưởng đã gỡ xong.
 */
export function useStandingError<T>(
  query: UseQueryResult<T, AxiosError>,
  key: string,
): AxiosError | null {
  const [last, setLast] = useState<{ key: string; error: AxiosError } | null>(null);
  if (query.error && query.error !== last?.error) setLast({ key, error: query.error });
  const unanswered = query.isPending || query.isPlaceholderData;
  return unanswered && last?.key === key ? last.error : query.error;
}
