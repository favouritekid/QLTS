import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { LeadTimelineTab } from "./LeadTimelineTab";

const timeline = [
  { type: "consultation", timestamp: "2030-03-05T03:00:00Z", description: "Lượt tư vấn", data: { id: 9, method: "zalo" } },
];

vi.mock("@/hooks/useLeads", () => ({
  useLeadTimeline: () => ({ data: timeline, isLoading: false }),
  useDeleteConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: vi.fn(), isPending: false }),
}));
vi.mock("@/hooks/usePipeline", () => ({ useConsultationStatuses: () => ({ data: [] }) }));
vi.mock("./ConsultationDialog", () => ({ ConsultationDialog: () => null }));

describe("Dòng thời gian — phương thức Zalo", () => {
  it('bản đầy đủ in chữ "Zalo"', () => {
    render(<LeadTimelineTab leadId={1} />);
    expect(screen.getByText("Zalo")).toBeInTheDocument();
  });

  it('bản gọn đặt tên "Zalo" cho biểu tượng', () => {
    render(<LeadTimelineTab leadId={1} compact />);
    expect(screen.getByRole("img", { name: "Zalo" })).toBeInTheDocument();
  });
});
