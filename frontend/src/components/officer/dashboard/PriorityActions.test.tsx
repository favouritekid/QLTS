import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/hooks/officer/useOfficerRecommendations", () => ({
  useOfficerRecommendations: () => ({ data: { recommendations: [] }, isLoading: false }),
}));
vi.mock("@/contexts/DashboardDateContext", () => ({
  useDashboardDate: () => ({ startDate: undefined, endDate: undefined }),
}));

import { ActionInsightsPanel } from "./ActionInsightsPanel";
import { PriorityActionCard, type PriorityAction } from "./PriorityActionCard";
import { PriorityActionsPanel } from "./PriorityActionsPanel";

function action(overrides: Partial<PriorityAction> = {}): PriorityAction {
  return {
    id: "a1",
    type: "follow_up",
    priority: "medium",
    lead_id: 1,
    lead_name: "Nguyễn Văn Thử",
    lead_score: 50,
    reason: "Cần chăm sóc tiếp",
    due_at: null,
    phone: "0900000000",
    ...overrides,
  };
}

// Thứ tự CỐ Ý không theo điểm, loại hay mức ưu tiên: giao diện mà xếp lại là lộ ngay.
const TYPES = ["scheduled", "new_lead", "scheduled", "follow_up", "overdue", "hot_lead"] as const;
const PRIORITIES = ["urgent", "high", "high", "medium", "medium", "urgent"] as const;
const TEN_ACTIONS = Array.from({ length: 10 }, (_, i) =>
  action({
    id: `a${i}`,
    lead_id: 100 + i,
    lead_name: `Lead thứ ${i}`,
    lead_score: (i * 37) % 100,
    type: TYPES[i % TYPES.length],
    priority: PRIORITIES[i % PRIORITIES.length],
  }),
);

const shownNames = () => screen.getAllByRole("link", { name: /^Lead thứ/ }).map((a) => a.textContent);

describe("Thẻ việc ưu tiên — nút Gọi", () => {
  it("là liên kết tel: thật, nêu tên lead, không nằm trong liên kết mở lead", () => {
    render(<PriorityActionCard action={action()} />);
    const call = screen.getByRole("link", { name: "Gọi Nguyễn Văn Thử" });
    expect(call).toHaveAttribute("href", "tel:0900000000");
    expect(call.parentElement?.closest("a")).toBeNull();
    expect(screen.getByText("0900 000 000")).toBeInTheDocument();
  });

  it.each([null, ""])("không có số (%j) thì không có nút Gọi", (phone) => {
    const { container } = render(<PriorityActionCard action={action({ phone })} />);
    expect(screen.queryByRole("link", { name: /^Gọi/ })).toBeNull();
    expect(container.querySelector('a[href^="tel:"]')).toBeNull();
  });

  it("nút Zalo vẫn mở cuộc chat Zalo", () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    render(<ActionInsightsPanel actions={[action()]} />);
    fireEvent.click(screen.getByRole("button", { name: "Chat Zalo" }));
    expect(open).toHaveBeenCalledWith("https://zalo.me/0900000000", "_blank");
  });

  it("nút chỉ ẩn trên thiết bị rê chuột được, và hiện lại khi có tiêu điểm", () => {
    render(<PriorityActionCard action={action()} />);
    const group = screen.getByRole("link", { name: "Gọi Nguyễn Văn Thử" }).parentElement as HTMLElement;
    expect(group.className).not.toMatch(/(^|\s)opacity-0(\s|$)/);
    expect(group).toHaveClass("[@media(hover:hover)]:opacity-0");
    expect(group).toHaveClass("[@media(hover:hover)]:group-hover:opacity-100");
    expect(group).toHaveClass("[@media(hover:hover)]:group-focus-within:opacity-100");
  });
});

describe("Thẻ việc ưu tiên — máy chuột", () => {
  const originalMatchMedia = window.matchMedia;
  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  it("không vẽ nút gọi, không có nút chép; chỉ còn số bấm là chép", () => {
    window.matchMedia = ((query: string) => ({
      matches: query === "(hover: hover) and (pointer: fine)",
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as Window["matchMedia"];
    render(<PriorityActionCard action={action()} />);
    expect(screen.queryByRole("link", { name: /^Gọi/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Chép số/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Chép số của Nguyễn Văn Thử, 0900 000 000" })).toHaveTextContent(
      "0900 000 000",
    );
  });
});

it("máy chạm, ô ghi hai số: không có nút gọi nào, chỉ chép được", () => {
  render(<PriorityActionCard action={action({ phone: "0900000000/0900000001" })} />);
  expect(screen.queryByRole("link", { name: /^Gọi/ })).toBeNull();
  expect(screen.getByText("0900000000/0900000001")).toHaveAccessibleName(
    "Chép số của Nguyễn Văn Thử, 0900000000/0900000001",
  );
});

describe("Thẻ việc ưu tiên — giờ hẹn theo giờ Việt Nam", () => {
  it("hiện giờ Việt Nam khi câu lý do không nêu giờ", () => {
    render(<PriorityActionCard action={action({ type: "hot_lead", due_at: "2030-03-04T20:15:00+00:00" })} />);
    expect(screen.getByText("Hẹn 03:15 05/03")).toBeInTheDocument();
  });

  it.each([
    ["việc loại lịch hẹn", { type: "scheduled" as const, reason: "Hẹn lúc 03:15 hôm nay" }],
    ["câu lý do đã nêu đúng giờ", { type: "follow_up" as const, reason: "Đã hẹn 05/03 03:15" }],
  ])("không lặp giờ: %s", (_ten, extra) => {
    render(<PriorityActionCard action={action({ ...extra, due_at: "2030-03-04T20:15:00+00:00" })} />);
    expect(screen.queryByText("Hẹn 03:15 05/03")).toBeNull();
  });
});

describe("Danh sách việc ưu tiên — giữ nguyên thứ tự và số lượng backend trả", () => {
  beforeEach(() => vi.clearAllMocks());

  it("bảng Hành động & Khuyến nghị hiện đủ 10 việc đúng thứ tự", () => {
    render(<ActionInsightsPanel actions={TEN_ACTIONS} />);
    expect(shownNames()).toEqual(TEN_ACTIONS.map((a) => a.lead_name));
  });

  it("bảng Ưu tiên hàng đầu hiện đủ 10 việc đúng thứ tự", () => {
    render(<PriorityActionsPanel actions={TEN_ACTIONS} />);
    expect(shownNames()).toEqual(TEN_ACTIONS.map((a) => a.lead_name));
  });
});
