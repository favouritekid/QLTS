import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render as renderTrong, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";

const mockMutateAsync = vi.fn();
const mockUseLead = vi.fn();
const mockUseAddConsultation = vi.fn();
const mockUseAllowedNextStatuses = vi.fn();

vi.mock("sonner", () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    dismiss: vi.fn(),
  },
}));

vi.mock("@/hooks/useLeads", () => ({
  useLead: (...args: unknown[]) => mockUseLead(...args),
  useAddConsultation: () => mockUseAddConsultation(),
}));

vi.mock("@/hooks/usePipeline", () => ({
  useAllowedNextStatuses: (...args: unknown[]) => mockUseAllowedNextStatuses(...args),
}));

vi.mock("@/components/common/form", () => ({
  DateTimePicker: () => <div data-testid="date-time-picker" />,
}));

vi.mock("@/components/leads/LossReasonQuickSelect", () => ({
  LossReasonQuickSelect: () => null,
  showsLossReason: () => false,
  requiresLossReason: () => false,
}));

vi.mock("@/components/ui/dynamic-color-badge", () => ({
  ColorDot: () => <span data-testid="color-dot" />,
}));

import { useAuthStore } from "@/lib/stores/auth.store";
import { useConsultationDraftStore } from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

import { ConsultationSaveRunner } from "./ConsultationSaveRunner";
import { QuickConsultationSectionV2 } from "./QuickConsultationSectionV2";

/** Form không tự gửi: dựng kèm bộ lưu như khung thật. */
const render = (form: ReactElement) =>
  renderTrong(
    <QueryClientProvider client={new QueryClient()}>
      <ConsultationSaveRunner />
      {form}
    </QueryClientProvider>
  );

const CURRENT_STATUS = {
  id: "sts03",
  name: "Có nhu cầu tìm hiểu",
  color_code: "#FACC15",
  stage_id: "stg02",
  outcome_type: "neutral" as const,
  is_universal: false,
  is_final: false,
  status_type: "transition" as const,
  selectable_mode: "user" as const,
  updates_pipeline: true,
  counts_for_funnel: true,
  phase: "consultation",
  display_order: 20,
  stage: { id: "stg02", name: "Đang tư vấn", order: 2 },
};

describe("QuickConsultationSectionV2", () => {
  afterEach(() => {
    cleanup();
    useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
    useAuthStore.setState({ user: null, isAuthenticated: false });
  });

  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
    mockMutateAsync.mockResolvedValue({});
    mockUseAddConsultation.mockReturnValue({
      mutateAsync: mockMutateAsync,
      isPending: false,
    });
    mockUseLead.mockReturnValue({
      data: {
        id: 1,
        consultation_status_id: "sts03",
        pipeline_stage_id: "stg02",
        pipeline_stage: { id: "stg02", name: "Đang tư vấn", order: 2 },
        consultation_status: CURRENT_STATUS,
      },
    });
    mockUseAllowedNextStatuses.mockReturnValue({
      data: [
        {
          id: "sts06",
          name: "Đồng ý tư vấn",
          color_code: "#22C55E",
          stage_id: "stg02",
          display_order: 50,
          is_universal: false,
          outcome_type: "positive",
          is_final: false,
          status_type: "transition",
          selectable_mode: "user",
          updates_pipeline: true,
          counts_for_funnel: true,
          phase: "consultation",
          stage: { id: "stg02", name: "Đang tư vấn", order: 2 },
        },
      ],
      isLoading: false,
      isError: false,
      error: null,
    });
  });

  it("renders step 1 (content) before step 2 (results)", () => {
    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.getByText(/Bước 1: Nội dung tư vấn/i)).toBeDefined();
    expect(screen.getByText(/Bước 2: Kết quả tư vấn/i)).toBeDefined();
    // Notes textarea always visible
    expect(screen.getByPlaceholderText(/Nội dung tư vấn/i)).toBeDefined();
  });

  it("injects current status into grid when FSM omits it", () => {
    render(<QuickConsultationSectionV2 leadId={1} />);

    // Current status visible as highlighted button in grid
    const buttons = screen.getAllByText("Có nhu cầu tìm hiểu");
    expect(buttons.length).toBeGreaterThanOrEqual(1);
  });

  it("saves with current status via delayed commit", async () => {
    render(<QuickConsultationSectionV2 leadId={1} />);

    // Click current status in grid
    const statusButton = screen.getByRole("button", {
      name: /Chuyển sang trạng thái: Có nhu cầu tìm hiểu/i,
    });
    fireEvent.click(statusButton);

    const saveButton = await screen.findByRole("button", { name: /Lưu ngay/i });
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(mockMutateAsync).toHaveBeenCalledWith({
        leadId: 1,
        senderId: 7,
        data: expect.objectContaining({
          status_id: "sts03",
          method: "phone",
        }),
      });
    });
  });

  it("shows universal statuses as contact status", () => {
    mockUseAllowedNextStatuses.mockReturnValue({
      data: [
        {
          id: "sts01",
          name: "Không nghe máy",
          color_code: "#94A3B8",
          stage_id: null,
          display_order: 900,
          is_universal: true,
          outcome_type: "neutral",
          is_final: false,
          status_type: "activity",
          selectable_mode: "user",
          updates_pipeline: false,
          counts_for_funnel: false,
          phase: "universal",
          stage: null,
        },
      ],
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.getByText("Không liên hệ được")).toBeDefined();
  });

  it("schedule is collapsed by default", () => {
    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.getByText("Đặt lịch hẹn")).toBeDefined();
    // Schedule options not visible until clicked
    expect(screen.queryByText("Ngày mai")).toBeNull();

    // Click to expand
    fireEvent.click(screen.getByText("Đặt lịch hẹn"));
    expect(screen.getByText("Ngày mai")).toBeDefined();
  });

  it.each([
    ["không tải được trạng thái", { data: undefined, isError: true, error: new Error("hỏng") }, "Không thể tải trạng thái"],
    ["không có trạng thái nào", { data: [], isError: false, error: null }, "Không có trạng thái nào được cấu hình."],
  ])("%s mà còn ghi dở: hiện khối ghi chú để lấy lại chữ", (_ten, ketQua, cau) => {
    mockUseLead.mockReturnValue({ data: undefined });
    mockUseAllowedNextStatuses.mockReturnValue({ isLoading: false, ...ketQua });
    useConsultationDraftStore
      .getState()
      .editFields({ userId: 7, leadId: 1, leadName: "Học viên A" }, { notes: "dặn gọi lại" });
    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.getByText(cau)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Ghi chú chưa lưu" })).toHaveTextContent("dặn gọi lại");
  });

  describe("lead đang có hẹn", () => {
    const NOTICE = /Đang có hẹn .*Nói chuyện được rồi thì hẹn này hết/;
    const KEEP = { name: "Giữ giờ hẹn này" };
    const bookedAt = (next_activity_at: string | null) =>
      mockUseLead.mockReturnValue({
        data: { id: 1, consultation_status_id: "sts03", consultation_status: CURRENT_STATUS, next_activity_at },
      });
    const inFuture = (ms: number) => new Date(Date.now() + ms).toISOString();
    const DAY = 86_400_000;
    const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
    /** Chọn kết quả, lưu, trả phần giờ hẹn của lệnh gửi đi. */
    const saveAndReadSchedule = async () => {
      press("Chuyển sang trạng thái: Có nhu cầu tìm hiểu");
      fireEvent.click(await screen.findByRole("button", { name: /Lưu ngay/i }));
      await waitFor(() => expect(mockMutateAsync).toHaveBeenCalledTimes(1));
      const { scheduled_at, keep_appointment } = mockMutateAsync.mock.calls[0][0].data;
      return { scheduled_at, keep_appointment };
    };
    /** Mở form, bấm giữ hẹn `at`, rồi dữ liệu mới về báo giờ hẹn hiện tại là `now`. */
    const keepThenReload = (at: string, now: string | null | undefined) => {
      bookedAt(at);
      const client = new QueryClient();
      const view = () => (
        <QueryClientProvider client={client}>
          <ConsultationSaveRunner />
          <QuickConsultationSectionV2 leadId={1} />
        </QueryClientProvider>
      );
      const { rerender } = renderTrong(view());
      press("Giữ giờ hẹn này");
      if (now === undefined) mockUseLead.mockReturnValue({ data: undefined });
      else bookedAt(now);
      rerender(view());
    };

    it("bấm giữ giờ thì gửi nguyên văn giờ đang thấy và nói rõ là GIỮ, để máy chủ so được", async () => {
      // Máy chủ gửi cả micro giây: đi qua `Date` là mất.
      const at = inFuture(3 * DAY).replace("Z", "456Z");
      bookedAt(at);
      render(<QuickConsultationSectionV2 leadId={1} />);
      expect(screen.getByText(NOTICE)).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", KEEP));
      expect(screen.queryByText(NOTICE)).toBeNull();
      expect(screen.getByText(/^Giữ hẹn \d\d:\d\d, (thứ|chủ) .+ \d\d\/\d\d$/i)).toBeInTheDocument();
      expect(screen.queryByRole("status")).toBeNull();

      expect(await saveAndReadSchedule()).toEqual({ scheduled_at: at, keep_appointment: true });
    });

    it("mở phần đặt lịch rồi mới bấm giữ: khung bên dưới nói giờ được giữ; chỉ giờ tự chọn mới có nút chỉnh lại", () => {
      bookedAt(inFuture(3 * DAY));
      render(<QuickConsultationSectionV2 leadId={1} />);
      press("Đặt lịch hẹn");
      expect(screen.queryByText(/^Giữ hẹn/)).toBeNull();

      press("Giữ giờ hẹn này");
      expect(screen.getByText(/^Giữ hẹn \d\d:\d\d, /)).toBeInTheDocument();
      expect(screen.queryByLabelText("Chỉnh sửa ngày giờ hẹn")).toBeNull();

      fireEvent.click(screen.getByRole("radio", { name: "Tùy chọn" }));
      expect(screen.getByLabelText("Chỉnh sửa ngày giờ hẹn")).toBeInTheDocument();
    });

    it("đang lưu thì không bấm giữ hẹn được nữa", async () => {
      mockMutateAsync.mockReturnValue(new Promise(() => undefined));
      bookedAt(inFuture(DAY));
      render(<QuickConsultationSectionV2 leadId={1} />);
      expect(screen.getByRole("button", KEEP)).toBeEnabled();

      await saveAndReadSchedule();

      expect(screen.getByRole("button", KEEP)).toBeDisabled();
    });

    it("đặt giờ mới thì không mang dấu giữ hẹn", async () => {
      bookedAt(inFuture(DAY));
      render(<QuickConsultationSectionV2 leadId={1} />);
      press("Giữ giờ hẹn này");
      fireEvent.click(screen.getByRole("button", { name: /Đặt lịch hẹn/ }));
      fireEvent.click(screen.getByRole("radio", { name: "Ngày mai" }));
      expect(screen.queryByText(NOTICE)).toBeNull();

      const sent = await saveAndReadSchedule();

      expect(sent.scheduled_at).toEqual(expect.any(String));
      expect(sent.keep_appointment).toBeUndefined();
    });

    it("đang giữ mà hẹn không còn: nói rõ, không tự bỏ; bấm không giữ thì lượt không kèm hẹn", async () => {
      keepThenReload(inFuture(DAY), null);
      expect(screen.getByRole("status")).toHaveTextContent(
        "Hẹn bạn chọn giữ không còn nữa. Chọn lại trước khi lưu: Không giữ hẹn."
      );
      expect(screen.queryByRole("button", { name: "Giữ giờ mới" })).toBeNull();

      press("Không giữ hẹn");
      expect(screen.queryByRole("status")).toBeNull();

      expect(await saveAndReadSchedule()).toEqual({ scheduled_at: null });
    });

    it("thôi không giữ thì lại được mời giữ hẹn đang có", () => {
      keepThenReload(inFuture(DAY), inFuture(2 * DAY));
      // Còn chữ thì nháp không bị dọn, giờ đã chọn giữ vẫn nằm trong nháp.
      fireEvent.change(screen.getByPlaceholderText(/Nội dung tư vấn/i), { target: { value: "đã gọi" } });

      press("Không giữ hẹn");

      expect(screen.queryByRole("status")).toBeNull();
      expect(screen.getByText(NOTICE)).toBeInTheDocument();
    });

    it("đang giữ mà hẹn vừa được dời: nói giờ mới, bấm thì giữ đúng giờ mới", async () => {
      const moved = inFuture(2 * DAY);
      keepThenReload(inFuture(DAY), moved);
      expect(screen.getByRole("status")).toHaveTextContent(
        /không còn nữa, lead đang có hẹn \d\d:\d\d \d\d\/\d\d\. .*: Giữ giờ mới hoặc Không giữ hẹn\./
      );

      press("Giữ giờ mới");
      expect(screen.queryByRole("status")).toBeNull();

      expect(await saveAndReadSchedule()).toEqual({ scheduled_at: moved, keep_appointment: true });
    });

    it.each([
      ["hiện ra y hệt giờ đang giữ thì không báo", 0, false],
      ["sang phút kế tiếp thì báo, dù cách nhau chưa tới một giây", 60_000, true],
    ])("đang giữ mà hẹn được đặt lại %s", (_case, offset, isReported) => {
      const minute = Math.ceil((Date.now() + DAY) / 60_000) * 60_000;
      keepThenReload(new Date(minute + 59_750).toISOString(), new Date(minute + offset).toISOString());

      expect(screen.queryByText(/không còn nữa/) !== null).toBe(isReported);
    });

    it("giờ đang giữ đã qua mà chưa ai đổi: nói lưu thì hẹn tính là trễ, không bắt chọn lại", () => {
      vi.useFakeTimers();
      try {
        const at = inFuture(60_000);
        keepThenReload(at, at);
        expect(screen.queryByRole("status")).toBeNull();

        act(() => void vi.advanceTimersByTime(90_000));

        expect(screen.getByRole("status")).toHaveTextContent(
          "Giờ hẹn bạn chọn giữ đã qua. Lưu thì hẹn vẫn còn và tính là trễ; muốn bỏ, bấm Không giữ hẹn."
        );
      } finally {
        vi.useRealTimers();
      }
    });

    it("đang giữ mà hẹn bị dời về giờ đã qua: không mời giữ giờ ấy", () => {
      keepThenReload(inFuture(DAY), inFuture(-60_000));
      expect(screen.getByRole("status")).toHaveTextContent("lead đang có hẹn");
      expect(screen.queryByRole("button", { name: "Giữ giờ mới" })).toBeNull();
    });

    it("lead chưa tải lại xong thì không báo nhầm là hẹn không còn", () => {
      keepThenReload(inFuture(DAY), undefined);
      expect(screen.queryByRole("status")).toBeNull();
    });

    it("không có hẹn, hoặc hẹn đã qua, thì không nhắc", () => {
      for (const at of [null, inFuture(-60_000)]) {
        bookedAt(at);
        render(<QuickConsultationSectionV2 leadId={1} />);
        expect(screen.queryByText(NOTICE)).toBeNull();
        cleanup();
      }
    });

    it("trang mở lâu: tới giờ hẹn thì dòng nhắc tự mất", () => {
      vi.useFakeTimers();
      try {
        bookedAt(inFuture(60_000));
        render(<QuickConsultationSectionV2 leadId={1} />);
        expect(screen.getByText(NOTICE)).toBeInTheDocument();

        act(() => void vi.advanceTimersByTime(90_000));

        expect(screen.queryByText(NOTICE)).toBeNull();
      } finally {
        vi.useRealTimers();
      }
    });
  });

  it("lượt tải lại danh sách hỏng mà đã có danh sách: giữ form đang ghi", () => {
    mockUseAllowedNextStatuses.mockReturnValue({
      ...mockUseAllowedNextStatuses(),
      isError: true,
      error: new Error("hỏng"),
    });
    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.queryByText("Không thể tải trạng thái")).toBeNull();
    expect(screen.getByLabelText("Nội dung tư vấn")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Chuyển sang trạng thái: Đồng ý tư vấn" })
    ).toBeEnabled();
  });

  it("chưa từng tải được danh sách: màn lỗi có nút thử lại và nút ấy tải lại thật", () => {
    const refetch = vi.fn();
    mockUseAllowedNextStatuses.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("hỏng"),
      refetch,
    });
    render(<QuickConsultationSectionV2 leadId={1} />);
    expect(screen.getByText("Không thể tải trạng thái")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("shows method labels on all screen sizes", () => {
    render(<QuickConsultationSectionV2 leadId={1} />);

    expect(screen.getByText("Gọi điện")).toBeDefined();
    expect(screen.getByText("SMS")).toBeDefined();
    expect(screen.getByText("Video")).toBeDefined();
    expect(screen.getByText("Email")).toBeDefined();
    expect(screen.getByText("Gặp mặt")).toBeDefined();
  });
});
