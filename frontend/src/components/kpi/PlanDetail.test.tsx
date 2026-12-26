// @vitest-environment jsdom
/** Chi tiết một kế hoạch: sửa được tháng nào, ai thấy nút nào, đặt tay gửi gì. */
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  callsTo,
  COVERAGE,
  coverage,
  giveReason,
  planMonth,
  REASON,
  serve,
  unitPlan,
  YEAR,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache as render } from "@/test/utils/test-utils";
import type { CoverageReport } from "@/types/kpi-setup.types";
import type { KpiPlan } from "@/types/kpi-planning.types";
import { PlanDetail, usePlanDetail } from "./PlanDetail";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const PLAN = "GET /api/admin/kpi-planning/plans/:id";
const OVERRIDE = "PUT /api/admin/kpi-planning/months/batch-override";
const RESET = "POST /api/admin/kpi-planning/months/:id/reset";
const WORKING_DAYS = "PUT /api/admin/kpi-planning/months/:id/working-days";
const HISTORY = "GET /api/admin/kpi-planning/plans/:id/history";

function Screen({ planId }: { planId: number }) {
  const { detail } = usePlanDetail(planId);
  return detail ? (
    <>
      <h1>{detail.title}</h1>
      <PlanDetail detail={detail} />
    </>
  ) : null;
}

async function open(
  plan: KpiPlan,
  report: Partial<CoverageReport> = {},
  extra: Parameters<typeof serve>[0] = {},
) {
  const calls = serve({ [COVERAGE]: coverage(report), ...extra, [PLAN]: plan });
  render(<Screen planId={plan.id} />);
  await screen.findByRole("heading", { level: 1 });
  return calls;
}

const officerPlan = (over: Partial<KpiPlan> = {}) =>
  unitPlan({ id: 101, officer_id: 11, annual_enrollment_target: 40, ...over });

const checkbox = (month: number) =>
  screen.getByRole("checkbox", { name: `Chọn tháng ${month}` });

describe("PlanDetail", () => {
  beforeEach(() => vi.clearAllMocks());

  it("tháng đã qua và tháng không giao thì không chọn được", async () => {
    await open(
      officerPlan({
        months: unitPlan().months.map((m) =>
          m.month === 9 ? { ...m, weight: 0, enrollment_target: 0 } : m,
        ),
      }),
    );
    expect(checkbox(6)).toBeDisabled();
    expect(checkbox(7)).toBeEnabled();
    expect(checkbox(9)).toBeDisabled();
    const september = screen.getAllByRole("row")[9];
    expect(within(september).getByText("Không giao")).toBeInTheDocument();
  });

  it("năm đã đóng thì không tháng nào sửa được", async () => {
    await open(unitPlan(), { open_month: null, can_allocate: false });
    expect(checkbox(12)).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Sửa ngày công/ })).not.toBeInTheDocument();
  });

  it("đặt mục tiêu cho hai tháng: gửi đúng hai tháng và chỉ ô đã nhập", async () => {
    const user = userEvent.setup();
    const calls = await open(officerPlan(), {}, { [OVERRIDE]: { updated: 2 } });
    await user.click(checkbox(7));
    await user.click(checkbox(8));
    await user.click(screen.getByRole("button", { name: "Đặt mục tiêu cho 2 tháng" }));

    expect(screen.getByRole("heading", { name: "Đặt mục tiêu tháng 7, 8" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Tư vấn mỗi ngày"), "15");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));

    await waitFor(() => expect(callsTo(calls, OVERRIDE)).toHaveLength(1));
    expect(callsTo(calls, OVERRIDE)[0].body).toEqual({
      month_ids: [1007, 1008],
      overrides: { consultations_daily: 15 },
      reason: REASON,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("đặt tay 0 là một mục tiêu, khác với để trống", async () => {
    const user = userEvent.setup();
    const calls = await open(officerPlan(), {}, { [OVERRIDE]: { updated: 1 } });
    await user.click(checkbox(12));
    await user.click(screen.getByRole("button", { name: "Đặt mục tiêu cho 1 tháng" }));
    await user.type(screen.getByLabelText("Tỷ lệ chốt (%)"), "0");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, OVERRIDE)).toHaveLength(1));
    expect(callsTo(calls, OVERRIDE)[0].body).toMatchObject({ overrides: { win_rate: 0 } });
  });

  it("số tư vấn lẻ hay tỷ lệ quá 100 thì chặn trước khi gửi", async () => {
    const user = userEvent.setup();
    await open(officerPlan());
    await user.click(checkbox(7));
    await user.click(screen.getByRole("button", { name: "Đặt mục tiêu cho 1 tháng" }));
    await giveReason(user);
    await user.type(screen.getByLabelText("Tư vấn mỗi ngày"), "7.5");
    expect(screen.getByText("Nhập số nguyên từ 0 tới 10.000.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    await user.clear(screen.getByLabelText("Tư vấn mỗi ngày"));
    await user.type(screen.getByLabelText("Tỷ lệ chuyển đổi (%)"), "101");
    expect(screen.getByText("Nhập từ 0 tới 100.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
  });

  it("kế hoạch đơn vị nói rõ số đặt tay là mức cho MỖI cán bộ, kế hoạch cán bộ thì không", async () => {
    const user = userEvent.setup();
    await open(unitPlan());
    expect(screen.getByText(/mức đặt tay cho MỖI cán bộ của đơn vị/)).toBeInTheDocument();
    await user.click(checkbox(7));
    await user.click(screen.getByRole("button", { name: "Đặt mục tiêu cho 1 tháng" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("mức cho MỖI cán bộ của đơn vị");
  });

  it("bỏ số đặt tay: chỉ ở tháng còn mở và có số đặt tay", async () => {
    const user = userEvent.setup();
    const overridden = { overridden_fields: { win_rate: true }, win_rate: 40 };
    const calls = await open(
      officerPlan({
        months: unitPlan().months.map((m) =>
          m.month === 3 || m.month === 10 ? { ...m, ...overridden } : m,
        ),
      }),
      {},
      { [RESET]: planMonth(10) },
    );
    const buttons = screen.getAllByRole("button", { name: "Bỏ số đặt tay" });
    expect(buttons).toHaveLength(1);
    await user.click(buttons[0]);
    await waitFor(() => expect(callsTo(calls, RESET)).toHaveLength(1));
    expect(callsTo(calls, RESET)[0].path).toBe("/api/admin/kpi-planning/months/1010/reset");
  });

  it("Quản lý không bỏ được ngày công quản trị đặt, nên tháng chỉ có ngày công thì không có nút", async () => {
    const plan = unitPlan({
      months: unitPlan().months.map((m) => {
        if (m.month === 9) return { ...m, overridden_fields: { working_days: true } };
        if (m.month === 10)
          return { ...m, overridden_fields: { working_days: true, win_rate: true } };
        return m;
      }),
    });
    const monthsWithButton = () =>
      screen
        .queryAllByRole("button", { name: "Bỏ số đặt tay" })
        .map((button) => within(button.closest("tr")!).getAllByRole("cell")[1].textContent);

    await open(plan, { can_allocate: false });
    expect(monthsWithButton()).toEqual(["T10"]);
    cleanup();
    await open(plan);
    expect(monthsWithButton()).toEqual(["T9", "T10"]);
  });

  it("quản trị sửa được ngày công của một tháng, kèm lý do", async () => {
    const user = userEvent.setup();
    const calls = await open(unitPlan(), {}, { [WORKING_DAYS]: planMonth(8) });
    await user.click(screen.getByRole("button", { name: "Sửa ngày công tháng 8" }));
    const field = screen.getByLabelText("Số ngày công");
    await user.clear(field);
    await user.type(field, "18");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, WORKING_DAYS)).toHaveLength(1));
    expect(callsTo(calls, WORKING_DAYS)[0]).toMatchObject({
      path: "/api/admin/kpi-planning/months/1008/working-days",
      body: { working_days: 18, reason: REASON },
    });
  });

  it("ngày công: chốt tay đúng số đang đếm theo lịch thì được, đã chốt rồi thì không có gì để lưu", async () => {
    const user = userEvent.setup();
    const months = unitPlan().months.map((m) =>
      m.month === 9 ? { ...m, overridden_fields: { working_days: true } } : m,
    );
    const calls = await open(unitPlan({ months }), {}, { [WORKING_DAYS]: planMonth(8) });

    await user.click(screen.getByRole("button", { name: "Sửa ngày công tháng 9" }));
    await giveReason(user);
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Huỷ" }));

    await user.click(screen.getByRole("button", { name: "Sửa ngày công tháng 8" }));
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, WORKING_DAYS)).toHaveLength(1));
    expect(callsTo(calls, WORKING_DAYS)[0].body).toMatchObject({ working_days: 22 });
  });

  it("Quản lý: đặt được mục tiêu tháng nhưng không có nút sửa kế hoạch, chép, ngày công", async () => {
    await open(unitPlan(), { can_allocate: false });
    expect(checkbox(7)).toBeEnabled();
    for (const name of [/Sửa kế hoạch/, /Chép sang năm khác/, /Đếm lại/, /Sửa ngày công/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("kế hoạch cán bộ: tiêu đề có tên, không có nút sửa kế hoạch", async () => {
    await open(officerPlan());
    expect(
      screen.getByRole("heading", { name: `Chỉ tiêu năm ${YEAR}: Cán bộ An` }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sửa kế hoạch/ })).not.toBeInTheDocument();
  });

  it("lịch sử chỉ tải khi mở ra, hiện ai làm, lý do và việc bằng lời", async () => {
    const user = userEvent.setup();
    const calls = await open(
      unitPlan(),
      {},
      {
        [HISTORY]: [
          {
            id: 1,
            plan_id: 101,
            officer_id: 11,
            officer_name: "Cán bộ An",
            action: "released",
            changes: { annual_enrollment_target: { old: 40, new: 10 } },
            reason: "Chuyển công tác",
            actor_name: "Quản trị Ba",
            created_at: `${YEAR}-07-02T03:00:00Z`,
          },
        ],
      },
    );
    expect(callsTo(calls, HISTORY)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Lịch sử thay đổi" }));
    const entry = (await screen.findByText("Trả chỉ tiêu về đơn vị")).closest("li")!;
    expect(entry).toHaveTextContent("Cán bộ An");
    expect(entry).toHaveTextContent("Quản trị Ba");
    expect(entry).toHaveTextContent("Lý do: Chuyển công tác");
    expect(entry).toHaveTextContent("Chỉ tiêu năm: 40 → 10");
  });
});
