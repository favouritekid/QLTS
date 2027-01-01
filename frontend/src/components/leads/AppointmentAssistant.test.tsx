import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, act, fireEvent } from "@testing-library/react";

import { AppointmentAssistant } from "./AppointmentAssistant";

// Mock hook dữ liệu — cô lập khỏi React Query / network. useServerNow +
// useAppointmentNudges chạy THẬT để kiểm hành vi nudge theo thời gian.
vi.mock("@/hooks/useMyAppointments", () => ({
  useMyAppointments: vi.fn(),
  isForbiddenError: vi.fn(() => false),
}));
import { useMyAppointments, isForbiddenError } from "@/hooks/useMyAppointments";

const mockUse = useMyAppointments as unknown as ReturnType<typeof vi.fn>;

// Gói 403 (owner 08-12): trợ lý chỉ vẽ + gọi API khi người này được vào "Danh sách lead" theo menu máy chủ (`useNavPathGate`).
// Mặc định MỞ (các ca bên dưới đo nudge / badge, không đo cổng); cổng thật có test riêng: `layouts/an-lich-hen-theo-quyen.test.tsx`.
// Hàm thường (cấu hình `mockReset: true` xoá cài đặt của vi.fn giữa các ca).
const cong = vi.hoisted(() => ({ mo: true }));
vi.mock("@/hooks/useNavPathGate", () => ({
  useNavPathGate: () => () => cong.mo,
}));

const BASE = new Date("2026-07-13T02:58:00.000Z");
const iso = (offsetMs: number) => new Date(BASE.getTime() + offsetMs).toISOString();

// Tick từng giây MỘT (mỗi lần 1 act = 1 flush) — mô phỏng đúng nhịp setInterval
// 1s thật: engine "arm khi thấy tương lai" cần quan sát hẹn ở từng mốc trước khi
// nó chạm giờ. (Nhảy `advanceTimersByTime(4000)` một phát bị React gộp thành 1
// render → bỏ qua các mốc trung gian → không giống thực tế.)
function tick(seconds: number) {
  for (let i = 0; i < seconds; i++) {
    act(() => {
      vi.advanceTimersByTime(1000);
    });
  }
}

function appt(
  id: number,
  offsetMs: number,
  is_overdue: boolean,
  name = `Lead ${id}`,
) {
  return {
    lead_id: id,
    lead_name: name,
    phone: `090000000${id}`,
    source: "Website",
    scheduled_at: iso(offsetMs),
    is_overdue,
    degree_level: "Cao đẳng",
    major: "Dược",
    officer_name: null,
  };
}

function resp(
  scope: "own" | "all",
  appointments: ReturnType<typeof appt>[],
  overdue_count = 0,
  upcoming_count = 0,
) {
  return {
    data: { server_time: BASE.toISOString(), scope, overdue_count, upcoming_count, appointments },
    isLoading: false,
    isError: false,
  };
}

/** Kịch bản mặc định: 1 hẹn đã quá giờ (đã lỡ) + 1 hẹn chạm giờ sau +3s. */
function data(scope: "own" | "all") {
  return resp(
    scope,
    [appt(1, -3600_000, true, "Nguyễn Văn Bình"), appt(2, 3000, false, "Bùi Hoan")],
    1,
    1,
  );
}

describe("AppointmentAssistant — trợ lý nhắc hẹn", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    vi.mocked(isForbiddenError).mockReturnValue(false); // reset (clearAllMocks giữ impl)
    cong.mo = true;
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("bong bóng hiện badge số hẹn trễ (lớp A)", () => {
    mockUse.mockReturnValue(data("own"));
    render(<AppointmentAssistant />);
    expect(
      screen.getByRole("button", { name: /Trợ lý nhắc hẹn · 1 hẹn trễ/ }),
    ).toBeInTheDocument();
  });

  it("nudge TỰ BUNG khi hẹn tới giờ — tư vấn viên (scope=own, lớp B)", () => {
    mockUse.mockReturnValue(data("own"));
    render(<AppointmentAssistant />);

    // Chưa tới giờ → chưa có nudge
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    // Trôi 4s (server_now vượt mốc hẹn +3s) → nudge bung
    tick(4);

    const toast = screen.getByRole("alertdialog", { name: "Nhắc gọi lại" });
    expect(toast).toBeInTheDocument();
    expect(screen.getByText(/Tới giờ gọi lại/)).toBeInTheDocument();
    expect(screen.getByText("Bùi Hoan")).toBeInTheDocument();
    // Gọi ngay = tel: của hẹn tới giờ
    const call = screen.getByRole("link", { name: "Gọi Bùi Hoan, 0900 000 002" });
    expect(call).toHaveAttribute("href", "tel:0900000002");
    expect(call).toHaveTextContent("Gọi 0900 000 002");
    // Hẹn đã-quá-giờ lúc tải KHÔNG bung (đã ghi nhận là "đã lỡ")
    expect(screen.queryByText("Nguyễn Văn Bình")).not.toBeInTheDocument();
  });

  it("KHÔNG nudge cho admin/manager (scope=all quá ồn)", () => {
    mockUse.mockReturnValue(data("all"));
    render(<AppointmentAssistant />);
    tick(4);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("ẩn HẲN trợ lý khi role bị Casbin deny (403) — không hiện bong bóng", () => {
    // accountant/user: endpoint trả 403 → isForbiddenError=true → widget null.
    vi.mocked(isForbiddenError).mockReturnValue(true);
    mockUse.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: { response: { status: 403 } },
    });
    const { container } = render(<AppointmentAssistant />);
    expect(container).toBeEmptyDOMElement();
    expect(
      screen.queryByRole("button", { name: /Trợ lý nhắc hẹn/ }),
    ).not.toBeInTheDocument();
  });

  it("cổng menu 'Danh sách lead' đóng ⇒ KHÔNG vẽ bong bóng và hỏi lịch hẹn với enabled=false (gói 403)", () => {
    // Dữ liệu còn trong bộ nhớ đệm cũng không được làm bong bóng hiện lại: cổng đóng là quyết định ở mức thành phần.
    cong.mo = false;
    mockUse.mockReturnValue(data("own"));
    const { container } = render(<AppointmentAssistant />);
    expect(container).toBeEmptyDOMElement();
    expect(mockUse).toHaveBeenCalled();
    for (const lan of mockUse.mock.calls) expect(lan[0]).toBe(false);
  });

  it("dời lịch → nudge LẠI đúng giờ mới (khóa dedupe lead@scheduled_at)", () => {
    mockUse.mockReturnValue(resp("own", [appt(7, 3000, false, "Phan Đức")], 0, 1));
    render(<AppointmentAssistant />);
    tick(4); // vượt +3s → nudge lần 1
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    // Cùng lead 7 nhưng scheduled_at MỚI (dời sang +9s) → khóa mới
    mockUse.mockReturnValue(resp("own", [appt(7, 9000, false, "Phan Đức")], 0, 1));
    tick(1); // re-render nhận data mới → toast cũ auto-đóng (khóa cũ biến mất), arm khóa mới
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    tick(5); // tới +10s > +9s → nudge LẠI (khóa cũ chỉ theo lead_id sẽ bị chặn)
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("Phan Đức")).toBeInTheDocument();
  });

  it("hẹn quá-giờ XUẤT HIỆN muộn (refetch) KHÔNG bung — chỉ crossing thật mới nudge", () => {
    mockUse.mockReturnValue(resp("own", [appt(8, 30_000, false)], 0, 1)); // hẹn tương lai xa
    render(<AppointmentAssistant />);
    tick(2); // A armed, chưa tới giờ
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    // Refetch thêm hẹn ĐÃ quá giờ (lần đầu thấy đã trễ) → phải im
    mockUse.mockReturnValue(resp("own", [appt(8, 30_000, false), appt(9, -1000, true)], 1, 1));
    tick(1);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
});

// Bấm gọi trên thẻ nhắc = hoãn 5 phút; chép số trên máy chuột thì thẻ đứng yên. jsdom mặc định trả máy chạm.
describe("AppointmentAssistant — bấm gọi trên thẻ nhắc", () => {
  const originalMatchMedia = window.matchMedia;
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    cong.mo = true;
  });
  afterEach(() => {
    vi.useRealTimers();
    window.matchMedia = originalMatchMedia;
  });

  const two = () =>
    resp("own", [appt(4, 3000, false, "Trần Một"), appt(5, 60_000, false, "Lê Hai")], 0, 2);
  const toast = () => screen.queryByRole("alertdialog", { name: "Nhắc gọi lại" });

  it("thẻ đóng, hẹn kế vẫn bật lên, chưa ghi kết quả thì 5 phút sau nhắc lại", () => {
    mockUse.mockReturnValue(two());
    render(<AppointmentAssistant />);
    tick(4);
    fireEvent.click(screen.getByRole("link", { name: "Gọi Trần Một, 0900 000 004" }));
    expect(toast()).not.toBeInTheDocument();

    tick(60); // hẹn kế chạm giờ trong lúc hẹn đầu đang ẩn
    expect(toast()).toHaveTextContent("Lê Hai");
    fireEvent.click(screen.getByRole("button", { name: "Đóng nhắc" }));

    tick(230); // chưa đủ 5 phút kể từ lúc bấm gọi
    expect(toast()).not.toBeInTheDocument();
    tick(20);
    expect(toast()).toHaveTextContent("Trần Một");
  });

  it("hẹn đã rời danh sách (đã ghi kết quả, đã dời) thì thôi nhắc", () => {
    mockUse.mockReturnValue(resp("own", [appt(4, 3000, false, "Trần Một")], 0, 1));
    render(<AppointmentAssistant />);
    tick(4);
    fireEvent.click(screen.getByRole("link", { name: /^Gọi Trần Một/ }));
    mockUse.mockReturnValue(resp("own", [], 0, 0));
    tick(320);
    expect(toast()).not.toBeInTheDocument();
  });

  it("máy chuột: bấm số chỉ chép, thẻ không bị đóng", () => {
    window.matchMedia = ((query: string) => ({
      matches: query === "(hover: hover) and (pointer: fine)",
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as Window["matchMedia"];
    mockUse.mockReturnValue(resp("own", [appt(4, 3000, false, "Trần Một")], 0, 1));
    render(<AppointmentAssistant />);
    tick(4);
    fireEvent.click(screen.getByRole("link", { name: "Chép số của Trần Một, 0900 000 004" }));
    expect(toast()).toBeInTheDocument();
  });
});
