import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { LeadInfoTabs } from "./LeadInfoTabs";
import type { Lead, TimelineItem } from "@/types/lead.types";

const lead = { id: 1, full_name: "Nguyễn Văn Thử", phone: "0900000000" } as unknown as Lead;
const timeline = [
  { type: "consultation", timestamp: "2030-03-05T03:00:00Z", description: "Lượt tư vấn", data: { id: 9, method: "zalo" } },
] as unknown as TimelineItem[];

describe("Thẻ Lịch sử nói thật về dữ liệu đang hiện", () => {
  const CHUA_CO = "Chưa có lịch sử tư vấn";
  const moThe = (them: Partial<React.ComponentProps<typeof LeadInfoTabs>>) => {
    render(<LeadInfoTabs lead={lead} {...them} />);
    fireEvent.click(screen.getByRole("button", { name: /Lịch sử/ }));
  };

  it("tải lại hỏng: vẫn hiện dữ liệu cũ, nói rõ là cũ, bấm được tải lại", () => {
    const taiLai = vi.fn();
    moThe({ timeline, timelineState: "outdated", onReloadTimeline: taiLai });
    expect(
      screen.getByText("Chưa cập nhật được dòng thời gian, đang hiện dữ liệu cũ")
    ).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Zalo" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Tải lại" }));
    expect(taiLai).toHaveBeenCalledTimes(1);
  });

  it("chưa từng tải được: không nói là chưa có lịch sử", () => {
    moThe({ timelineState: "unavailable" });
    expect(screen.getByText("Chưa tải được dòng thời gian")).toBeInTheDocument();
    expect(screen.queryByText(CHUA_CO)).toBeNull();
  });

  it("đang tải lần đầu: nói đang tải, chưa kết luận", () => {
    moThe({});
    expect(screen.getByText("Đang tải lịch sử tư vấn…")).toBeInTheDocument();
    expect(screen.queryByText(CHUA_CO)).toBeNull();
  });

  it("tải xong mà rỗng thật: nói chưa có lịch sử", () => {
    moThe({ timeline: [] });
    expect(screen.getByText(CHUA_CO)).toBeInTheDocument();
  });
});

describe("Thẻ Lịch sử của lead: mục phân công", () => {
  it("cũng có cán bộ và cách giao, nhưng không hiện như một lượt tư vấn", () => {
    const phanCong = {
      type: "assignment",
      timestamp: "2030-03-04T03:00:00Z",
      description: "Phân công cán bộ",
      data: { id: 3, method: "zalo", officer: { full_name: "Cán Bộ Nhận Lead" } },
    };
    render(<LeadInfoTabs lead={lead} timeline={[phanCong] as unknown as TimelineItem[]} />);
    fireEvent.click(screen.getByRole("button", { name: /Lịch sử/ }));

    expect(screen.getByText("Phân công cán bộ")).toBeInTheDocument();
    expect(screen.queryByText("Cán Bộ Nhận Lead")).toBeNull();
    expect(screen.queryByRole("img", { name: "Zalo" })).toBeNull();
  });
});

describe("Thẻ Lịch sử của lead: giờ hẹn", () => {
  it("chỉ tô nổi hẹn còn hiệu lực, dù hẹn kia cũng ở phía trước", () => {
    const luot = (id: number, scheduled_at: string, is_active_appointment: boolean) => ({
      type: "consultation",
      timestamp: `2030-03-0${id}T03:00:00Z`,
      data: { id, method: "phone", scheduled_at, is_active_appointment },
    });
    render(
      <LeadInfoTabs
        lead={lead}
        timeline={
          [
            luot(2, "2099-05-10T02:00:00Z", true),
            luot(1, "2099-01-20T02:00:00Z", false),
          ] as unknown as TimelineItem[]
        }
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /Lịch sử/ }));

    expect(screen.getByText(/^Hẹn: .*10\D0?5/).parentElement).toHaveClass("text-info-600");
    expect(screen.getByText(/^Hẹn: .*20\D0?1/).parentElement).not.toHaveClass("text-info-600");
  });
});

describe("Thẻ Lịch sử của lead — phương thức Zalo", () => {
  it('biểu tượng của lượt Zalo mang tên "Zalo"', () => {
    render(<LeadInfoTabs lead={lead} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: /Lịch sử/ }));
    expect(screen.getByRole("img", { name: "Zalo" })).toBeInTheDocument();
  });
});
