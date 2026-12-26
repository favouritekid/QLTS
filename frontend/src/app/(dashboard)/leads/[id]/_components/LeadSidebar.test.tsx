import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { LeadSidebar } from "./LeadSidebar";
import type { Lead } from "@/types/lead.types";

const lead = (phone: string) =>
  ({
    id: 1,
    full_name: "Nguyễn Văn Thử",
    phone,
    lead_score: 10,
    consultation_count: 0,
    created_at: "2030-03-01T00:00:00Z",
  }) as unknown as Lead;

describe("Cột thông tin lead — nút Gọi", () => {
  it("là liên kết tel: thật", () => {
    render(<LeadSidebar lead={lead("0900000000")} />);
    expect(screen.getByRole("link", { name: "Gọi Nguyễn Văn Thử" })).toHaveAttribute("href", "tel:0900000000");
  });

  it("không có số thì không có nút Gọi", () => {
    render(<LeadSidebar lead={lead("")} />);
    expect(screen.queryByRole("link", { name: /^Gọi/ })).toBeNull();
  });
});
