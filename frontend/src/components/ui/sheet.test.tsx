/**
 * Khung trượt và thông báo: thông báo nằm ngoài khung, nhưng bấm nút của nó ("Huỷ", "Sao chép ghi chú") không được đóng khung.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Sheet, SheetContent, SheetDescription, SheetTitle } from "./sheet";

function moKhung(xuLy: Partial<React.ComponentProps<typeof SheetContent>> = {}) {
  const doiMo = vi.fn();
  render(
    <>
      <div data-sonner-toaster="">
        <button type="button">
          <span>Huỷ</span>
        </button>
      </div>
      <button type="button">Ngoài khung</button>
      <Sheet open onOpenChange={doiMo}>
        <SheetContent {...xuLy}>
          <SheetTitle>Chi tiết</SheetTitle>
          <SheetDescription>Nội dung</SheetDescription>
        </SheetContent>
      </Sheet>
    </>
  );
  // Radix gắn bộ nghe "bấm ra ngoài" sau một nhịp.
  act(() => void vi.runOnlyPendingTimers());
  return doiMo;
}

const bam = (chu: string) => {
  const dich = screen.getByText(chu);
  fireEvent.pointerDown(dich, { button: 0, pointerType: "mouse" });
  fireEvent.click(dich);
};

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("SheetContent — bấm ra ngoài", () => {
  it("bấm nút trong thông báo: khung giữ nguyên", () => {
    const doiMo = moKhung();
    bam("Huỷ");
    expect(doiMo).not.toHaveBeenCalled();
  });

  it("bấm chỗ khác ngoài khung: khung đóng như thường", () => {
    const doiMo = moKhung();
    bam("Ngoài khung");
    expect(doiMo).toHaveBeenCalledWith(false);
  });

  it("vẫn gọi hàm xử lý của nơi dùng, và nơi dùng vẫn chặn được việc đóng", () => {
    const onInteractOutside = vi.fn((e: Event) => e.preventDefault());
    const onPointerDownOutside = vi.fn();
    const doiMo = moKhung({ onInteractOutside, onPointerDownOutside });
    bam("Huỷ");
    expect(onInteractOutside).toHaveBeenCalledTimes(1);
    expect(onPointerDownOutside).toHaveBeenCalledTimes(1);
    bam("Ngoài khung");
    expect(onInteractOutside).toHaveBeenCalledTimes(2);
    expect(onPointerDownOutside).toHaveBeenCalledTimes(2);
    expect(doiMo).not.toHaveBeenCalled();
  });
});
