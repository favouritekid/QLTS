import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { ActionBanner } from "./ActionBanner";
import type { Lead } from "@/types/lead.types";

vi.mock("@/hooks/useClientNow", () => ({
  useClientNow: () => Date.parse("2030-03-05T03:00:00Z"),
}));

const lead = (phone: string) =>
  ({
    id: 1,
    full_name: "Nguyễn Văn Thử",
    phone,
    lead_score: 80,
    is_hot_lead: true,
    consultation_count: 0,
    next_activity_at: null,
  }) as unknown as Lead;

describe("Băng việc cần làm — nút Gọi", () => {
  it("là liên kết tel: thật", () => {
    render(<ActionBanner lead={lead("0900000000")} />);
    expect(screen.getByRole("link", { name: "Gọi Nguyễn Văn Thử, 0900 000 000" })).toHaveAttribute(
      "href",
      "tel:0900000000",
    );
  });

  it("không có số thì không có nút Gọi", () => {
    render(<ActionBanner lead={lead("")} />);
    expect(screen.getByText("LEAD TIỀM NĂNG CAO")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByText(/^(Gọi|Chép) /)).toBeNull();
  });
});
