/**
 * U11 (việc 1, lượt 1, bất biến I2) — MỘT nguồn cho "máy chủ nội bộ ở đâu" và "IP thật của người dùng là gì".
 *
 * `server.ts` (Server Component) và `proxy.ts` (lớp đầu web hỏi phiên) cùng gọi hai hàm này. IP chỉ lấy từ `x-real-ip` — nginx
 * đặt header ấy bằng `$remote_addr` và GHI ĐÈ giá trị client gửi, nên không giả được. `x-forwarded-for` thì client nối thêm được
 * chặng đầu: lấy nó làm `X-Real-IP` gửi máy chủ là cho client tự chọn khoá giới hạn tần suất.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { backendInternalUrl, realClientIpFrom } from "./backend-origin";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("realClientIpFrom — chỉ tin x-real-ip", () => {
  it("U11-a: có cả x-real-ip lẫn x-forwarded-for ⇒ lấy x-real-ip", () => {
    const headers = new Headers({ "x-real-ip": "203.0.113.7", "x-forwarded-for": "198.51.100.23, 203.0.113.7" });
    expect(realClientIpFrom(headers)).toBe("203.0.113.7");
  });

  it("U11-b: chỉ có x-forwarded-for ⇒ null (KHÔNG lấy x-forwarded-for)", () => {
    const headers = new Headers({ "x-forwarded-for": "198.51.100.23" });
    expect(realClientIpFrom(headers)).toBeNull();
  });

  it("U11-c: x-real-ip rỗng ⇒ null", () => {
    expect(realClientIpFrom(new Headers({ "x-real-ip": "" }))).toBeNull();
  });
});

describe("backendInternalUrl — địa chỉ máy chủ nội bộ, đọc lúc GỌI", () => {
  it("U11-d: có BACKEND_INTERNAL_URL ⇒ trả đúng giá trị ấy", () => {
    vi.stubEnv("BACKEND_INTERNAL_URL", "http://backend:8000");
    expect(backendInternalUrl()).toBe("http://backend:8000");
  });

  it.each([
    ["thiếu", undefined],
    ["rỗng", ""],
  ])("U11-e: BACKEND_INTERNAL_URL %s ⇒ null (không tự lùi về địa chỉ công khai)", (_ten, value) => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://qlts.tnpc.edu.vn");
    vi.stubEnv("BACKEND_INTERNAL_URL", value);
    expect(backendInternalUrl()).toBeNull();
  });
});
