import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { LeadTimelineTab } from "./LeadTimelineTab";

const updateMutate = vi.fn();

const luot = (id: number, timestamp: string, data: object) => ({
  type: "consultation",
  timestamp,
  data: { id, method: "phone", ...data },
});

const timeline = [
  // Hẹn đã bị lượt sau thay: giờ vẫn còn ở phía trước nhưng không ai được nhắc nữa.
  luot(8, "2030-03-01T03:00:00Z", { scheduled_at: "2099-01-20T02:00:00Z" }),
  // Hẹn đang trễ: giờ đã qua nhưng vẫn còn hiệu lực.
  luot(9, "2030-03-02T03:00:00Z", {
    scheduled_at: "2020-05-10T02:00:00Z",
    is_active_appointment: true,
    can_reschedule: true,
  }),
];

vi.mock("@/hooks/useLeads", () => ({
  useLeadTimeline: () => ({ data: timeline, isLoading: false }),
  useDeleteConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: false }),
}));
vi.mock("@/components/common/form", () => ({
  DateTimePicker: ({ onChange }: { onChange: (value: Date) => void }) => (
    <button type="button" onClick={() => onChange(new Date("2030-01-12T02:00:00Z"))}>
      Chọn giờ khác
    </button>
  ),
}));
vi.mock("./ConsultationDialog", () => ({ ConsultationDialog: () => null }));

describe("Dòng thời gian: lịch hẹn", () => {
  beforeEach(() => updateMutate.mockReset());

  it("huỷ hẹn chỉ bỏ giờ, không gửi kết quả nào đè lên kết quả đã ghi", () => {
    render(<LeadTimelineTab leadId={1} />);

    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));
    expect(screen.getByText(/Lead sẽ không còn lịch hẹn nào và không ai được nhắc nữa/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hủy lịch hẹn" }));

    expect(updateMutate).toHaveBeenCalledTimes(1);
    expect(updateMutate.mock.calls[0][0]).toEqual({
      leadId: 1,
      consultationId: 9,
      data: { scheduled_at: null, expected_scheduled_at: "2020-05-10T02:00:00Z" },
    });
  });

  it("dời hẹn gửi kèm giờ màn hình đang thấy, để không ghi đè giờ người khác vừa đổi", () => {
    render(<LeadTimelineTab leadId={1} />);

    fireEvent.click(screen.getByRole("button", { name: "Dời" }));
    fireEvent.click(screen.getByRole("button", { name: "Chọn giờ khác" }));
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));

    expect(updateMutate.mock.calls.map(([sent]) => sent)).toEqual([
      {
        leadId: 1,
        consultationId: 9,
        data: {
          scheduled_at: "2030-01-12T02:00:00.000Z",
          expected_scheduled_at: "2020-05-10T02:00:00Z",
        },
      },
    ]);
  });

  it("bản đầy đủ tô nổi hẹn còn hiệu lực, không tô theo giờ", () => {
    render(<LeadTimelineTab leadId={1} />);

    expect(screen.getByText(/Hẹn .*10\/05/).parentElement).toHaveClass("text-primary");
    expect(screen.getByText(/Hẹn .*20\/01/).parentElement).not.toHaveClass("text-primary");
  });

  it("bản gọn cũng vậy", () => {
    render(<LeadTimelineTab leadId={1} compact />);

    expect(screen.getByText(/Hẹn 10\/05/)).toHaveClass("text-info-600");
    expect(screen.getByText(/Hẹn 20\/01/)).not.toHaveClass("text-info-600");
  });
});
