// src/lib/query-defaults.ts
import type { DefaultOptions } from "@tanstack/react-query";
import { AxiosError } from "axios";

/**
 * Cấu hình React Query của ứng dụng: số vừa tải còn dùng lại trong 5 phút.
 *
 * Để riêng cho ca thử dùng đúng cấu hình này (`renderWithAppCache`): ca nào cũng coi số là
 * cũ ngay thì không thấy được màn hình quên hỏi lại máy chủ.
 */
export const QUERY_DEFAULTS: DefaultOptions = {
  queries: {
    staleTime: 5 * 60 * 1000,
    gcTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
    refetchOnReconnect: true,
    retry: (failureCount, error) => {
      // Máy chủ đã từ chối (4xx) thì hỏi lại cũng vậy.
      if (error instanceof AxiosError && error.response) {
        if (error.response.status >= 400 && error.response.status < 500) {
          return false;
        }
      }
      return failureCount < 3;
    },
  },
  mutations: {
    retry: false,
  },
};
