import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { LeadInfoTabs } from "./LeadInfoTabs";
import type { Lead, TimelineItem } from "@/types/lead.types";

const lead = { id: 1, full_name: "Nguyễn Văn Thử", phone: "0900000000" } as unknown as Lead;
const timeline = [
  { type: "consultation", timestamp: "2030-03-05T03:00:00Z", description: "Lượt tư vấn", data: { id: 9, method: "zalo" } },
] as unknown as TimelineItem[];

describe("Thẻ Lịch sử của lead — phương thức Zalo", () => {
  it('biểu tượng của lượt Zalo mang tên "Zalo"', () => {
    render(<LeadInfoTabs lead={lead} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: /Lịch sử/ }));
    expect(screen.getByRole("img", { name: "Zalo" })).toBeInTheDocument();
  });
});
