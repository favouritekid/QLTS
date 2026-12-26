// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DateTimePicker } from "./DateTimePicker";

/** Màn hình và máy chủ đều tính giờ hẹn tới phút: ô chọn giờ không được để lọt phần giây của lúc bấm. */
describe("DateTimePicker: chọn cách nào cũng ra giờ tròn phút", () => {
  beforeEach(() => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2030, 0, 10, 14, 30, 42, 123));
  });

  afterEach(() => vi.useRealTimers());

  it.each([
    ["Hôm nay", new Date(2030, 0, 10, 14, 30)],
    ["05", new Date(2030, 0, 10, 14, 5)],
    ["SA", new Date(2030, 0, 10, 9, 30)],
  ])("bấm %s", (nut, gio) => {
    const onChange = vi.fn();
    render(<DateTimePicker open onOpenChange={vi.fn()} onChange={onChange} />);

    // Cột giờ đứng trước cột phút: "05" có ở cả hai, nút sau cùng là phút.
    fireEvent.click(screen.getAllByRole("button", { name: nut }).at(-1)!);

    expect(onChange.mock.calls).toEqual([[gio]]);
  });
});
