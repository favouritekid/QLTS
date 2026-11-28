// src/lib/auth/login-reason-message.test.ts
/**
 * Gói C R43 (owner duyệt nguyên câu 28-11-2026) — câu trang đăng nhập hiện cho
 * `reason=session_mismatch`, và KHÔNG hiện gì cho mọi giá trị khác.
 *
 * Câu được viết LẠI nguyên văn ở đây (không import từ module): đổi một chữ ở
 * nguồn là test đỏ — đây là bản owner duyệt, không phải bản "đang chạy".
 */
import { describe, it, expect } from "vitest";

import { getLoginReasonMessage } from "./login-reason-message";

describe("R43 — câu theo `reason` ở trang đăng nhập", () => {
  it("`session_mismatch` ⇒ đúng NGUYÊN VĂN câu owner duyệt", () => {
    expect(getLoginReasonMessage("session_mismatch")).toBe(
      "Phiên đăng nhập trên trình duyệt này đã thay đổi. Vui lòng đăng nhập lại.",
    );
  });

  it.each<[string, string | null | undefined]>([
    ["không có `reason`", null],
    ["undefined", undefined],
    ["chuỗi rỗng", ""],
    ["mã đang được tạo ở nơi khác nhưng CHƯA duyệt câu", "session_expired"],
    ["khác hoa/thường", "SESSION_MISMATCH"],
    ["thừa dấu cách", "session_mismatch "],
    ["tên thuộc tính của Object: constructor", "constructor"],
    ["tên thuộc tính của Object: __proto__", "__proto__"],
    ["tên thuộc tính của Object: toString", "toString"],
  ])("giá trị không nằm trong danh sách trắng (%s) ⇒ null", (_ten, reason) => {
    expect(getLoginReasonMessage(reason)).toBeNull();
  });
});
