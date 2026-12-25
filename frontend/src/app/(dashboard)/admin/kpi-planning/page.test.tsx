// @vitest-environment jsdom
/** Trang Kế hoạch: chỉ kế hoạch đơn vị; chép và xoá theo quyền máy chủ trả. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  type Call,
  callsTo,
  COVERAGE,
  coverage,
  giveReason,
  pick,
  REASON,
  serve,
  unitPlan,
  YEAR,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache as render } from "@/test/utils/test-utils";
import KpiPlanningPage from "./page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const PLANS = "GET /api/admin/kpi-planning/plans";
const DELETE = "DELETE /api/admin/kpi-planning/plans/:id";
const CLONE = "POST /api/admin/kpi-planning/plans/:id/clone";

/** Năm nay còn mở, năm trước đã đóng: đúng cờ máy chủ trả cho quản trị. */
const asAdmin = ({ query }: Call) => {
  const year = Number(query.get("fiscal_year"));
  return coverage({ fiscal_year: year, can_allocate: year >= YEAR });
};

async function open(routes: Parameters<typeof serve>[0] = {}) {
  const calls = serve({
    [PLANS]: ({ query }) => ({
      items: [unitPlan({ fiscal_year: Number(query.get("fiscal_year")) })],
      total: 1,
      skip: 0,
      limit: 100,
    }),
    [COVERAGE]: asAdmin,
    ...routes,
  });
  render(<KpiPlanningPage />);
  await screen.findByRole("cell", { name: "Đơn vị Một" });
  return calls;
}

describe("Kế hoạch KPI của đơn vị", () => {
  beforeEach(() => vi.clearAllMocks());

  it("chỉ hỏi kế hoạch đơn vị; chỉ tiêu cán bộ thì dẫn sang Bảng chỉ tiêu đúng năm", async () => {
    const calls = await open();
    const { query } = callsTo(calls, PLANS)[0];
    expect(query.get("unit_plans_only")).toBe("true");
    expect(query.get("fiscal_year")).toBe(String(YEAR));
    expect(
      screen.getByRole("link", { name: "Giao chỉ tiêu cho cán bộ ở Bảng chỉ tiêu" }),
    ).toHaveAttribute("href", `/admin/kpi-setup?fiscal_year=${YEAR}`);
  });

  it("Quản lý chỉ có nút xem", async () => {
    await open({ [COVERAGE]: coverage({ can_allocate: false }) });
    expect(screen.getByRole("link", { name: "Xem kế hoạch của Đơn vị Một" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Lập kế hoạch" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Chép|Xoá/ })).not.toBeInTheDocument();
  });

  it("năm đã đóng: vẫn chép sang năm nay được, không xoá được", async () => {
    const user = userEvent.setup();
    const calls = await open({ [CLONE]: unitPlan({ id: 300 }) });
    await pick(user, "Chọn năm tài chính", `Năm ${YEAR - 1}`);
    await waitFor(() => expect(callsTo(calls, PLANS)).toHaveLength(2));
    const copy = await screen.findByRole("button", { name: /Chép kế hoạch của Đơn vị Một/ });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Xoá kế hoạch/ })).not.toBeInTheDocument(),
    );
    await user.click(copy);
    await pick(user, "Sang năm", `Năm ${YEAR}`);
    await user.click(screen.getByRole("button", { name: "Chép" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/admin/kpi-planning/300"));
    expect(callsTo(calls, CLONE).map((call) => call.body)).toEqual([{ fiscal_year: YEAR }]);
  });

  it("xoá phải có lý do", async () => {
    const user = userEvent.setup();
    const calls = await open({ [DELETE]: () => new Response(null, { status: 204 }) });
    await user.click(await screen.findByRole("button", { name: "Xoá kế hoạch của Đơn vị Một" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Xoá kế hoạch" })).toBeDisabled();
    await giveReason(user);
    await user.click(dialog.getByRole("button", { name: "Xoá kế hoạch" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(callsTo(calls, DELETE).map((call) => [call.path, call.body])).toEqual([
      ["/api/admin/kpi-planning/plans/100", { reason: REASON }],
    ]);
  });
});
