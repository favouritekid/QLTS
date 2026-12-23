// src/app/providers.tsx
"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, useEffect } from "react";
import { Toaster } from "sonner";
import { AxiosError } from "axios"; // <<< THÊM IMPORT NÀY
import { installLoginEpochListener } from "@/lib/auth/login-epoch-listener";

// RQ Devtools đã tắt: nút floating của nó nằm góc dưới-phải, đè bong bóng
// "Trợ lý nhắc hẹn" (AppointmentAssistant). Cần debug query thì bật lại tạm.

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 5 * 60 * 1000,
            gcTime: 5 * 60 * 1000,
            refetchOnWindowFocus: false,
            refetchOnReconnect: true,
            // <<< SỬA Ở ĐÂY: Thêm kiểu AxiosError cho error >>>
            retry: (failureCount, error: AxiosError | Error | unknown) => {
              // Check if it's an AxiosError with a response
              if (error instanceof AxiosError && error.response) {
                if (error.response.status >= 400 && error.response.status < 500) {
                  return false; // Don't retry client errors
                }
              }
              // Default retry logic for other errors or server errors
              return failureCount < 3;
            },
            // <<< KẾT THÚC SỬA >>>
          },
          mutations: {
            retry: false,
          },
        },
      })
  );

  // Gói C R41: tab KHÁC đăng nhập ⇒ việc đang chờ của phiên trước ở tab này bị
  // bỏ (thế hệ mới); khác người dùng ⇒ tải lại theo phiên mới.
  useEffect(() => installLoginEpochListener(), []);

  // ✅ PRIORITY 3 FIX (Deep Dive Audit): Register socket reconnect handler
  // Invalidates critical queries when socket reconnects to prevent stale data
  // ✅ PERF: Lazy-load socketService - chỉ import khi cần, giảm initial bundle
  useEffect(() => {
    import("@/lib/socket/client").then(({ socketService }) => {
      socketService.onReconnect(() => {
        console.log("[Providers] 🔄 Socket reconnected - Invalidating critical queries...");

        // Invalidate critical data — only refetch queries that are currently mounted
        queryClient.invalidateQueries({ queryKey: ["admin"], refetchType: 'active' });
        queryClient.invalidateQueries({ queryKey: ["users"], refetchType: 'active' });
        queryClient.invalidateQueries({ queryKey: ["leads"], refetchType: 'active' });
        queryClient.invalidateQueries({ queryKey: ["organization"], refetchType: 'active' });
        queryClient.invalidateQueries({ queryKey: ["notifications"], refetchType: 'active' });

        console.log("[Providers] ✅ Cache invalidation triggered - React Query will refetch data");
      });
    });

    // Cleanup not needed - callback persists for app lifetime
    return () => {
      // No-op: socketService is singleton and callback should persist
    };
  }, [queryClient]);

  return (
    <QueryClientProvider client={queryClient}>
      {children}
      <Toaster 
        position="top-right" 
        richColors 
        closeButton 
        expand={false}
        duration={8000}        // Tăng thời gian hiển thị: 8 giây (mặc định 4s)
        visibleToasts={3}      // Tối đa 3 toast hiển thị cùng lúc
        gap={8}                // Khoảng cách giữa các toast (px)
        toastOptions={{
          style: {
            maxWidth: '400px', // Giới hạn chiều rộng toast
          },
          // #7 (review-2): chỉ NÚT ACTION mới pointer-events:auto — KHÔNG đặt
          // trên cả toast (bug #8 cũ: cả toast click-capturing nuốt click nhắm
          // overlay khi modal mở). Radix AlertDialog set body pointer-events:none
          // khi mở → nếu không có dòng này, MỌI toast có action button (Hoàn tác,
          // Làm mới, Tải lại, Xem Lead, Xem chi tiết) không bấm được khi có modal.
          classNames: {
            actionButton: "pointer-events-auto",
            // Cùng lý do: nút phụ, và nút đóng của thông báo không tự tắt — không thì nó che khung trượt mà không gỡ được.
            cancelButton: "pointer-events-auto",
            closeButton: "pointer-events-auto",
            // sonner không đặt quy tắc `white-space` nào (đã kiểm
            // `node_modules/sonner/dist/styles.css`), nên mặc định của trình
            // duyệt là `normal` và mọi `\n` trong `description` bị gộp thành dấu
            // cách. Chỗ nào ghi nhiều dòng — như kết quả nhập lead liệt kê từng
            // dòng hỏng — sẽ dồn thành một đoạn văn chạy dài trong hộp rộng
            // 400px. Nơi khác trong mã đã dùng `whitespace-pre-line` đúng với ý
            // này (`AdaptiveAddressSelect.tsx`, `SmsBuildPreflightSection.tsx`).
            description: "whitespace-pre-line",
          },
        }}
      />
    </QueryClientProvider>
  );
}
