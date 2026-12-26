// @vitest-environment jsdom
/** Bảng chỉ tiêu: nơi duy nhất để giao, sửa, chia đều và trả về đơn vị. */
import { onlineManager } from "@tanstack/react-query";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { delay } from "msw";
import type { ReactNode } from "react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useKpiPlans } from "@/hooks/useKpiPlanning";
import { useKpiCoverage } from "@/hooks/useKpiSetup";
import { LOCAL_FALLBACK } from "@/lib/hooks/use-kpi-catalog";
import {
  type Call,
  callsTo,
  COVERAGE,
  coverage,
  giveReason,
  idleOfficer,
  officerRow,
  pick,
  PREVIEW,
  previewOf,
  REASON,
  refuse,
  returnableBy,
  retype,
  serve,
  unitPlan,
  unitRow,
  YEAR,
} from "@/test/kpi-test-helpers";
import { goTo, renderAt } from "@/test/retained-page";
import type { AllocateRequest, AllocationSuggestion } from "@/types/kpi-planning.types";
import type { CoverageReport } from "@/types/kpi-setup.types";
import KpiSetupPage from "./page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock(
  "next/navigation",
  async () => (await import("@/test/retained-page")).navigation,
);

const PATH = "/admin/kpi-setup";
const CREATE = "POST /api/admin/kpi-planning/plans";
const ALLOCATE = "POST /api/admin/kpi-planning/plans/:id/allocations";
const RELEASE = "POST /api/admin/kpi-planning/plans/:id/release";
const SUGGEST = "GET /api/admin/kpi-planning/plans/:id/allocations/suggestion";
const PLANS = "GET /api/admin/kpi-planning/plans";

const ALLOCATED = { changed: 1, unit_target: 120, allocated: 70, remaining: 50 };

async function open(
  report: Partial<CoverageReport> = {},
  routes: Parameters<typeof serve>[0] = {},
  beside: ReactNode = null,
) {
  const calls = serve({ [COVERAGE]: coverage(report), ...routes });
  await renderAt(
    PATH,
    <>
      <KpiSetupPage />
      {beside}
    </>,
    <OtherPage />,
  );
  await screen.findByRole("heading", { name: "Đơn vị và chỉ tiêu" });
  return calls;
}

/** Màn hình chỉ tiêu khác cũng đang mở: lưu xong thì nó tải lại cùng bảng. */
function OtherScreen() {
  useKpiPlans({ fiscal_year: YEAR });
  return null;
}

/** Trang mà người dùng sang xem giữa chừng: nó cũng lấy bảng này, nên bảng được tải lại. */
function OtherPage() {
  useKpiCoverage(YEAR, { staleTime: 0 });
  return null;
}

/** Rời trang, trang kia tải lại bảng, rồi quay lại. */
async function leaveAndReturn(calls: Call[]) {
  const loaded = callsTo(calls, COVERAGE).length;
  goTo("/admin/kpi-hub");
  await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(loaded + 1));
  goTo(PATH);
}

/** Bảng tải lại phía sau hộp đang mở: mạng mất rồi có lại khi số trên bảng đã cũ. */
async function reloadBehind(calls: Call[], route = COVERAGE) {
  const loaded = callsTo(calls, route).length;
  const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10 * 60_000);
  act(() => {
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  await waitFor(() => expect(callsTo(calls, route)).toHaveLength(loaded + 1));
  clock.mockRestore();
}

/** Bảng trả `first`; gọi `change()` rồi thì trả `then`, như có người vừa đổi xong. */
function changingBoard(then: CoverageReport, first = coverage()) {
  let now = first;
  return {
    answer: () => now,
    change: () => {
      now = then;
    },
  };
}

/** Bấm nút ở dòng của một cán bộ rồi chờ bảng được hỏi lại. */
async function openFor(user: UserEvent, calls: Call[], name: string, action: string) {
  const loaded = callsTo(calls, COVERAGE).length;
  await user.click(within(rowOf(name)).getByRole("button", { name: action }));
  await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(loaded + 1));
}

const onlyOfficer = (over: Parameters<typeof officerRow>[0], unit = {}) =>
  coverage({ units: [unitRow({ ...unit, officers: [officerRow(over)] })] });

/** Bảng khi đã sang tháng `open`, Cán bộ An vẫn giữ 5 em mỗi tháng. */
const boardIn = (open: number) =>
  coverage({
    open_month: open,
    default_release_month: open + 1,
    units: [
      unitRow({
        officers: [
          officerRow({ held_target: (13 - open) * 5, returnable: returnableBy(open, 5) }),
          idleOfficer(),
        ],
      }),
    ],
  });

const rowOf = (name: string) => screen.getByText(name).closest("tr")!;
const button = (name: string | RegExp) => screen.queryByRole("button", { name });

describe("Bảng chỉ tiêu", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    goTo(PATH);
  });

  // ===========================================================================
  // Ai hiện ở đâu, nút nào của ai
  // ===========================================================================

  it("người chưa giao ghi 'Chưa giao' và chỉ có nút Giao; người đang giữ có Sửa và Trả về", async () => {
    await open();
    const idle = within(rowOf("Cán bộ Bình"));
    expect(idle.getByText("Chưa giao")).toBeInTheDocument();
    expect(idle.getByRole("button", { name: "Giao" })).toBeInTheDocument();
    expect(idle.queryByRole("button", { name: "Trả về đơn vị" })).not.toBeInTheDocument();

    const holding = within(rowOf("Cán bộ An"));
    expect(holding.getByRole("button", { name: "Sửa" })).toBeInTheDocument();
    expect(holding.getByRole("button", { name: "Trả về đơn vị" })).toBeInTheDocument();
    expect(screen.getByText("Đã giao 40 trên 120 em")).toBeInTheDocument();
    expect(screen.getByText("Đơn vị còn 80 em chưa giao")).toBeInTheDocument();
  });

  it.each([
    ["locked", "Đã nghỉ"],
    ["role_changed", "Đã đổi vai trò"],
    ["moved", "Đã chuyển đơn vị"],
  ] as const)("người %s vẫn có dòng, có nhãn '%s', chỉ trả về được", async (standing, label) => {
    await open({ units: [unitRow({ officers: [officerRow({ standing })] })] });
    const row = within(rowOf("Cán bộ An"));
    expect(row.getByText(label)).toBeInTheDocument();
    expect(row.getByRole("button", { name: "Trả về đơn vị" })).toBeInTheDocument();
    expect(row.queryByRole("button", { name: "Sửa" })).not.toBeInTheDocument();
  });

  it("đã trả hết phần còn lại thì không còn nút trả về", async () => {
    await open({
      units: [unitRow({ officers: [officerRow({ held_target: 0, is_holding: false })] })],
    });
    expect(
      within(rowOf("Cán bộ An")).queryByRole("button", { name: "Trả về đơn vị" }),
    ).not.toBeInTheDocument();
  });

  it("các tháng còn lại là 0 em mà vẫn đang giao thì vẫn trả về được", async () => {
    const user = userEvent.setup();
    await open({
      units: [unitRow({ officers: [officerRow({ standing: "moved", held_target: 0 })] })],
    });
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Các tháng còn lại là 0 em nhưng vẫn đang giao cho cán bộ này.",
    );
  });

  it("đơn vị đang giao vượt: nói vượt bao nhiêu, hạ được từng người, không nâng thêm được", async () => {
    const user = userEvent.setup();
    const calls = await open(
      {
        units: [
          unitRow({
            annual_target: 50,
            allocated_target: 80,
            remaining_target: -30,
            held_beyond_unit: 12,
          }),
        ],
      },
      { [ALLOCATE]: ALLOCATED },
    );
    expect(screen.getByText("Đơn vị giao vượt 30 em")).toBeInTheDocument();
    expect(screen.queryByText(/-30/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Tổng cả năm không vượt/)).not.toBeInTheDocument();

    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await giveReason(user);
    await retype(user, "Chỉ tiêu cả năm (em)", "25");
    expect(screen.getByText(/Sau khi lưu đơn vị giao vượt 15 em/)).toBeInTheDocument();
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).not.toHaveAttribute("aria-invalid");
    expect(screen.getByRole("button", { name: "Lưu" })).toBeEnabled();
    await retype(user, "Chỉ tiêu cả năm (em)", "41{Enter}");
    expect(
      screen.getByText("Đơn vị chỉ còn giao được 40 em cho cán bộ này."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    expect(callsTo(calls, ALLOCATE)).toHaveLength(0);
  });

  it("Quản lý chỉ xem: không có nút lập, giao, sửa, chia đều, trả về", async () => {
    await open({
      can_allocate: false,
      units: [
        unitRow(),
        unitRow({
          unit_id: 2,
          unit_name: "Đơn vị Hai",
          plan_id: null,
          annual_target: null,
          officers: [idleOfficer({ officer_id: 21, officer_name: "Cán bộ Dung" })],
        }),
      ],
    });
    for (const name of ["Giao", "Sửa", "Trả về đơn vị", "Chia đều", "Sửa kế hoạch", "Lập kế hoạch"]) {
      expect(button(name)).not.toBeInTheDocument();
    }
    expect(button("Chi tiết chỉ tiêu của Cán bộ An")).toBeInTheDocument();
  });

  it("đơn vị chưa có kế hoạch: mời lập kế hoạch, chưa giao được cho ai", async () => {
    await open({
      units: [
        unitRow({
          plan_id: null,
          annual_target: null,
          allocated_target: 0,
          remaining_target: null,
          officers: [idleOfficer()],
        }),
      ],
    });
    expect(screen.getByText("Chưa lập kế hoạch")).toBeInTheDocument();
    expect(button("Lập kế hoạch")).toBeInTheDocument();
    expect(button("Chia đều")).not.toBeInTheDocument();
    expect(button("Giao")).not.toBeInTheDocument();
  });

  it("đơn vị ngoài phân phối ngành nằm ở nhóm riêng", async () => {
    await open({
      units: [
        unitRow(),
        unitRow({ unit_id: 9, unit_name: "Tổ Hành chính", is_distributing: false, officers: [] }),
      ],
    });
    const others = screen.getByRole("heading", { name: "Đơn vị khác" }).closest("section")!;
    expect(within(others).getByText("Tổ Hành chính")).toBeInTheDocument();
    expect(within(others).queryByText("Đơn vị Một")).not.toBeInTheDocument();
  });

  it("cán bộ giữ nhiều hơn phần đơn vị đặt cho các tháng còn lại: chỉ nhắc, vẫn giao được", async () => {
    await open({ units: [unitRow({ held_beyond_unit: 6 })] });
    expect(screen.getByText(/nhiều hơn phần đơn vị đặt cho các tháng còn lại 6 em/)).toBeInTheDocument();
    expect(button("Giao")).toBeEnabled();
  });

  it("mở đúng năm mà trang khác dẫn sang", async () => {
    goTo(`${PATH}?fiscal_year=${YEAR - 1}`);
    const calls = await open();
    expect(callsTo(calls, COVERAGE).map((call) => call.query.get("fiscal_year"))).toEqual([
      String(YEAR - 1),
    ]);
  });

  it("đang xem năm này mà theo liên kết sang năm khác thì bảng đổi theo", async () => {
    const calls = await open();
    goTo(`${PATH}?fiscal_year=${YEAR + 1}`);
    expect(screen.getByRole("combobox", { name: "Chọn năm tài chính" })).toHaveTextContent(
      `Năm ${YEAR + 1}`,
    );
    await waitFor(() =>
      expect(callsTo(calls, COVERAGE).at(-1)?.query.get("fiscal_year")).toBe(String(YEAR + 1)),
    );
  });

  it("trang đã rời được hiện lại với năm khác thì vẫn đúng năm ghi trên địa chỉ", async () => {
    await open();
    goTo("/admin/kpi-planning");
    goTo(`${PATH}?fiscal_year=${YEAR + 1}`);
    await screen.findByRole("heading", { name: "Đơn vị và chỉ tiêu" });
    expect(window.location.search).toBe(`?fiscal_year=${YEAR + 1}`);
    expect(screen.getByRole("combobox", { name: "Chọn năm tài chính" })).toHaveTextContent(
      `Năm ${YEAR + 1}`,
    );
  });

  it("đang lập kế hoạch năm sau, sang Lịch nghỉ rồi quay lại: hộp và số đang gõ còn nguyên", async () => {
    const user = userEvent.setup();
    goTo(`${PATH}?fiscal_year=${YEAR + 1}`);
    await open(
      {
        fiscal_year: YEAR + 1,
        units: [unitRow({ plan_id: null, annual_target: null, officers: [] })],
      },
      { "GET /api/meta/kpi-catalog": LOCAL_FALLBACK, [PREVIEW]: previewOf(60) },
    );
    await user.click(screen.getByRole("button", { name: "Lập kế hoạch" }));
    await user.type(screen.getByLabelText("Chỉ tiêu nhập học cả năm (em)"), "60");

    goTo("/admin/kpi-planning/holidays");
    goTo(`${PATH}?fiscal_year=${YEAR + 1}`);
    expect(
      await screen.findByRole("dialog", { name: `Lập kế hoạch năm ${YEAR + 1}` }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Chỉ tiêu nhập học cả năm (em)")).toHaveValue(60);
  });

  it("chọn năm ngay trên bảng thì địa chỉ đổi theo, tải lại trang vẫn đúng năm", async () => {
    const user = userEvent.setup();
    const calls = await open();
    await pick(user, "Chọn năm tài chính", `Năm ${YEAR + 1}`);
    expect(window.location.pathname + window.location.search).toBe(
      `/admin/kpi-setup?fiscal_year=${YEAR + 1}`,
    );
    await waitFor(() =>
      expect(callsTo(calls, COVERAGE).at(-1)?.query.get("fiscal_year")).toBe(String(YEAR + 1)),
    );
  });

  it("chi tiết mở ngay trên bảng thì không có liên kết dẫn về chính bảng", async () => {
    const user = userEvent.setup();
    await open(
      {},
      {
        "GET /api/admin/kpi-planning/plans/:id": unitPlan({
          id: 101,
          officer_id: 11,
          annual_enrollment_target: 40,
        }),
      },
    );
    await user.click(screen.getByRole("button", { name: "Chi tiết chỉ tiêu của Cán bộ An" }));
    const sheet = await screen.findByRole("dialog", {
      name: `Chỉ tiêu năm ${YEAR}: Cán bộ An`,
    });
    expect(sheet).toHaveTextContent("Đơn vị Một · chỉ tiêu cả năm 40 em");
    expect(within(sheet).queryByRole("link")).not.toBeInTheDocument();
  });

  // ===========================================================================
  // Giao, sửa
  // ===========================================================================

  it("giao mới: gửi từ tháng đang mở, kèm số đang hiện là 0, rồi tải lại bảng", async () => {
    const user = userEvent.setup();
    const calls = await open({}, { [ALLOCATE]: ALLOCATED });
    await openFor(user, calls, "Cán bộ Bình", "Giao");
    await user.type(screen.getByLabelText("Chỉ tiêu cả năm (em)"), "30");
    expect(screen.getByText(/Sau khi lưu đơn vị còn 50 em chưa giao/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const sent = callsTo(calls, ALLOCATE);
    expect(sent.map((call) => [call.path, call.body])).toEqual([
      [
        "/api/admin/kpi-planning/plans/100/allocations",
        {
          from_month: 7,
          items: [{ officer_id: 12, annual_target: 30, current_target: 0 }],
          reason: REASON,
        },
      ],
    ]);
    await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(3));
  });

  it("sửa: hiện số đang giữ, đổi được tháng áp dụng, gửi kèm số cũ để máy chủ đối chiếu", async () => {
    const user = userEvent.setup();
    const calls = await open({}, { [ALLOCATE]: ALLOCATED });
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Đang có 40 em cả năm, trong đó còn giữ 30 em từ tháng 7.",
    );
    await giveReason(user);
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await pick(user, "Áp dụng từ tháng", "Tháng 9");
    await user.click(screen.getByRole("button", { name: "Lưu" }));

    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toEqual({
      from_month: 9,
      items: [{ officer_id: 11, annual_target: 55, current_target: 40 }],
      reason: REASON,
    });
  });

  it("đã trả hết phần còn lại, còn số của các tháng đã qua: giao tiếp đúng số ấy được", async () => {
    const user = userEvent.setup();
    const calls = await open(
      { units: onlyOfficer({ held_target: 0, is_holding: false, returnable: {} }).units },
      { [ALLOCATE]: ALLOCATED },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
      from_month: 7,
      items: [{ officer_id: 11, annual_target: 40, current_target: 40 }],
    });
  });

  it("lưu mà không đổi gì: nói chỉ tiêu không đổi", async () => {
    const user = userEvent.setup();
    await open({}, { [ALLOCATE]: { ...ALLOCATED, changed: 0 } });
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Chỉ tiêu không đổi"));
  });

  it("tháng đã qua không có trong danh sách chọn", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(within(rowOf("Cán bộ Bình")).getByRole("button", { name: "Giao" }));
    await user.click(screen.getByRole("combobox", { name: "Áp dụng từ tháng" }));
    const months = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(months).toEqual(["Tháng 7", "Tháng 8", "Tháng 9", "Tháng 10", "Tháng 11", "Tháng 12"]);
  });

  it("quá phần đơn vị còn giao được thì báo còn bao nhiêu và không gửi được", async () => {
    const user = userEvent.setup();
    const calls = await open({}, { [ALLOCATE]: ALLOCATED });
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await giveReason(user);
    // Còn 80 em chưa giao, cộng 40 em người này đang có.
    await retype(user, "Chỉ tiêu cả năm (em)", "121{Enter}");
    expect(
      screen.getByText("Đơn vị chỉ còn giao được 120 em cho cán bộ này."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    expect(callsTo(calls, ALLOCATE)).toHaveLength(0);

    await retype(user, "Chỉ tiêu cả năm (em)", "120");
    expect(screen.getByRole("button", { name: "Lưu" })).toBeEnabled();
  });

  it("đang vướng phần còn giao được mà đơn vị vừa được nâng: kiểm tra lại ngay trong hộp là lưu được", async () => {
    const user = userEvent.setup();
    const board = changingBoard(
      coverage({ units: [unitRow({ annual_target: 300, remaining_target: 260 })] }),
    );
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    await openFor(user, calls, "Cán bộ An", "Sửa");
    await retype(user, "Chỉ tiêu cả năm (em)", "150");
    await giveReason(user);
    const save = screen.getByRole("button", { name: "Lưu" });
    const tooMany = "Đơn vị chỉ còn giao được 120 em cho cán bộ này.";

    // Chưa ai nâng: hỏi lại thì vẫn khoá.
    await user.click(screen.getByRole("button", { name: "Kiểm tra lại" }));
    await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(3));
    const recheck = await screen.findByRole("button", { name: "Kiểm tra lại" });
    expect(screen.getByText(tooMany)).toBeInTheDocument();
    expect(save).toBeDisabled();

    board.change();
    await user.click(recheck);
    await waitFor(() => expect(save).toBeEnabled());
    expect(screen.queryByText(tooMany)).not.toBeInTheDocument();
    await user.click(save);
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
      items: [{ officer_id: 11, annual_target: 150, current_target: 40 }],
      reason: REASON,
    });
  });

  it.each(["0", "1.5", "10001"])("chỉ tiêu %s thì không gửi được", async (text) => {
    const user = userEvent.setup();
    await open();
    await user.click(within(rowOf("Cán bộ Bình")).getByRole("button", { name: "Giao" }));
    await user.type(screen.getByLabelText("Chỉ tiêu cả năm (em)"), text);
    await giveReason(user);
    expect(screen.getByText("Nhập số nguyên từ 1 tới 10.000.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
  });

  const FORTY_FIVE = onlyOfficer(
    {
      annual_target: 45,
      held_target: 35,
      returnable: { 7: 35, 8: 30, 9: 25, 10: 20, 11: 15, 12: 10 },
    },
    { allocated_target: 45, remaining_target: 75 },
  );
  const CHANGED = "Chỉ tiêu của cán bộ này vừa được đổi từ 40 thành 45 em.";
  const PLAN_GONE =
    "Kế hoạch đơn vị mà hộp này đang mở không còn nữa. Đóng hộp rồi xem lại bảng.";

  it("người khác vừa đổi số: hiện lý do, giữ hộp, xem số mới rồi lưu lần nữa thì được", async () => {
    const user = userEvent.setup();
    const reason = "Chỉ tiêu của Cán bộ An vừa đổi thành 45. Xem lại rồi lưu.";
    const board = changingBoard(FORTY_FIVE);
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [ALLOCATE]: ({ body }) =>
          (body as AllocateRequest).items[0].current_target === 45
            ? ALLOCATED
            : refuse(409, "KPI_ALLOCATION_STALE", reason),
      },
    );
    await openFor(user, calls, "Cán bộ An", "Sửa");
    board.change();
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason));
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).toHaveValue(55);
    await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(3));
    expect(await screen.findByText(/Đang có 45 em cả năm/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(CHANGED);

    await user.click(screen.getByRole("button", { name: "Tiếp tục với số mới" }));
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(
      callsTo(calls, ALLOCATE).map((call) => (call.body as AllocateRequest).items),
    ).toEqual([
      [{ officer_id: 11, annual_target: 55, current_target: 40 }],
      [{ officer_id: 11, annual_target: 55, current_target: 45 }],
    ]);
  });

  it("bảng tải lại phía sau hộp mà số đã khác: chưa xem số mới thì chưa lưu được", async () => {
    const user = userEvent.setup();
    const board = changingBoard(FORTY_FIVE);
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    await openFor(user, calls, "Cán bộ An", "Sửa");
    await giveReason(user);
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    board.change();
    await reloadBehind(calls);
    expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    await user.type(screen.getByLabelText("Chỉ tiêu cả năm (em)"), "{Enter}");
    expect(callsTo(calls, ALLOCATE)).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Tiếp tục với số mới" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).toHaveValue(55);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
      items: [{ officer_id: 11, annual_target: 55, current_target: 45 }],
    });
  });

  it("chưa gõ số mà người khác vừa đổi: ô theo số mới, lưu không đè mất phần vừa nâng", async () => {
    const user = userEvent.setup();
    const board = changingBoard(FORTY_FIVE);
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    await openFor(user, calls, "Cán bộ An", "Sửa");
    await pick(user, "Áp dụng từ tháng", "Tháng 9");
    await giveReason(user);
    board.change();
    await reloadBehind(calls);

    expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).toHaveValue(45);
    await user.click(screen.getByRole("button", { name: "Tiếp tục với số mới" }));
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toEqual({
      from_month: 9,
      items: [{ officer_id: 11, annual_target: 45, current_target: 45 }],
      reason: REASON,
    });
  });

  it("đơn vị vừa được nâng ở nơi khác mà bảng chưa biết: mở hộp là giao được theo số mới", async () => {
    const user = userEvent.setup();
    const board = changingBoard(
      coverage({ units: [unitRow({ annual_target: 300, remaining_target: 260 })] }),
    );
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    board.change();
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await retype(user, "Chỉ tiêu cả năm (em)", "150");
    await giveReason(user);

    const save = screen.getByRole("button", { name: "Lưu" });
    await waitFor(() => expect(save).toBeEnabled());
    // Số của chính cán bộ này không đổi nên không có gì phải báo.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(save);
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
      items: [{ officer_id: 11, annual_target: 150, current_target: 40 }],
    });
  });

  it.each(["Sửa", "Trả về đơn vị"])(
    "%s: số đã đổi từ trước lúc mở hộp mà bảng chưa biết thì hộp báo ngay",
    async (action) => {
      const user = userEvent.setup();
      const board = changingBoard(FORTY_FIVE);
      await open({}, { [COVERAGE]: board.answer });
      board.change();
      await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: action }));
      expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
    },
  );

  it("bảng mở từ tháng trước: hộp sửa chuyển sang tháng đang mở, nói rõ rồi mới cho lưu", async () => {
    const user = userEvent.setup();
    const board = changingBoard(boardIn(8));
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    board.change();
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await giveReason(user);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Tháng 7 đã qua, nên hộp chuyển sang tháng 8.",
    );
    expect(screen.getByRole("combobox", { name: "Áp dụng từ tháng" })).toHaveTextContent(
      "Tháng 8",
    );
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Tiếp tục với số mới" }));
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({ from_month: 8 });
  });

  it("đang mở hộp sửa mà sang tháng mới: tháng đã chọn còn dùng được thì giữ, không hỏi lại", async () => {
    const user = userEvent.setup();
    const board = changingBoard(boardIn(8));
    const calls = await open({}, { [COVERAGE]: board.answer, [ALLOCATE]: ALLOCATED });
    await openFor(user, calls, "Cán bộ An", "Sửa");
    await pick(user, "Áp dụng từ tháng", "Tháng 9");
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await giveReason(user);
    board.change();
    await reloadBehind(calls);
    expect(await screen.findByText(/còn giữ 25 em từ tháng 8/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
    expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({ from_month: 9 });
  });

  it.each([null, 900])(
    "kế hoạch đơn vị bị xoá ở nơi khác (mã bây giờ: %s): hộp nói rõ, không gửi thêm được",
    async (planId) => {
      const user = userEvent.setup();
      const board = changingBoard(
        coverage({
          units: [
            unitRow({
              plan_id: planId,
              annual_target: planId && 120,
              allocated_target: 0,
              remaining_target: planId && 120,
              officers: [idleOfficer()],
            }),
          ],
        }),
      );
      const calls = await open(
        {},
        {
          [COVERAGE]: board.answer,
          [ALLOCATE]: () => {
            board.change();
            return refuse(404, "RESOURCE_NOT_FOUND", "KPI Plan not found");
          },
        },
      );
      await openFor(user, calls, "Cán bộ Bình", "Giao");
      await user.type(screen.getByLabelText("Chỉ tiêu cả năm (em)"), "30");
      await giveReason(user);
      await user.click(screen.getByRole("button", { name: "Lưu" }));

      await waitFor(() => expect(screen.getByRole("dialog")).toHaveTextContent(PLAN_GONE));
      const dialog = within(screen.getByRole("dialog"));
      expect(dialog.queryByRole("button", { name: "Lưu" })).not.toBeInTheDocument();
      expect(callsTo(calls, ALLOCATE)).toHaveLength(1);
      await user.click(dialog.getByRole("button", { name: "Đóng" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    },
  );

  it.each(["Chia đều", "Sửa kế hoạch"])(
    "đang mở hộp %s mà kế hoạch đơn vị bị xoá rồi lập lại thì hộp cũng nói rõ",
    async (action) => {
      const user = userEvent.setup();
      const board = changingBoard(coverage({ units: [unitRow({ plan_id: 900 })] }));
      const calls = await open(
        {},
        {
          [COVERAGE]: board.answer,
          [SUGGEST]: { from_month: 7, pool: 0, remaining: 80, items: [] },
          "GET /api/admin/kpi-planning/plans/:id": unitPlan(),
          "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
          [PREVIEW]: previewOf(120, { current_annual_target: 120 }),
        },
      );
      await user.click(screen.getByRole("button", { name: action }));
      await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(2));
      board.change();
      await reloadBehind(calls);
      await waitFor(() => expect(screen.getByRole("dialog")).toHaveTextContent(PLAN_GONE));
    },
  );

  const RELEASED_ALL = { from_month: 8, returned: 40, kept: 0, unit_target: 120, allocated: 0, remaining: 120 };
  const RELEASED_PART = { ...RELEASED_ALL, returned: 25, kept: 15, allocated: 15, remaining: 105 };
  const IDLE_AN = [idleOfficer({ officer_id: 11, officer_name: "Cán bộ An" })];
  const JULY_LEFT = [officerRow({ annual_target: 15, held_target: 5, returnable: { 7: 5 } })];
  it.each([
    ["Sửa", "Lưu", ALLOCATE, ALLOCATED, IDLE_AN],
    ["Trả về đơn vị", "Trả về đơn vị", RELEASE, RELEASED_ALL, IDLE_AN],
    ["Trả một phần", "Trả về đơn vị", RELEASE, RELEASED_PART, JULY_LEFT],
    // Người đã chuyển đi: trả hết là dòng của họ không còn trên bảng.
    ["Trả về đơn vị", "Trả về đơn vị", RELEASE, RELEASED_ALL, []],
  ])("%s xong, bảng còn đang tải lại: không báo nhầm là người khác vừa đổi", async (action, confirm, route, answer, officers) => {
    const user = userEvent.setup();
    let wrongAlerts = 0;
    let saved = false;
    await open(
      {},
      {
        [COVERAGE]: () =>
          saved ? coverage({ units: [unitRow({ officers })] }) : coverage(),
        // Tải lại chậm hơn bảng, nên hộp còn mở khi bảng đã có số mới.
        [PLANS]: async () => {
          if (saved) await delay(200);
          return { items: [], total: 0 };
        },
        [route]: () => {
          saved = true;
          return answer;
        },
      },
      <OtherScreen />,
    );
    const opener = action === "Sửa" ? "Sửa" : "Trả về đơn vị";
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: opener }));
    const dialog = screen.getByRole("dialog");
    const watch = new MutationObserver(() => {
      if (/Tiếp tục với số mới|đã được trả hết/.test(dialog.textContent ?? "")) wrongAlerts += 1;
    });
    watch.observe(dialog, { childList: true, subtree: true, characterData: true });
    await giveReason(user);
    await user.click(within(dialog).getByRole("button", { name: confirm }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    watch.disconnect();
    expect({ saved, wrongAlerts }).toEqual({ saved: true, wrongAlerts: 0 });
  });

  it("bảng tải lại mà số vẫn thế thì không làm phiền người đang nhập", async () => {
    const user = userEvent.setup();
    const calls = await open();
    await openFor(user, calls, "Cán bộ An", "Sửa");
    await giveReason(user);
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await reloadBehind(calls);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu" })).toBeEnabled();
  });

  it("lập kế hoạch xong, bảng còn đang tải lại: không báo nhầm là đơn vị đã có kế hoạch", async () => {
    const user = userEvent.setup();
    let wrongAlerts = 0;
    let saved = false;
    const blank = unitRow({
      plan_id: null,
      annual_target: null,
      allocated_target: 0,
      remaining_target: null,
      officers: [idleOfficer()],
    });
    await open(
      {},
      {
        "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
        // Bảng nặng hơn phần xem trước nên lần tải lại về sau.
        [COVERAGE]: async () => {
          if (!saved) return coverage({ units: [blank] });
          await delay(400);
          return coverage();
        },
        [PREVIEW]: () => previewOf(300, { current_annual_target: saved ? 300 : null }),
        [CREATE]: () => {
          saved = true;
          return unitPlan();
        },
      },
    );
    await user.click(screen.getByRole("button", { name: "Lập kế hoạch" }));
    const dialog = screen.getByRole("dialog");
    const watch = new MutationObserver(() => {
      if (/đã có kế hoạch năm/.test(dialog.textContent ?? "")) wrongAlerts += 1;
    });
    watch.observe(dialog, { childList: true, subtree: true, characterData: true });
    await user.type(screen.getByLabelText("Chỉ tiêu nhập học cả năm (em)"), "300");
    const save = within(dialog).getByRole("button", { name: "Lập kế hoạch" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), {
      timeout: 3000,
    });
    watch.disconnect();
    expect({ saved, wrongAlerts }).toEqual({ saved: true, wrongAlerts: 0 });
  });

  // ===========================================================================
  // Trả về đơn vị
  // ===========================================================================

  it("trả về: mặc định từ tháng sau, gửi kế hoạch của chính cán bộ ấy", async () => {
    const user = userEvent.setup();
    const calls = await open(
      {},
      { [RELEASE]: { from_month: 8, returned: 25, kept: 15, unit_target: 120, allocated: 15, remaining: 105 } },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent(
      "Đang có 40 em cả năm, trong đó còn giữ 30 em từ tháng 7.",
    );
    expect(within(dialog).getByRole("combobox", { name: "Trả về từ tháng" })).toHaveTextContent(
      "Tháng 8",
    );
    expect(dialog).toHaveTextContent(
      "Đơn vị nhận lại 25 em, cán bộ này còn 15 em cả năm.",
    );
    await giveReason(user);
    await user.click(within(dialog).getByRole("button", { name: "Trả về đơn vị" }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Đã trả 25 em về đơn vị từ tháng 8"));
    expect(callsTo(calls, RELEASE).map((call) => [call.path, call.body])).toEqual([
      [
        "/api/admin/kpi-planning/plans/101/release",
        { from_month: 8, current_target: 40, expected_return: 25, reason: REASON },
      ],
    ]);
  });

  it("trả về các tháng 0 em: nói đã ngừng giao, không nói đã trả 0 em", async () => {
    const user = userEvent.setup();
    const calls = await open(
      onlyOfficer({ held_target: 0, returnable: returnableBy(7, 0) }),
      { [RELEASE]: { from_month: 8, returned: 0, kept: 40, unit_target: 120, allocated: 40, remaining: 80 } },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Không có em nào để trả về, chỉ ngừng giao từ tháng 8. Chỉ tiêu cả năm vẫn là 40 em.",
    );
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Đã ngừng giao từ tháng 8, chỉ tiêu năm giữ nguyên 40 em",
      ),
    );
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({ expected_return: 0 });
  });

  it("người khác vừa trả về trước: hộp nói không còn giữ gì, không gửi lại được", async () => {
    const user = userEvent.setup();
    const reason = "Cán bộ không còn tháng nào được giao từ tháng 8 trở đi.";
    const releasedByOther = onlyOfficer(
      { annual_target: 10, held_target: 0, is_holding: false, returnable: {} },
      { allocated_target: 10, remaining_target: 110 },
    );
    const board = changingBoard(releasedByOther);
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: () => refuse(400, "KPI_NOTHING_TO_RELEASE", reason),
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    board.change();
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    await user.click(confirm);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason));
    await waitFor(() =>
      expect(dialog).toHaveTextContent("Cán bộ này không còn giữ chỉ tiêu nào từ tháng 7."),
    );
    expect(dialog).not.toHaveTextContent("vẫn đang giao");
    expect(confirm).toBeDisabled();
    // Không còn gì để trả thì cũng không có gì để chọn hay để "tiếp tục".
    expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole("button", { name: "Tiếp tục với số mới" }),
    ).not.toBeInTheDocument();
  });

  it.each([
    // Cùng 40 em, nhưng là một kế hoạch khác.
    [
      "giao lại: không trả nhầm phần vừa giao",
      onlyOfficer({ plan_id: 102, held_target: 40 }),
      coverage(),
    ],
    [
      "dòng ấy không còn trên bảng: không gửi mãi tới kế hoạch đã xoá",
      coverage({ units: [unitRow({ officers: [idleOfficer()], allocated_target: 0, remaining_target: 120 })] }),
      onlyOfficer({ standing: "moved" }),
    ],
  ])("đang mở hộp trả về mà người khác trả hết rồi %s", async (_, after, before) => {
    const user = userEvent.setup();
    const board = changingBoard(after, before);
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { from_month: 8, returned: 40, kept: 0, unit_target: 120, allocated: 0, remaining: 120 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);

    await waitFor(() =>
      expect(dialog).toHaveTextContent(
        "Chỉ tiêu mà hộp này đang mở đã được trả hết về đơn vị. Đóng hộp rồi xem lại bảng.",
      ),
    );
    expect(dialog).not.toHaveTextContent("Đang có 40 em");
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    expect(callsTo(calls, RELEASE)).toHaveLength(0);
  });

  it("đang mở hộp trả về mà chỉ tiêu vừa được nâng: phải xem số mới rồi mới trả được", async () => {
    const user = userEvent.setup();
    const board = changingBoard(FORTY_FIVE);
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { from_month: 8, returned: 30, kept: 15, unit_target: 120, allocated: 15, remaining: 105 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(CHANGED);
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Tiếp tục với số mới" }));
    await user.click(confirm);
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({
      current_target: 45,
      expected_return: 30,
    });
  });

  it("đang mở hộp trả về mà sang tháng mới: vẫn trả từ tháng đang hiện, không lùi thêm một tháng", async () => {
    const user = userEvent.setup();
    const board = changingBoard(boardIn(8));
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { from_month: 8, returned: 25, kept: 15, unit_target: 120, allocated: 15, remaining: 105 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);
    await waitFor(() => expect(dialog).toHaveTextContent("còn giữ 25 em từ tháng 8"));

    expect(within(dialog).getByRole("combobox")).toHaveTextContent("Tháng 8");
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({
      from_month: 8,
      expected_return: 25,
    });
  });

  it.each([
    [
      "đã qua",
      boardIn(9),
      "Tháng 8 đã qua, nên hộp chuyển sang tháng 10.",
      { from_month: 10, expected_return: 15 },
    ],
    [
      "vừa được trả về ở nơi khác",
      onlyOfficer({ held_target: 5, returnable: { 7: 5 } }),
      "Từ tháng 8 cán bộ này không còn giữ chỉ tiêu nào, nên hộp chuyển sang tháng 7.",
      { from_month: 7, expected_return: 5 },
    ],
  ])("tháng đang hiện %s: hộp chuyển tháng, nói rõ rồi mới cho trả về", async (_, after, notice, body) => {
    const user = userEvent.setup();
    const board = changingBoard(after);
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { ...body, returned: 1, kept: 0, unit_target: 120, allocated: 0, remaining: 120 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(notice);
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Tiếp tục với số mới" }));
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    await user.click(confirm);
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject(body);
  });

  it("sang trang khác rồi quay lại, tháng đã chọn không trả về được nữa: hộp nói đúng tháng ấy", async () => {
    const user = userEvent.setup();
    const board = changingBoard(
      onlyOfficer({ annual_target: 20, held_target: 10, returnable: { 7: 10, 8: 5 } }),
    );
    const calls = await open({}, { [COVERAGE]: board.answer });
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await pick(user, "Trả về từ tháng", "Tháng 10");
    board.change();
    await leaveAndReturn(calls);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Từ tháng 10 cán bộ này không còn giữ chỉ tiêu nào, nên hộp chuyển sang tháng 8.",
    );
  });

  it("người khác chia lại các tháng mà chỉ tiêu năm giữ nguyên: số em trả về đổi thì phải xem lại", async () => {
    const user = userEvent.setup();
    // Dồn 5 em từ tháng 9 về tháng 7: trả từ tháng 8 chỉ còn 20 em, từ tháng 10 vẫn 15 em.
    const board = changingBoard(
      onlyOfficer({ returnable: { 7: 30, 8: 20, 9: 15, 10: 15, 11: 10, 12: 5 } }),
    );
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { from_month: 8, returned: 20, kept: 20, unit_target: 120, allocated: 20, remaining: 100 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);

    const notice = await within(dialog).findByRole("alert");
    expect(notice).toHaveTextContent(
      "Phần trả về từ tháng 8 vừa được đổi từ 25 thành 20 em.",
    );
    expect(notice).not.toHaveTextContent("Chỉ tiêu của cán bộ này");
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    expect(confirm).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: "Tiếp tục với số mới" }));
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    await user.click(confirm);
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({
      from_month: 8,
      current_target: 40,
      expected_return: 20,
    });
  });

  it("tự chọn một tháng vừa có trên bảng: không báo nhầm là phần trả về vừa đổi", async () => {
    const user = userEvent.setup();
    const only8 = officerRow({ held_target: 5, returnable: { 8: 5 } });
    const now = officerRow({ held_target: 10, returnable: { 7: 10, 8: 5 } });
    const board = changingBoard(
      coverage({ units: [unitRow({ officers: [now] })] }),
      coverage({ units: [unitRow({ officers: [only8] })] }),
    );
    const calls = await open(
      {},
      {
        [COVERAGE]: board.answer,
        [RELEASE]: { from_month: 7, returned: 10, kept: 30, unit_target: 120, allocated: 30, remaining: 90 },
      },
    );
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);
    await pick(user, "Trả về từ tháng", "Tháng 7");
    expect(dialog).toHaveTextContent("Đơn vị nhận lại 10 em, cán bộ này còn 30 em cả năm.");
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({ from_month: 7, expected_return: 10 });
  });

  it("chỉ tiêu năm vừa đổi mà người dùng đổi tháng: vẫn phải xem lại chỉ tiêu năm", async () => {
    const user = userEvent.setup();
    const board = changingBoard(onlyOfficer({ annual_target: 60 }));
    const calls = await open({}, { [COVERAGE]: board.answer });
    await openFor(user, calls, "Cán bộ An", "Trả về đơn vị");
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    board.change();
    await reloadBehind(calls);
    await within(dialog).findByRole("alert");
    await pick(user, "Trả về từ tháng", "Tháng 10");
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Chỉ tiêu của cán bộ này vừa được đổi từ 40 thành 60 em.",
    );
    expect(within(dialog).getByRole("button", { name: "Trả về đơn vị" })).toBeDisabled();
  });

  it("cán bộ chỉ còn giữ tháng này thì hộp chọn sẵn tháng này, không phải tháng sau", async () => {
    const user = userEvent.setup();
    await open(onlyOfficer({ held_target: 5, returnable: { 7: 5 } }));
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("combobox", { name: "Trả về từ tháng" }));
    const months = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(months).toEqual(["Tháng 7"]);
  });

  it("trả hết rồi giao lại: hộp trả về không tự bật lên", async () => {
    const user = userEvent.setup();
    let state: "holding" | "released" | "again" = "holding";
    const rows = {
      holding: officerRow(),
      released: idleOfficer({ officer_id: 11, officer_name: "Cán bộ An" }),
      again: officerRow({ plan_id: 102 }),
    };
    await open(
      {},
      {
        [COVERAGE]: () => coverage({ units: [unitRow({ officers: [rows[state]] })] }),
        [RELEASE]: () => {
          state = "released";
          return { from_month: 7, returned: 40, kept: 0, unit_target: 120, allocated: 0, remaining: 120 };
        },
        [ALLOCATE]: () => {
          state = "again";
          return ALLOCATED;
        },
      },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Giao" }));
    await user.type(screen.getByLabelText("Chỉ tiêu cả năm (em)"), "30");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(within(rowOf("Cán bộ An")).getByText("40")).toBeInTheDocument());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("trả về ngay từ tháng đang mở cũng chọn được", async () => {
    const user = userEvent.setup();
    const calls = await open(
      {},
      { [RELEASE]: { from_month: 7, returned: 30, kept: 10, unit_target: 120, allocated: 10, remaining: 110 } },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    await pick(user, "Trả về từ tháng", "Tháng 7");
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Đơn vị nhận lại 30 em, cán bộ này còn 10 em cả năm.",
    );
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toMatchObject({
      from_month: 7,
      expected_return: 30,
    });
  });

  // ===========================================================================
  // Chia đều
  // ===========================================================================

  describe("chia đều", () => {
    const PEOPLE = [
      { officer_id: 11, officer_name: "Cán bộ An", current_target: 40 },
      { officer_id: 12, officer_name: "Cán bộ Bình", current_target: 0 },
      { officer_id: 13, officer_name: "Cán bộ Chi", current_target: 0 },
    ];

    /**
     * Máy chủ giả chia đều 41 em, trừ phần Bình vừa được người khác giao. Bỏ trống người
     * nhận thì chọn đúng như `suggest_even_shares`: ai chưa có chỉ tiêu.
     */
    function suggest({ query }: Call, givenToBinh = 0): AllocationSuggestion {
      const people = PEOPLE.map((person) =>
        person.officer_id === 12 ? { ...person, current_target: givenToBinh } : person,
      );
      const asked = query.getAll("officer_ids").map(Number);
      const chosen =
        asked.length > 0
          ? asked
          : people.filter((p) => p.current_target === 0).map((p) => p.officer_id);
      const pool = 41 - givenToBinh;
      const share = Math.floor(pool / chosen.length);
      let extra = pool - share * chosen.length;
      return {
        from_month: Number(query.get("from_month")),
        pool,
        remaining: 80 - givenToBinh,
        items: people.map((person) => {
          const isChosen = chosen.includes(person.officer_id);
          const add = isChosen ? share + (extra-- > 0 ? 1 : 0) : 0;
          return { ...person, chosen: isChosen, add, annual_target: person.current_target + add };
        }),
      };
    }

    const units = [
      unitRow({
        officers: [
          officerRow(),
          idleOfficer(),
          idleOfficer({ officer_id: 13, officer_name: "Cán bộ Chi" }),
        ],
      }),
    ];

    async function openSplit(routes: Parameters<typeof serve>[0] = {}) {
      const user = userEvent.setup();
      const calls = await open({ units }, { [SUGGEST]: suggest, [ALLOCATE]: ALLOCATED, ...routes });
      await user.click(screen.getByRole("button", { name: "Chia đều" }));
      const dialog = await screen.findByRole("dialog");
      await within(dialog).findByText(/Đem chia 41 em/);
      return { user, calls, dialog: within(dialog) };
    }

    const RECALCULATED =
      "Bảng dưới đây vừa được tính lại theo số mới nhất của đơn vị. Xem lại rồi lưu.";
    const cellsOf = (dialog: ReturnType<typeof within>, name: string) =>
      within(dialog.getByText(name).closest("tr")!)
        .getAllByRole("cell")
        .slice(2, 4)
        .map((cell) => cell.textContent);
    const targetOf = (name: string) => screen.getByLabelText(`Chỉ tiêu cả năm của ${name}`);

    it("hiện đang có, thêm, thành; lưu thì chỉ gửi người có số đổi", async () => {
      const { user, calls, dialog } = await openSplit();
      expect(cellsOf(dialog, "Cán bộ An")).toEqual(["40", "0"]);
      expect(cellsOf(dialog, "Cán bộ Bình")).toEqual(["0", "21"]);
      expect(targetOf("Cán bộ Bình")).toHaveValue(21);
      expect(targetOf("Cán bộ Chi")).toHaveValue(20);
      expect(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" })).not.toBeChecked();
      expect(targetOf("Cán bộ An")).toBeDisabled();

      await giveReason(user);
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toEqual({
        from_month: 7,
        items: [
          { officer_id: 12, annual_target: 21, current_target: 0 },
          { officer_id: 13, annual_target: 20, current_target: 0 },
        ],
        expected_pool: 41,
        expected_remaining: 80,
        reason: REASON,
      });
    });

    it("gợi ý đang được hỏi lại thì chưa lưu được, trả lời về mà số vẫn thế thì lưu được", async () => {
      let answered = Promise.resolve();
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: async (call: Call) => {
          await answered;
          return suggest(call);
        },
      });
      await giveReason(user);
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      let answer = () => {};
      answered = new Promise((resolve) => (answer = resolve));
      await reloadBehind(calls, SUGGEST);
      expect(save).toBeDisabled();
      answer();
      await waitFor(() => expect(save).toBeEnabled());
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("bảng chỉ tiêu đang được hỏi lại thì chưa lưu được: tháng đang mở có thể vừa đổi", async () => {
      let answered = Promise.resolve();
      const { user, calls, dialog } = await openSplit({
        [COVERAGE]: async () => {
          await answered;
          return coverage({ units });
        },
      });
      await giveReason(user);
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      let answer = () => {};
      answered = new Promise((resolve) => (answer = resolve));
      await reloadBehind(calls);
      expect(save).toBeDisabled();
      expect(dialog.getByText("Đang lấy số mới nhất của đơn vị…")).toBeInTheDocument();
      answer();
      await waitFor(() => expect(save).toBeEnabled());
      expect(dialog.queryByText("Đang lấy số mới nhất của đơn vị…")).not.toBeInTheDocument();
    });

    it("phần đem chia vừa đổi mà hộp chưa biết: máy chủ từ chối, xem bảng mới rồi lưu được", async () => {
      let pool = 41;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => ({ ...suggest(call), pool }),
        [ALLOCATE]: ({ body }: Call) =>
          (body as AllocateRequest).expected_pool === pool
            ? ALLOCATED
            : refuse(409, "KPI_ALLOCATION_STALE", "Phần đem chia vừa được đổi."),
      });
      await giveReason(user);
      pool = 20;
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(dialog.getByRole("alert")).toHaveTextContent(RECALCULATED));
      expect(dialog.getByText(/Đem chia 20 em/)).toBeInTheDocument();
      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(2));
      expect(callsTo(calls, ALLOCATE)[1].body).toMatchObject({ expected_pool: 20 });
    });

    it("phần đơn vị chưa giao vừa đổi mà phần đem chia y nguyên: cũng bị từ chối, xem lại rồi lưu", async () => {
      let remaining = 80;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => ({ ...suggest(call), remaining }),
        [ALLOCATE]: ({ body }: Call) =>
          (body as AllocateRequest).expected_remaining === remaining
            ? ALLOCATED
            : refuse(409, "KPI_ALLOCATION_STALE", "Phần đơn vị chưa giao vừa được đổi."),
      });
      await giveReason(user);
      remaining = 100;
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(dialog.getByRole("alert")).toHaveTextContent(RECALCULATED));
      expect(dialog.getByText(/còn 100 em chưa giao/)).toBeInTheDocument();
      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(2));
      expect(callsTo(calls, ALLOCATE)[1].body).toMatchObject({ expected_remaining: 100 });
    });

    it("bỏ chọn một người thì hỏi lại máy chủ, phần của người ấy dồn cho người còn lại", async () => {
      const { user, calls, dialog } = await openSplit();
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "30");
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(41));
      expect(targetOf("Cán bộ Chi")).toHaveValue(0);
      const last = callsTo(calls, SUGGEST).at(-1)!;
      expect(last.query.getAll("officer_ids")).toEqual(["12"]);

      await giveReason(user);
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      // Người không được em nào thì không gửi: máy chủ không tạo kế hoạch 0 em.
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [{ officer_id: 12, annual_target: 41, current_target: 0 }],
      });
    });

    it("sửa tay một người rồi lưu đúng số đã sửa", async () => {
      const { user, calls, dialog } = await openSplit();
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      expect(cellsOf(dialog, "Cán bộ Bình")).toEqual(["0", "50"]);
      expect(dialog.getByText(/Thêm tất cả 70 em. Sau khi lưu đơn vị còn 10 em/)).toBeInTheDocument();
      await giveReason(user);
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [
          { officer_id: 12, annual_target: 50 },
          { officer_id: 13, annual_target: 20 },
        ],
      });
    });

    it("chia quá phần đơn vị còn giao được: nói vượt, không gửi được", async () => {
      const { user, calls, dialog } = await openSplit();
      await giveReason(user);
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "61{Enter}");
      expect(
        dialog.getByText("Thêm tất cả 81 em, đơn vị chỉ còn giao được 80 em."),
      ).toBeInTheDocument();
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
      expect(callsTo(calls, ALLOCATE)).toHaveLength(0);

      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "60");
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled();
    });

    it("đang vướng phần còn giao được mà đơn vị vừa được nâng: kiểm tra lại, xem bảng mới rồi lưu đúng số đã gõ", async () => {
      let remaining = 80;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => ({ ...suggest(call), remaining }),
      });
      await giveReason(user);
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "90");
      const save = dialog.getByRole("button", { name: "Lưu" });
      expect(save).toBeDisabled();

      remaining = 260;
      await user.click(dialog.getByRole("button", { name: "Kiểm tra lại" }));
      await waitFor(() => expect(dialog.getByRole("alert")).toHaveTextContent(RECALCULATED));
      expect(targetOf("Cán bộ Bình")).toHaveValue(90);
      expect(save).toBeDisabled();
      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [
          { officer_id: 12, annual_target: 90 },
          { officer_id: 13, annual_target: 20 },
        ],
      });
    });

    it("đóng rồi mở lại ngay thì hỏi lại gợi ý, không hiện bảng cũ", async () => {
      let givenToBinh = 0;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => suggest(call, givenToBinh),
      });
      await user.click(dialog.getByRole("button", { name: "Huỷ" }));
      givenToBinh = 30;
      await user.click(screen.getByRole("button", { name: "Chia đều" }));
      expect(await screen.findByText(/Đem chia 11 em/)).toBeInTheDocument();
      expect(callsTo(calls, SUGGEST)).toHaveLength(2);
      // Bảng cũ mà hiện ra trước thì hộp đã báo là vừa được tính lại.
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("đơn vị đã giao vượt: chia lại giữa cán bộ với nhau được, thêm thì không", async () => {
      const { user, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => ({ ...suggest(call), remaining: -30 }),
      });
      await giveReason(user);
      // Gợi ý đang thêm 41 em.
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" }));
      await waitFor(() => expect(targetOf("Cán bộ An")).toBeEnabled());
      for (const [name, text] of [["An", "20"], ["Bình", "15"], ["Chi", "5"]]) {
        await user.clear(targetOf(`Cán bộ ${name}`));
        await user.type(targetOf(`Cán bộ ${name}`), text);
      }
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled();
    });

    it("người mình đã chọn vừa được giao ở nơi khác: giữ số sửa tay, xem số mới rồi mới lưu được", async () => {
      let given = 0;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => suggest(call, given),
      });
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(41));
      await giveReason(user);
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      given = 30;
      await reloadBehind(calls, SUGGEST);

      expect(await dialog.findByRole("alert")).toHaveTextContent(RECALCULATED);
      expect(cellsOf(dialog, "Cán bộ Bình")).toEqual(["30", "20"]);
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();

      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [{ officer_id: 12, annual_target: 50, current_target: 30 }],
      });
    });

    it("máy chọn sẵn mà một người vừa được giao ở nơi khác: người ấy hết được chọn thì số sửa tay cũng bỏ", async () => {
      let given = 0;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => suggest(call, given),
        [ALLOCATE]: ({ body }: Call) =>
          given > 0 && (body as AllocateRequest).items.some((item) => item.officer_id === 12)
            ? refuse(409, "KPI_ALLOCATION_STALE", "Chỉ tiêu của Cán bộ Bình vừa đổi.")
            : ALLOCATED,
      });
      await giveReason(user);
      for (const [name, text] of [["Bình", "50"], ["Chi", "10"]]) {
        await user.clear(targetOf(`Cán bộ ${name}`));
        await user.type(targetOf(`Cán bộ ${name}`), text);
      }
      given = 30;
      await user.click(dialog.getByRole("button", { name: "Lưu" }));

      await waitFor(() => expect(cellsOf(dialog, "Cán bộ Bình")).toEqual(["30", "0"]));
      expect(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Bình" })).not.toBeChecked();
      expect(targetOf("Cán bộ Bình")).toHaveValue(30);
      expect(targetOf("Cán bộ Chi")).toHaveValue(10);
      await user.click(await dialog.findByRole("button", { name: "Tiếp tục với số mới" }));
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(2));
      expect((callsTo(calls, ALLOCATE)[1].body as AllocateRequest).items).toEqual([
        { officer_id: 13, annual_target: 10, current_target: 0 },
      ]);
    });

    it("bảng mở từ tháng trước thì chia từ tháng đang mở, không hỏi mãi tháng đã đóng", async () => {
      const user = userEvent.setup();
      const board = changingBoard(coverage({ units, open_month: 8 }), coverage({ units }));
      const calls = await open(
        {},
        {
          [COVERAGE]: board.answer,
          [SUGGEST]: (call: Call) =>
            call.query.get("from_month") === "7"
              ? refuse(400, "KPI_MONTH_CLOSED", "Tháng 7 đã đóng sổ.")
              : suggest(call),
          [ALLOCATE]: ALLOCATED,
        },
      );
      board.change();
      await user.click(screen.getByRole("button", { name: "Chia đều" }));
      expect(await screen.findByText(/Đem chia 41 em/)).toBeInTheDocument();
      expect(screen.getByRole("combobox", { name: "Chia phần từ tháng" })).toHaveTextContent(
        "Tháng 8",
      );

      await giveReason(user);
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Tháng 7 đã qua, nên hộp chuyển sang tháng 8.",
      );
      expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
      await user.click(screen.getByRole("button", { name: "Tiếp tục với số mới" }));
      await user.click(screen.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({ from_month: 8 });
    });

    it("sang tháng mới lúc đang gõ: chia lại từ tháng mới, số đã gõ còn nguyên, xem rồi mới lưu được", async () => {
      const board = changingBoard(coverage({ units, open_month: 8 }), coverage({ units }));
      const { user, calls, dialog } = await openSplit({ [COVERAGE]: board.answer });
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      await giveReason(user);
      board.change();
      await reloadBehind(calls);

      await waitFor(() => expect(callsTo(calls, SUGGEST).at(-1)!.query.get("from_month")).toBe("8"));
      const notice = await dialog.findByRole("alert");
      expect(notice).toHaveTextContent("Tháng 7 đã qua, nên hộp chuyển sang tháng 8.");
      await waitFor(() => expect(notice).toHaveTextContent(RECALCULATED));
      expect(targetOf("Cán bộ Bình")).toHaveValue(50);
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled();
    });

    it("qua đầu tháng mà bảng chưa biết: Kiểm tra lại là sang tháng mới, số đã gõ còn nguyên", async () => {
      let open = 7;
      const { user, calls, dialog } = await openSplit({
        [COVERAGE]: () => coverage({ units, open_month: open }),
        [SUGGEST]: (call: Call) =>
          Number(call.query.get("from_month")) < open
            ? refuse(400, "KPI_MONTH_CLOSED", "Tháng 7 đã qua.")
            : suggest(call),
      });
      await giveReason(user);
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "90");
      open = 8;
      await user.click(dialog.getByRole("button", { name: "Kiểm tra lại" }));

      await waitFor(() =>
        expect(callsTo(calls, SUGGEST).at(-1)!.query.get("from_month")).toBe("8"),
      );
      expect(await dialog.findByText("Tháng 7 đã qua, nên hộp chuyển sang tháng 8.")).toBeInTheDocument();
      expect(await dialog.findByText(RECALCULATED)).toBeInTheDocument();
      expect(targetOf("Cán bộ Bình")).toHaveValue(90);
      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({ from_month: 8 });
    });

    it("sang trang khác rồi quay lại khi đã sang tháng mới: số đã gõ còn nguyên", async () => {
      const board = changingBoard(coverage({ units, open_month: 8 }), coverage({ units }));
      const { user, calls } = await openSplit({ [COVERAGE]: board.answer });
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      board.change();
      await leaveAndReturn(calls);

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Tháng 7 đã qua, nên hộp chuyển sang tháng 8.",
      );
      expect(targetOf("Cán bộ Bình")).toHaveValue(50);
    });

    it("tự đổi người, đổi tháng hay tải lại mà số vẫn thế thì không báo là có người vừa đổi", async () => {
      const { user, calls, dialog } = await openSplit();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(41));
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
      await pick(user, "Chia phần từ tháng", "Tháng 10");
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(21));
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
      await reloadBehind(calls, SUGGEST);
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("đổi tháng thì chia lại từ đầu, bỏ số sửa tay và danh sách đã chọn", async () => {
      const { user, calls, dialog } = await openSplit();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(41));
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      await pick(user, "Chia phần từ tháng", "Tháng 10");
      await waitFor(() => expect(callsTo(calls, SUGGEST)).toHaveLength(3));
      const last = callsTo(calls, SUGGEST)[2];
      expect(last.query.get("from_month")).toBe("10");
      expect(last.query.has("officer_ids")).toBe(false);
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(21));
      expect(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" })).toBeChecked();
    });

    it("không chọn ai thì vẫn còn danh sách để chọn lại, nhưng không lưu được", async () => {
      const { user, dialog } = await openSplit();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Bình" }));
      await waitFor(() => expect(targetOf("Cán bộ Chi")).toHaveValue(41));
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await giveReason(user);
      // Máy chủ trả danh sách mặc định, trong đó Bình và Chi được chọn sẵn: không theo.
      const notice = await dialog.findByRole("alert");
      expect(notice).toHaveTextContent("Chưa chọn cán bộ nào.");
      for (const name of ["Cán bộ An", "Cán bộ Bình", "Cán bộ Chi"]) {
        expect(dialog.getByRole("checkbox", { name: `Chọn ${name}` })).not.toBeChecked();
      }
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();

      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ Chi")).toHaveValue(41));
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
      await waitFor(() => expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled());
    });

    it("người duy nhất vừa hết nhận được, người khác vừa nhận được: bỏ chọn rồi chọn người mới ngay trong hộp", async () => {
      let swapped = false;
      const only = (): AllocationSuggestion => {
        const officer = swapped
          ? { officer_id: 14, officer_name: "Cán bộ Dung" }
          : { officer_id: 12, officer_name: "Cán bộ Bình" };
        return {
          from_month: 12,
          pool: 41,
          remaining: 80,
          items: [{ ...officer, chosen: true, current_target: 0, add: 41, annual_target: 41 }],
        };
      };
      const { user, calls, dialog } = await openSplit({
        [COVERAGE]: () => coverage({ units, open_month: 12 }),
        [SUGGEST]: (call: Call) =>
          swapped && call.query.getAll("officer_ids").includes("12")
            ? refuse(400, "KPI_OFFICER_NOT_ELIGIBLE", "Cán bộ Bình đã nghỉ.")
            : only(),
      });
      const binh = () => dialog.getByRole("checkbox", { name: "Chọn Cán bộ Bình" });
      await user.click(binh());
      await waitFor(() => expect(binh()).not.toBeChecked());
      await user.click(binh());
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(41));
      swapped = true;
      await reloadBehind(calls, SUGGEST);
      await dialog.findByText("Cán bộ Bình đã nghỉ.");

      await user.click(binh());
      await user.click(await dialog.findByRole("checkbox", { name: "Chọn Cán bộ Dung" }));
      await waitFor(() => expect(targetOf("Cán bộ Dung")).toHaveValue(41));
      await giveReason(user);
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [{ officer_id: 14, annual_target: 41, current_target: 0 }],
      });
    });

    it("bảng chỉ có một người, bỏ chọn người ấy: Kiểm tra lại thì thấy người vừa đủ điều kiện", async () => {
      const person = (officer_id: number, officer_name: string, add: number) => ({
        officer_id,
        officer_name,
        chosen: add > 0,
        current_target: 0,
        add,
        annual_target: add,
      });
      let joined = false;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call): AllocationSuggestion => ({
          from_month: 7,
          pool: 41,
          remaining: 80,
          items: call.query.getAll("officer_ids").includes("14")
            ? [person(12, "Cán bộ Bình", 0), person(14, "Cán bộ Dung", 41)]
            : joined
              ? [person(12, "Cán bộ Bình", 21), person(14, "Cán bộ Dung", 20)]
              : [person(12, "Cán bộ Bình", 41)],
        }),
      });
      await giveReason(user);
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Bình" }));
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
      expect(callsTo(calls, SUGGEST)).toHaveLength(1);

      joined = true;
      await user.click(dialog.getByRole("button", { name: "Kiểm tra lại" }));
      await user.click(await dialog.findByRole("checkbox", { name: "Chọn Cán bộ Dung" }));
      await waitFor(() => expect(targetOf("Cán bộ Dung")).toHaveValue(41));
      const save = dialog.getByRole("button", { name: "Lưu" });
      await waitFor(() => expect(save).toBeEnabled());
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [{ officer_id: 14, annual_target: 41, current_target: 0 }],
      });
    });

    it("đưa người đang có chỉ tiêu về 0 thì chặn: việc ấy là trả về đơn vị", async () => {
      const { user, dialog } = await openSplit();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" }));
      await waitFor(() => expect(targetOf("Cán bộ An")).toBeEnabled());
      await user.clear(targetOf("Cán bộ An"));
      await user.type(targetOf("Cán bộ An"), "0");
      await giveReason(user);
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
    });

    it("lưu xong, gợi ý còn đang tải lại: không báo nhầm là người khác vừa đổi", async () => {
      let saved = false;
      let wrongAlerts = 0;
      const { user, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => ({ ...suggest(call), remaining: saved ? 39 : 80 }),
        [COVERAGE]: async () => {
          if (saved) await delay(200);
          return coverage({ units });
        },
        [ALLOCATE]: () => {
          saved = true;
          return ALLOCATED;
        },
      });
      const box = screen.getByRole("dialog");
      const watch = new MutationObserver(() => {
        if (/Tiếp tục với số mới/.test(box.textContent ?? "")) wrongAlerts += 1;
      });
      watch.observe(box, { childList: true, subtree: true, characterData: true });
      await giveReason(user);
      await user.click(dialog.getByRole("button", { name: "Lưu" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      watch.disconnect();
      expect({ saved, wrongAlerts }).toEqual({ saved: true, wrongAlerts: 0 });
    });

    it("người mình đã chọn vừa hết nhận được chỉ tiêu: bỏ chọn ngay trong hộp, số đã gõ còn nguyên", async () => {
      const reason = "Cán bộ Chi đã chuyển sang đơn vị khác.";
      let moved = false;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) =>
          moved && call.query.getAll("officer_ids").includes("13")
            ? refuse(400, "KPI_OFFICER_NOT_ELIGIBLE", reason)
            : suggest(call),
      });
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" }));
      await waitFor(() => expect(targetOf("Cán bộ An")).toHaveValue(54));
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "25");
      await giveReason(user);
      moved = true;
      await reloadBehind(calls, SUGGEST);

      expect(await dialog.findByRole("alert")).toHaveTextContent(reason);
      const save = dialog.getByRole("button", { name: "Lưu" });
      expect(save).toBeDisabled();
      expect(targetOf("Cán bộ Bình")).toHaveValue(25);

      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await waitFor(() => expect(targetOf("Cán bộ An")).toHaveValue(61));
      expect(dialog.getByRole("alert")).toHaveTextContent(RECALCULATED);
      expect(targetOf("Cán bộ Bình")).toHaveValue(25);
      expect(save).toBeDisabled();

      await user.click(dialog.getByRole("button", { name: "Tiếp tục với số mới" }));
      await user.click(save);
      await waitFor(() => expect(callsTo(calls, ALLOCATE)).toHaveLength(1));
      expect(callsTo(calls, ALLOCATE)[0].body).toMatchObject({
        items: [
          { officer_id: 11, annual_target: 61, current_target: 40 },
          { officer_id: 12, annual_target: 25, current_target: 0 },
        ],
      });
    });

    it("đang gỡ người không nhận được mà bỏ chọn thêm người nữa: số đã gõ vẫn còn, vẫn phải xem lại", async () => {
      let moved = false;
      let answered = Promise.resolve();
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: async (call: Call) => {
          if (!moved) return suggest(call);
          await answered;
          return call.query.getAll("officer_ids").includes("13")
            ? refuse(400, "KPI_OFFICER_NOT_ELIGIBLE", "Cán bộ Chi đã nghỉ.")
            : suggest(call);
        },
      });
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" }));
      await waitFor(() => expect(targetOf("Cán bộ An")).toHaveValue(54));
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "25");
      moved = true;
      await reloadBehind(calls, SUGGEST);
      await dialog.findByText(/Cán bộ Chi đã nghỉ/);

      // Bỏ chọn người thứ hai trước khi có câu trả lời cho lần bỏ chọn thứ nhất.
      let answer = () => {};
      answered = new Promise((resolve) => (answer = resolve));
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ An" }));
      answer();
      expect(await dialog.findByRole("alert")).toHaveTextContent(RECALCULATED);
      expect(targetOf("Cán bộ Bình")).toHaveValue(25);
    });

    it("gỡ chỗ vướng bằng cách bỏ chọn hết rồi chọn lại: số đã gõ còn nguyên", async () => {
      let moved = false;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) =>
          moved && call.query.getAll("officer_ids").includes("13")
            ? refuse(400, "KPI_OFFICER_NOT_ELIGIBLE", "Cán bộ Chi đã nghỉ.")
            : suggest(call),
      });
      const pick = (name: string) => dialog.getByRole("checkbox", { name: `Chọn ${name}` });
      await user.click(pick("Cán bộ An"));
      await waitFor(() => expect(targetOf("Cán bộ An")).toHaveValue(54));
      await user.click(pick("Cán bộ An"));
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(21));
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "25");
      moved = true;
      await reloadBehind(calls, SUGGEST);
      await dialog.findByText("Cán bộ Chi đã nghỉ.");

      await user.click(pick("Cán bộ Bình"));
      await user.click(pick("Cán bộ Chi"));
      await waitFor(() => expect(dialog.queryByText("Cán bộ Chi đã nghỉ.")).not.toBeInTheDocument());
      await user.click(pick("Cán bộ Bình"));
      await waitFor(() => expect(cellsOf(dialog, "Cán bộ Bình")).toEqual(["0", "25"]));
      expect(targetOf("Cán bộ Bình")).toHaveValue(25);
    });

    it("chưa ai nhận được chỉ tiêu: có người rồi thì kiểm tra lại ngay trong hộp", async () => {
      let empty = false;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) => (empty ? { ...suggest(call), items: [] } : suggest(call)),
      });
      await giveReason(user);
      empty = true;
      await reloadBehind(calls, SUGGEST);
      await dialog.findByText("Đơn vị chưa có cán bộ nào nhận được chỉ tiêu.");
      empty = false;
      await user.click(dialog.getByRole("button", { name: "Kiểm tra lại" }));
      expect(await dialog.findByText(/Đem chia 41 em/)).toBeInTheDocument();
      expect(dialog.getByLabelText("Lý do")).toHaveValue(REASON);
    });

    it("bảng gợi ý tải lại bị hỏng: chưa lưu được, kiểm tra lại ngay trong hộp là lưu được", async () => {
      let broken = false;
      const { user, calls, dialog } = await openSplit({
        [SUGGEST]: (call: Call) =>
          broken ? refuse(400, "KPI_NO_MONTH_LEFT", "Đơn vị không còn tháng nào để chia.") : suggest(call),
      });
      await giveReason(user);
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled();
      broken = true;
      await reloadBehind(calls, SUGGEST);
      expect(await dialog.findByText(/Đơn vị không còn tháng nào để chia\./)).toBeInTheDocument();
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();

      broken = false;
      await user.click(dialog.getByRole("button", { name: "Kiểm tra lại" }));
      await waitFor(() => expect(dialog.getByRole("button", { name: "Lưu" })).toBeEnabled());
      // Số vẫn như lần trước nên không có gì phải xem lại.
      expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("máy chủ không chia được thì hiện lý do trong hộp, kiểm tra lại được", async () => {
      const user = userEvent.setup();
      let refusing = true;
      let answered = Promise.resolve();
      await open(
        { units },
        {
          [SUGGEST]: async (call: Call) => {
            await answered;
            return refusing
              ? refuse(400, "KPI_NO_MONTH_LEFT", "Đơn vị không còn tháng nào để chia.")
              : suggest(call);
          },
        },
      );
      await user.click(screen.getByRole("button", { name: "Chia đều" }));
      expect(await screen.findByText("Đơn vị không còn tháng nào để chia.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();

      refusing = false;
      let answer = () => {};
      answered = new Promise((resolve) => (answer = resolve));
      await user.click(screen.getByRole("button", { name: "Kiểm tra lại" }));
      // Chưa có trả lời thì lý do vẫn còn đó.
      expect(await screen.findByRole("button", { name: "Đang kiểm tra…" })).toBeDisabled();
      expect(screen.getByText("Đơn vị không còn tháng nào để chia.")).toBeInTheDocument();
      answer();
      expect(await screen.findByText(/Đem chia 41 em/)).toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });
});
