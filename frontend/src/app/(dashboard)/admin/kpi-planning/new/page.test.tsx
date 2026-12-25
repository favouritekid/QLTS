// @vitest-environment jsdom
/** Trang lập kế hoạch: lưu xong mở đúng kế hoạch vừa lập, quay lại thì lập tiếp được. */
import { Activity, startTransition, Suspense, use, useState } from "react";
import { screen, waitFor } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  callsTo,
  PREVIEW,
  previewOf,
  retype,
  serve,
  unitPlan,
  YEAR,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache as render } from "@/test/utils/test-utils";
import type { KpiPlanCreate, KpiPlanPreviewRequest } from "@/types/kpi-planning.types";
import KpiPlanningCreatePage from "./page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/components/common/selectors/SmartUnitSelector", () => ({
  SmartUnitSelector: ({ onChange }: { onChange: (id: string) => void }) => (
    <>
      <button onClick={() => onChange("1")}>Đơn vị Một</button>
      <button onClick={() => onChange("2")}>Đơn vị Hai</button>
    </>
  ),
}));

const TARGET = "Chỉ tiêu nhập học cả năm (em)";
const CREATE = "POST /api/admin/kpi-planning/plans";

/** Máy chủ nhớ đơn vị nào đã lập, và báo lại khi xem trước. */
function serveCreating() {
  const planned = new Set<number>();
  return serve({
    "GET /api/meta/kpi-catalog": [],
    [PREVIEW]: ({ body }) => {
      const request = body as KpiPlanPreviewRequest;
      return previewOf(request.annual_enrollment_target, {
        current_annual_target: planned.has(request.unit_id) ? 120 : null,
      });
    },
    [CREATE]: ({ body }) => {
      const { unit_id } = body as KpiPlanCreate;
      planned.add(unit_id);
      return unitPlan({ id: 100 * unit_id, unit_id });
    },
  });
}

const saveButton = () => screen.getByRole("button", { name: "Lập kế hoạch" });

async function createFor(user: UserEvent, unitName: string) {
  await user.click(screen.getByRole("button", { name: unitName }));
  await retype(user, TARGET, "120");
  await retype(user, "Liên hệ đúng hạn, SLA (%)", "80");
  await retype(user, "Thời gian phản hồi (giờ)", "2");
  await waitFor(() => expect(saveButton()).toBeEnabled());
  await user.click(saveButton());
}

describe("Lập kế hoạch KPI", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lưu xong thì khoá nút cho tới khi trang của kế hoạch vừa lập mở ra", async () => {
    const user = userEvent.setup();
    const calls = serveCreating();
    let finishLoading = () => {};
    const loading = new Promise<void>((resolve) => (finishLoading = resolve));
    const PlanPage = ({ path }: { path: string }) => {
      use(loading);
      return <p>Đã mở {path}</p>;
    };
    // Như bộ định tuyến thật: trang mới còn tải thì trang cũ vẫn hiện.
    const App = () => {
      const [path, setPath] = useState<string | null>(null);
      push.mockImplementation((to: string) => startTransition(() => setPath(to)));
      return (
        <Suspense>
          {path === null ? <KpiPlanningCreatePage /> : <PlanPage path={path} />}
        </Suspense>
      );
    };
    render(<App />);
    await createFor(user, "Đơn vị Một");

    await waitFor(() => expect(push).toHaveBeenCalledTimes(1));
    expect(callsTo(calls, CREATE).map((call) => call.body)).toEqual([
      expect.objectContaining({
        unit_id: 1,
        fiscal_year: YEAR,
        annual_enrollment_target: 120,
      }),
    ]);
    // Đủ lâu để mọi truy vấn tải lại đã xong và đã vẽ lại.
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.getByRole("button", { name: "Đang lưu…" })).toBeDisabled();
    expect(screen.queryByText(/đã có kế hoạch năm/)).not.toBeInTheDocument();

    finishLoading();
    expect(
      await screen.findByText("Đã mở /admin/kpi-planning/100"),
    ).toBeInTheDocument();
  });

  it("quay lại trang còn giữ trạng thái cũ thì vẫn lập được cho đơn vị khác", async () => {
    const user = userEvent.setup();
    const calls = serveCreating();
    // Next.js không tháo trang vừa rời mà ẩn đi, quay lại thì hiện đúng trang ấy.
    const page = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <KpiPlanningCreatePage />
      </Activity>
    );
    const { rerender } = render(page("visible"));
    await createFor(user, "Đơn vị Một");
    await waitFor(() => expect(push).toHaveBeenCalledTimes(1));
    rerender(page("hidden"));
    rerender(page("visible"));

    expect(await screen.findByText(/đã có kế hoạch năm/)).toBeInTheDocument();
    await createFor(user, "Đơn vị Hai");
    await waitFor(() => expect(push).toHaveBeenLastCalledWith("/admin/kpi-planning/200"));
    expect(callsTo(calls, CREATE)).toHaveLength(2);
  });
});
