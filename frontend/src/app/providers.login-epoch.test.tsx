/**
 * Gói C R44 — WIRING: `Providers` phải thật sự cài listener sự kiện `storage`
 * của kỷ nguyên đăng nhập (`lib/auth/login-epoch-listener.ts`).
 *
 * Các ca ở `login-epoch-listener.test.ts` gọi thẳng `handleLoginEpochStorageEvent`
 * / `installLoginEpochListener`, nên chúng chứng minh LOGIC của listener chứ không
 * chứng minh có ai gọi nó khi ứng dụng chạy. Xoá dòng `useEffect(() =>
 * installLoginEpochListener(), [])` ở `providers.tsx` thì mọi ca đó vẫn xanh trong
 * khi tab không còn phản ứng với lần đăng nhập của tab khác. Test này dựng
 * `Providers` THẬT rồi bắn sự kiện `storage` thật lên `window`.
 *
 * Dùng sự kiện CÙNG người (không đụng vào chặn request / tải lại) và đo hệ quả
 * công khai duy nhất của listener ở mọi trường hợp: thế hệ phiên của tab tăng.
 */
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { getAuthGeneration, LOGIN_EPOCH_KEY } from "@/lib/api/session-flags";

import { Providers } from "./providers";

// Providers nạp socket client kiểu lazy trong useEffect — không liên quan gì ở đây.
vi.mock("@/lib/socket/client", () => ({
  socketService: { onReconnect: vi.fn() },
}));

describe("Providers / listener kỷ nguyên đăng nhập", () => {
  it("sự kiện `storage` của kỷ nguyên (tab khác đăng nhập) ⇒ tab này sang thế hệ phiên mới", () => {
    render(
      <Providers>
        <div />
      </Providers>,
    );
    const truoc = getAuthGeneration();

    window.dispatchEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: JSON.stringify({ e: "cu", u: 1 }),
        newValue: JSON.stringify({ e: "moi", u: 1 }),
      }),
    );

    expect(getAuthGeneration()).toBe(truoc + 1);
  });
});
