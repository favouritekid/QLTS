// @vitest-environment jsdom
/** Hộp lập và sửa kế hoạch đơn vị: gửi đúng gì lên máy chủ, chặn số sai trước khi gửi. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LOCAL_FALLBACK } from "@/lib/hooks/use-kpi-catalog";
import {
  callsTo,
  giveReason,
  PREVIEW,
  previewOf,
  REASON,
  refuse,
  retype,
  serve,
  unitPlan,
  YEAR,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache } from "@/test/utils/test-utils";
import type { KpiPlan, KpiPlanPreviewRequest } from "@/types/kpi-planning.types";
import { EditUnitPlanDialog, UnitPlanDialog } from "./UnitPlanDialog";
import { balancePercents, toPercents } from "./useUnitPlanDraft";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const TARGET = "Chỉ tiêu nhập học cả năm (em)";
const SLA = "Liên hệ đúng hạn, SLA (%)";
const HOURS = "Thời gian phản hồi (giờ)";
const CREATE = "POST /api/admin/kpi-planning/plans";
const UPDATE = "PUT /api/admin/kpi-planning/plans/100";

/** Số mặc định khác hẳn bản dự phòng trong giao diện, để thấy số nào thật sự được dùng. */
const CATALOG = LOCAL_FALLBACK.map((metric) =>
  metric.code === "sla_compliance_rate" ? { ...metric, default_value: 77 } : metric,
);

const onClose = vi.fn();

function open(plan?: KpiPlan) {
  return renderWithAppCache(
    <UnitPlanDialog
      unitId={1}
      unitName="Đơn vị Một"
      fiscalYear={YEAR}
      plan={plan}
      onClose={onClose}
    />,
  );
}

/** Đóng rồi mở lại hộp trong cùng một lần dùng: số đã tải còn trong bộ nhớ đệm. */
function openTwice(dialog: ReactElement) {
  const { rerender } = renderWithAppCache(dialog);
  return { close: () => rerender(<></>), reopen: () => rerender(dialog) };
}

const defaults = {
  "GET /api/meta/kpi-catalog": CATALOG,
  [PREVIEW]: ({ body }: { body: unknown }) =>
    previewOf((body as KpiPlanPreviewRequest).annual_enrollment_target),
};

describe("tỷ trọng từng tháng", () => {
  it("cân về đúng 100%, giữ tỷ lệ giữa các tháng", () => {
    const balanced = balancePercents(["20", "10", ...Array<string>(10).fill("1")]).map(Number);
    const total = balanced.reduce((sum, n) => sum + n * 100, 0);
    expect(Math.round(total)).toBe(10_000);
    expect(balanced[1]).toBe(25);
    expect(balanced[0]).toBeCloseTo(50, 1);
  });

  it("mọi ô trống thì trở về tỷ trọng mặc định, không chia cho 0", () => {
    const balanced = balancePercents(Array<string>(12).fill(""));
    expect(balanced).toHaveLength(12);
    expect(balanced.every((text) => Number(text) > 0)).toBe(true);
  });

  it("số lưu bốn số lẻ đọc ra rồi ghi lại không lệch", () => {
    expect(toPercents([0.0833, 0.127, 0.1]).map((text) => Number(text) / 100)).toEqual([
      0.0833, 0.127, 0.1,
    ]);
  });
});

describe("UnitPlanDialog: lập mới", () => {
  beforeEach(() => vi.clearAllMocks());

  it("điền sẵn mục tiêu liên hệ đúng hạn theo danh mục máy chủ và lưu đúng số ấy", async () => {
    const user = userEvent.setup();
    const calls = serve({ ...defaults, [CREATE]: unitPlan() });
    open();
    await waitFor(() => expect(screen.getByLabelText(SLA)).toHaveValue(77));
    expect(screen.getByLabelText(HOURS)).toHaveValue(2);

    await user.type(screen.getByLabelText(TARGET), "1200");
    const save = screen.getByRole("button", { name: "Lập kế hoạch" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    // Không chạm vào tỷ trọng thì không gửi, để máy chủ dùng mặc định của nó.
    expect(callsTo(calls, CREATE).map((call) => call.body)).toEqual([
      {
        unit_id: 1,
        fiscal_year: YEAR,
        annual_enrollment_target: 1200,
        sla_target: 77,
        response_time_target: 2,
      },
    ]);
  });

  it("xem trước hỏi máy chủ đúng một lần sau khi ngừng gõ, vẽ lại không hỏi thêm", async () => {
    const user = userEvent.setup();
    const calls = serve(defaults);
    const { rerender } = open();
    await user.type(screen.getByLabelText(TARGET), "1200");
    const table = await screen.findByRole("region", { name: "Xem trước" });
    expect(within(table).getAllByText("100")).toHaveLength(12);

    rerender(
      <UnitPlanDialog
        unitId={1}
        unitName="Đơn vị Một"
        fiscalYear={YEAR}
        onClose={() => undefined}
      />,
    );
    await user.clear(screen.getByLabelText(HOURS));
    await user.type(screen.getByLabelText(HOURS), "3");
    await new Promise((resolve) => setTimeout(resolve, 900));

    expect(callsTo(calls, PREVIEW).map((call) => call.body)).toEqual([
      { unit_id: 1, fiscal_year: YEAR, annual_enrollment_target: 1200 },
    ]);
  });

  it.each(["0", "10001", "12.5", "-5"])(
    "chỉ tiêu %s: báo sai ngay, không hỏi xem trước, không lưu được",
    async (text) => {
      const user = userEvent.setup();
      const calls = serve(defaults);
      open();
      await user.type(screen.getByLabelText(TARGET), text);
      expect(screen.getByText("Nhập số nguyên từ 1 tới 10.000.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Lập kế hoạch" })).toBeDisabled();
      // Các số dọc đường gõ (1, 10, 100…) hợp lệ nhưng chưa kịp ngừng tay.
      await new Promise((resolve) => setTimeout(resolve, 600));
      expect(callsTo(calls, PREVIEW)).toHaveLength(0);
    },
  );

  it("đơn vị đã có kế hoạch thì nói rõ và không cho lập thêm", async () => {
    const user = userEvent.setup();
    serve({ ...defaults, [PREVIEW]: previewOf(300, { current_annual_target: 500 }) });
    open();
    await user.type(screen.getByLabelText(TARGET), "300");
    expect(await screen.findByText(/đã có kế hoạch năm/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lập kế hoạch" })).toBeDisabled();
  });

  it.each([
    ["đơn vị đã có kế hoạch", { current_annual_target: 500 }, /đã có kế hoạch năm/],
    ["thiếu lịch nghỉ", { holiday_warning: "Thiếu ngày lễ" }, /Thiếu ngày lễ/],
  ])("%s: người khác gỡ xong, bấm Kiểm tra lại là lập được, không phải gõ lại", async (_, blocked, text) => {
    const user = userEvent.setup();
    let blocking = true;
    serve({ ...defaults, [PREVIEW]: () => previewOf(300, blocking ? blocked : {}) });
    open();
    await user.type(screen.getByLabelText(TARGET), "300");
    expect(await screen.findByText(text)).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Lập kế hoạch" });
    expect(save).toBeDisabled();

    blocking = false;
    await user.click(screen.getByRole("button", { name: "Kiểm tra lại" }));
    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.queryByText(text)).not.toBeInTheDocument();
    expect(screen.getByLabelText(TARGET)).toHaveValue(300);
  });

  it("bị từ chối: hiện lý do của máy chủ, hộp vẫn mở và giữ số vừa nhập", async () => {
    const user = userEvent.setup();
    const reason = "Chưa cấu hình đầy đủ ngày lễ. Bổ sung lịch nghỉ rồi làm lại.";
    serve({ ...defaults, [CREATE]: () => refuse(400, "KPI_HOLIDAYS_INCOMPLETE", reason) });
    open();
    await user.type(screen.getByLabelText(TARGET), "300");
    const save = screen.getByRole("button", { name: "Lập kế hoạch" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText(TARGET)).toHaveValue(300);
  });

  it("thiếu lịch nghỉ thì báo ngay ở phần xem trước, kèm lối sang lịch nghỉ, và khoá nút", async () => {
    const user = userEvent.setup();
    serve({
      ...defaults,
      [PREVIEW]: previewOf(300, { holiday_warning: "Chưa cấu hình đầy đủ ngày lễ cho năm sau" }),
    });
    open();
    await user.type(screen.getByLabelText(TARGET), "300");
    expect(
      await screen.findByText(
        /ngày lễ cho năm sau\. Bổ sung lịch nghỉ rồi mới lập được kế hoạch/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lập kế hoạch" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Mở lịch nghỉ" })).toHaveAttribute(
      "href",
      "/admin/kpi-planning/holidays",
    );
  });
});

describe("UnitPlanDialog: mở lại hộp", () => {
  beforeEach(() => vi.clearAllMocks());

  it("người khác vừa bổ sung ngày lễ: mở lại, gõ đúng số cũ thì hết khoá", async () => {
    const user = userEvent.setup();
    let missing = true;
    serve({
      ...defaults,
      [PREVIEW]: () => previewOf(300, { holiday_warning: missing ? "Thiếu ngày lễ" : null }),
    });
    const { close, reopen } = openTwice(
      <UnitPlanDialog unitId={1} unitName="Đơn vị Một" fiscalYear={YEAR} onClose={onClose} />,
    );
    await user.type(screen.getByLabelText(TARGET), "300");
    await screen.findByText(/Thiếu ngày lễ/);
    expect(screen.getByRole("button", { name: "Lập kế hoạch" })).toBeDisabled();

    close();
    missing = false;
    reopen();
    await user.type(screen.getByLabelText(TARGET), "300");
    await screen.findByRole("region", { name: "Xem trước" });
    await waitFor(() => expect(screen.queryByText(/Thiếu ngày lễ/)).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Lập kế hoạch" })).toBeEnabled();
  });

  it("người khác vừa sửa kế hoạch: mở lại hộp thì các ô theo số mới", async () => {
    let target = 120;
    serve({
      ...defaults,
      "GET /api/admin/kpi-planning/plans/100": () =>
        unitPlan({ annual_enrollment_target: target }),
    });
    const { close, reopen } = openTwice(
      <EditUnitPlanDialog
        planId={100}
        unitId={1}
        unitName="Đơn vị Một"
        fiscalYear={YEAR}
        onClose={onClose}
      />,
    );
    expect(await screen.findByLabelText(TARGET)).toHaveValue(120);

    close();
    target = 300;
    reopen();
    await waitFor(() => expect(screen.getByLabelText(TARGET)).toHaveValue(300));
  });
});

describe("UnitPlanDialog: sửa", () => {
  beforeEach(() => vi.clearAllMocks());

  it("thiếu lịch nghỉ: sửa riêng mức liên hệ vẫn lưu được, chia lại các tháng thì không", async () => {
    const user = userEvent.setup();
    serve({
      ...defaults,
      [PREVIEW]: previewOf(120, {
        current_annual_target: 120,
        holiday_warning: "Thiếu ngày lễ",
      }),
    });
    open(unitPlan());
    await screen.findByText(
      /Thiếu ngày lễ\. Bổ sung lịch nghỉ rồi mới đổi được chỉ tiêu và tỷ trọng/,
    );
    const save = screen.getByRole("button", { name: "Lưu" });
    await giveReason(user);
    await retype(user, SLA, "75");
    expect(save).toBeEnabled();

    await retype(user, TARGET, "150");
    expect(save).toBeDisabled();
    await retype(user, TARGET, "120");
    expect(save).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Đều 12 tháng" }));
    expect(save).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Mặc định" }));
    expect(save).toBeEnabled();
  });

  it("xem trước bị từ chối thì khoá nút; sửa lại số, hay chỉ sửa mức liên hệ, thì lưu được", async () => {
    const user = userEvent.setup();
    const reason = "Chỉ tiêu đơn vị 90 em thấp hơn 100 em đã giao cho cán bộ.";
    let answered = Promise.resolve();
    const calls = serve({
      ...defaults,
      [PREVIEW]: async ({ body }: { body: unknown }) => {
        await answered;
        const target = (body as KpiPlanPreviewRequest).annual_enrollment_target;
        return target < 100
          ? refuse(400, "KPI_TARGET_BELOW_ALLOCATED", reason)
          : previewOf(target, { current_annual_target: 120 });
      },
    });
    open(unitPlan());
    await giveReason(user);
    await retype(user, TARGET, "90");
    expect(await screen.findByText(reason)).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Lưu" });
    expect(save).toBeDisabled();

    // Số khác thì không mang theo lý do của số cũ, kể cả khi máy chủ chưa trả lời.
    let answer = () => {};
    answered = new Promise((resolve) => (answer = resolve));
    await retype(user, TARGET, "110");
    await waitFor(() =>
      expect(callsTo(calls, PREVIEW).at(-1)!.body).toMatchObject({
        annual_enrollment_target: 110,
      }),
    );
    expect(screen.queryByText(reason)).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    answer();
    await waitFor(() =>
      expect(screen.getByRole("region", { name: "Xem trước" })).toHaveAttribute(
        "aria-busy",
        "false",
      ),
    );
    expect(save).toBeEnabled();
  });

  it("bị từ chối rồi người khác vừa trả bớt chỉ tiêu: bấm Kiểm tra lại là lưu được, không phải gõ lại", async () => {
    const user = userEvent.setup();
    const reason = "Chỉ tiêu đơn vị 90 em thấp hơn 100 em đã giao cho cán bộ.";
    let allocated = 100;
    let answered = Promise.resolve();
    serve({
      ...defaults,
      [PREVIEW]: async ({ body }: { body: unknown }) => {
        await answered;
        const target = (body as KpiPlanPreviewRequest).annual_enrollment_target;
        return target < allocated
          ? refuse(400, "KPI_TARGET_BELOW_ALLOCATED", reason)
          : previewOf(target, { current_annual_target: 120 });
      },
    });
    open(unitPlan());
    await giveReason(user);
    await retype(user, TARGET, "90");
    expect(await screen.findByText(reason)).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Lưu" });

    // Chưa có trả lời thì chưa có gì được gỡ: lý do còn đó, nút vẫn khoá.
    let answer = () => {};
    answered = new Promise((resolve) => (answer = resolve));
    await user.click(screen.getByRole("button", { name: "Kiểm tra lại" }));
    expect(await screen.findByRole("button", { name: "Đang kiểm tra…" })).toBeDisabled();
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Xem trước" })).not.toBeInTheDocument();
    expect(save).toBeDisabled();

    // Trả lời là vẫn chưa ai trả bớt.
    answer();
    const recheck = await screen.findByRole("button", { name: "Kiểm tra lại" });
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(save).toBeDisabled();

    allocated = 80;
    await user.click(recheck);
    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.queryByText(reason)).not.toBeInTheDocument();
    expect(screen.getByLabelText(TARGET)).toHaveValue(90);
  });

  it("đơn vị đã giao vượt từ trước: vẫn sửa riêng được mức liên hệ", async () => {
    const user = userEvent.setup();
    const reason = "Chỉ tiêu đơn vị 120 em thấp hơn 150 em đã giao cho cán bộ.";
    serve({
      ...defaults,
      [PREVIEW]: () => refuse(400, "KPI_TARGET_BELOW_ALLOCATED", reason),
    });
    open(unitPlan());
    expect(await screen.findByText(reason)).toBeInTheDocument();
    await giveReason(user);
    await retype(user, SLA, "75");
    expect(screen.getByRole("button", { name: "Lưu" })).toBeEnabled();
  });

  it("chỉ gửi ô đã sửa, kèm lý do", async () => {
    const user = userEvent.setup();
    const calls = serve({ ...defaults, [UPDATE]: unitPlan() });
    // Kế hoạch đang lưu 85: không tự đổi về 80, và không gửi lại số người dùng không chạm.
    open(unitPlan({ sla_target: 85 }));
    expect(screen.getByLabelText(SLA)).toHaveValue(85);

    const save = screen.getByRole("button", { name: "Lưu" });
    await giveReason(user);
    expect(save).toBeDisabled();

    await retype(user, HOURS, "4");
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(callsTo(calls, UPDATE).map((call) => call.body)).toEqual([
      { response_time_target: 4, reason: REASON },
    ]);
  });

  it("số đang lưu lẻ hơn bước của ô thì vẫn sửa ô khác và lưu được", async () => {
    const user = userEvent.setup();
    const calls = serve({ ...defaults, [UPDATE]: unitPlan() });
    open(unitPlan({ sla_target: 82.55, response_time_target: 2.25 }));
    await retype(user, TARGET, "130");
    await giveReason(user);
    const save = screen.getByRole("button", { name: "Lưu" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(callsTo(calls, UPDATE)[0].body).toEqual({
      annual_enrollment_target: 130,
      reason: REASON,
    });
  });

  it("đổi số mà chưa ghi lý do thì chưa lưu được", async () => {
    const user = userEvent.setup();
    serve(defaults);
    open(unitPlan());
    await retype(user, SLA, "90");
    const save = screen.getByRole("button", { name: "Lưu" });
    expect(save).toBeDisabled();
    await user.type(screen.getByLabelText("Lý do"), "   ab  ");
    expect(save).toBeDisabled();
    await user.type(screen.getByLabelText("Lý do"), "cde");
    expect(save).toBeEnabled();
  });

  it("nói rõ đổi số giờ thì tỷ lệ đúng hạn của tháng cũ cũng tính lại", () => {
    serve(defaults);
    open(unitPlan());
    expect(
      screen.getByText(/tỷ lệ đúng hạn của các tháng cũ cũng tính lại theo giờ mới/),
    ).toBeInTheDocument();
  });

  it("xem trước đặt số đang lưu cạnh số sau khi sửa", async () => {
    const months = previewOf(240).months.map((m) => ({
      ...m,
      current_target: m.month < 7 ? 20 : 10,
    }));
    serve({
      ...defaults,
      [PREVIEW]: previewOf(240, {
        current_annual_target: 120,
        from_month: 7,
        allocated: 40,
        months,
      }),
    });
    open(unitPlan());
    const table = await screen.findByRole("region", { name: "Xem trước" });
    expect(within(table).getByRole("columnheader", { name: "Đang lưu" })).toBeInTheDocument();
    const july = within(table).getAllByRole("row")[7];
    expect(within(july).getAllByRole("cell").slice(0, 3).map((cell) => cell.textContent)).toEqual(
      ["T7", "10", "20"],
    );
    expect(table).toHaveTextContent("Các tháng trước tháng 7 giữ nguyên.");
    expect(table).toHaveTextContent("Đã giao cho cán bộ 40 em.");
  });

  it("tỷ trọng lệch tổng thì chặn, cân về 100% rồi mới lưu được đủ 12 tháng", async () => {
    const user = userEvent.setup();
    const calls = serve({ ...defaults, [UPDATE]: unitPlan() });
    open(unitPlan());
    await giveReason(user);
    await retype(user, "Tỷ trọng tháng 1 (%)", "20");
    const save = screen.getByRole("button", { name: "Lưu" });
    expect(screen.getByText(/tổng trong khoảng 99% tới 101%/)).toBeInTheDocument();
    expect(save).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Cân về 100%" }));
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(callsTo(calls, UPDATE)).toHaveLength(1));

    const body = callsTo(calls, UPDATE)[0].body as { seasonal_weights: number[] };
    expect(Object.keys(body).sort()).toEqual(["reason", "seasonal_weights"]);
    expect(body.seasonal_weights).toHaveLength(12);
    expect(body.seasonal_weights.reduce((sum, n) => sum + n, 0)).toBeCloseTo(1, 6);
  });

  it("một tháng để trống tỷ trọng thì không lưu thiếu tháng", async () => {
    const user = userEvent.setup();
    serve(defaults);
    open(unitPlan());
    await giveReason(user);
    await user.clear(screen.getByLabelText("Tỷ trọng tháng 12 (%)"));
    expect(screen.getByText(/Tháng nào cũng phải lớn hơn 0/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
  });
});
