/**
 * Phần mà ca của `sheet` / `dialog` không dựng được: Radix báo cú chạm sau khi nhấc tay, lúc ấy thông báo có thể đã bị gỡ khỏi
 * khung thông báo — cú chạm vẫn là chạm vào thông báo.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { keepOpenOnToastInteraction } from "./keep-open-on-toast";

function cham(html: string, chon: string) {
  document.body.innerHTML = html;
  const dich = document.querySelector(chon)!;
  dich.closest("[data-sonner-toast]")?.remove();
  const suKien = new CustomEvent("outside", {
    cancelable: true,
    detail: { originalEvent: { target: dich } as unknown as Event },
  });
  const noiDung = vi.fn();
  keepOpenOnToastInteraction(noiDung)(suKien);
  return { giuMo: suKien.defaultPrevented, noiDung };
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("keepOpenOnToastInteraction", () => {
  it("thông báo vừa bị gỡ khỏi khung thông báo: vẫn giữ khung mở, vẫn gọi hàm của nơi dùng", () => {
    const { giuMo, noiDung } = cham(
      "<ol data-sonner-toaster><li data-sonner-toast><b>Chữ</b></li></ol>",
      "b"
    );
    expect(giuMo).toBe(true);
    expect(noiDung).toHaveBeenCalledTimes(1);
  });

  it("chỗ khác của trang: không giữ", () => {
    const { giuMo, noiDung } = cham("<main><b>Chữ</b></main>", "b");
    expect(giuMo).toBe(false);
    expect(noiDung).toHaveBeenCalledTimes(1);
  });
});
