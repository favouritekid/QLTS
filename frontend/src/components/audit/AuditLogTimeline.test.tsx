import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { AuditLogTimeline } from "./AuditLogTimeline";

const REASON = "Huỷ lịch hẹn (lượt tư vấn #9)";

vi.mock("@/hooks/useAuditLogs", () => ({
  useEntityAuditHistory: () => ({
    data: {
      total: 1,
      has_more: false,
      items: [
        {
          id: 1,
          action: "updated",
          created_at: "2030-01-10T03:00:00Z",
          reason: REASON,
          changes: {
            scheduled_at: { old: "2030-01-10T14:30:00.654321", new: null },
            full_name: { old: "Nguyễn An", new: "Nguyễn Bình" },
          },
        },
      ],
    },
  }),
}));

describe("Nhật ký của lead: đổi lịch hẹn", () => {
  it("nói giờ hẹn cũ và mới bằng tiếng Việt, không in chuỗi máy", () => {
    render(<AuditLogTimeline entityType="Lead" entityId={1} />);

    expect(screen.getByText(REASON)).toBeInTheDocument();
    expect(screen.getByText("Giờ hẹn:")).toBeInTheDocument();
    expect(screen.getByText("14:30 10/01/2030")).toBeInTheDocument();
    expect(screen.getByText("(trống)")).toBeInTheDocument();
    expect(screen.getByText("Nguyễn Bình")).toBeInTheDocument();
  });
});
