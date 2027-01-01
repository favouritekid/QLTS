import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { LeadTimelineTab } from "./LeadTimelineTab";

const updateMutate = vi.fn();
let isUpdating = false;

const luot = (id: number, timestamp: string, data: object) => ({
  type: "consultation",
  timestamp,
  data: { id, method: "phone", ...data },
});

const initialTimeline = [
  // Mã của lượt giao lead đếm riêng nên trùng được với mã lượt tư vấn.
  { type: "assignment", timestamp: "2030-02-28T03:00:00Z", data: { id: 9, method: "manual" } },
  // Hẹn đã bị lượt sau thay: giờ vẫn còn ở phía trước nhưng không ai được nhắc nữa.
  luot(8, "2030-03-01T03:00:00Z", { scheduled_at: "2099-01-20T02:00:00Z" }),
  // Hẹn đang trễ: giờ đã qua nhưng vẫn còn hiệu lực.
  luot(9, "2030-03-02T03:00:00Z", {
    scheduled_at: "2020-05-10T02:00:00Z",
    is_active_appointment: true,
    can_reschedule: true,
    can_edit: true,
  }),
];
let timeline: { type: string; timestamp: string; data: object }[] = initialTimeline;

vi.mock("@/hooks/useLeads", () => ({
  useLeadTimeline: () => ({ data: timeline, isLoading: false }),
  useDeleteConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: isUpdating }),
}));
vi.mock("@/components/common/form", () => ({
  DateTimePicker: ({ onChange }: { onChange: (value: Date) => void }) => (
    <button type="button" onClick={() => onChange(new Date("2030-01-12T02:00:00Z"))}>
      Chọn giờ khác
    </button>
  ),
}));
vi.mock("./ConsultationDialog", () => ({
  ConsultationDialog: (props: {
    open: boolean;
    consultation: { scheduled_at?: string | null } | null;
    currentScheduledAt?: string | null;
  }) =>
    props.open ? (
      <p>
        Sửa: lúc mở {String(props.consultation?.scheduled_at)}, hiện tại {String(props.currentScheduledAt)}
      </p>
    ) : null,
}));

describe("Dòng thời gian: lịch hẹn", () => {
  beforeEach(() => {
    updateMutate.mockReset();
    isUpdating = false;
    timeline = initialTimeline;
  });

  it("đang mở hộp Sửa mà hẹn đổi: đưa giờ mới sang, giữ nguyên bản lúc mở để không mất chữ đang gõ", () => {
    const opened = "2020-05-10T02:00:00Z";
    const { rerender } = render(<LeadTimelineTab leadId={1} />);
    // Lượt 9 mới nhất nên đứng đầu; chỉ nó sửa được nên chỉ nó có nút mở khung chọn.
    const menu = document.querySelector('[aria-haspopup="menu"]') as HTMLElement;
    fireEvent.keyDown(menu, { key: "Enter" });
    fireEvent.click(screen.getByRole("menuitem", { name: "Sửa" }));
    expect(screen.getByText(`Sửa: lúc mở ${opened}, hiện tại ${opened}`)).toBeInTheDocument();

    for (const [scheduled_at, current] of [
      ["2099-02-01T02:00:00Z", "2099-02-01T02:00:00Z"],
      [undefined, "null"],
    ]) {
      timeline = [...initialTimeline.slice(0, 2), luot(9, "2030-03-02T03:00:00Z", { scheduled_at })];
      rerender(<LeadTimelineTab leadId={1} />);
      expect(screen.getByText(`Sửa: lúc mở ${opened}, hiện tại ${current}`)).toBeInTheDocument();
    }

    // Lượt đang sửa bị người khác xoá: không còn biết giờ hiện tại, máy chủ sẽ báo không tìm thấy.
    timeline = initialTimeline.slice(0, 2);
    rerender(<LeadTimelineTab leadId={1} />);
    expect(screen.getByText(`Sửa: lúc mở ${opened}, hiện tại undefined`)).toBeInTheDocument();
  });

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

  it("đang gửi thì không bấm huỷ được lần nữa", () => {
    isUpdating = true;
    render(<LeadTimelineTab leadId={1} />);

    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));

    expect(screen.getByRole("button", { name: "Đang hủy…" })).toBeDisabled();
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
