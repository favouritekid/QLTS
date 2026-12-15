// src/lib/api/backend-origin.ts
/**
 * MỘT nguồn cho hai câu hỏi mà mọi lời gọi máy chủ phía MÁY CHỦ Next (Server Component, proxy) đều hỏi:
 *
 *  1. Máy chủ FastAPI nội bộ ở đâu? — `BACKEND_INTERNAL_URL` (Docker: `http://backend:8000`). Không có ⇒ `null`; hàm này KHÔNG tự
 *     lùi về địa chỉ công khai (`NEXT_PUBLIC_API_URL`). Ai cần lùi (vd `server.ts` lúc chạy ngoài Docker) tự quyết ở chỗ gọi; proxy
 *     thì không lùi — hỏi phiên qua đường công khai là đi vòng ra nginx và Internet ngay trong lớp đầu web.
 *  2. IP thật của người dùng là gì? — CHỈ `x-real-ip`: nginx đặt nó bằng `$remote_addr` và GHI ĐÈ giá trị client gửi, nên không giả
 *     được. Cố ý KHÔNG lùi về `x-forwarded-for`: chặng đầu của header ấy client tự nối thêm được, chuyển nó thành `X-Real-IP` đáng tin
 *     là cho client tự chọn khoá giới hạn tần suất của máy chủ.
 *
 * Không import gì: proxy (chạy trước mọi trang) và `server.ts` cùng nạp tệp này.
 */

/** Địa chỉ máy chủ nội bộ, đọc lúc GỌI (không chụp lúc nạp mô-đun). Thiếu hoặc rỗng ⇒ `null`. */
export function backendInternalUrl(): string | null {
  const value = process.env.BACKEND_INTERNAL_URL;
  return value ? value : null;
}

/** IP thật của người dùng từ request VÀO — chỉ `x-real-ip`; không có / rỗng ⇒ `null`. */
export function realClientIpFrom(headers: Pick<Headers, "get">): string | null {
  const value = headers.get("x-real-ip") || headers.get("x-forwarded-for")?.split(",")[0]?.trim();
  return value ? value : null;
}
