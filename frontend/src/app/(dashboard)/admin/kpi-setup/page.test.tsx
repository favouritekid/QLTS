// @vitest-environment jsdom
/** Bảng chỉ tiêu: nơi duy nhất để giao, sửa, chia đều và trả về đơn vị. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay } from "msw";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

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

const ALLOCATED = { changed: 1, unit_target: 120, allocated: 70, remaining: 50 };

async function open(
  report: Partial<CoverageReport> = {},
  routes: Parameters<typeof serve>[0] = {},
) {
  const calls = serve({ [COVERAGE]: coverage(report), ...routes });
  await renderAt(PATH, <KpiSetupPage />);
  await screen.findByRole("heading", { name: "Đơn vị và chỉ tiêu" });
  return calls;
}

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
    await open({
      units: [
        unitRow({
          annual_target: 50,
          allocated_target: 80,
          remaining_target: -30,
          held_beyond_unit: 12,
        }),
      ],
    });
    expect(screen.getByText("Đơn vị giao vượt 30 em")).toBeInTheDocument();
    expect(screen.queryByText(/-30/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Tổng cả năm không vượt/)).not.toBeInTheDocument();

    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await retype(user, "Chỉ tiêu cả năm (em)", "25");
    expect(screen.getByText(/Sau khi lưu đơn vị giao vượt 15 em/)).toBeInTheDocument();
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).not.toHaveAttribute("aria-invalid");
    await retype(user, "Chỉ tiêu cả năm (em)", "41");
    expect(
      screen.getByText("Đơn vị chỉ còn giao được 40 em cho cán bộ này."),
    ).toBeInTheDocument();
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
    await user.click(within(rowOf("Cán bộ Bình")).getByRole("button", { name: "Giao" }));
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
    await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(2));
  });

  it("sửa: hiện số đang giữ, đổi được tháng áp dụng, gửi kèm số cũ để máy chủ đối chiếu", async () => {
    const user = userEvent.setup();
    const calls = await open({}, { [ALLOCATE]: ALLOCATED });
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Đang có 40 em cả năm, trong đó còn giữ 30 em từ tháng 7.",
    );
    await giveReason(user);
    // Chưa đổi gì thì không có gì để lưu.
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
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

  it("tháng đã qua không có trong danh sách chọn", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(within(rowOf("Cán bộ Bình")).getByRole("button", { name: "Giao" }));
    await user.click(screen.getByRole("combobox", { name: "Áp dụng từ tháng" }));
    const months = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(months).toEqual(["Tháng 7", "Tháng 8", "Tháng 9", "Tháng 10", "Tháng 11", "Tháng 12"]);
  });

  it("quá phần đơn vị còn giao được thì báo ngay còn bao nhiêu", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    // Còn 80 em chưa giao, cộng 40 em người này đang có.
    await retype(user, "Chỉ tiêu cả năm (em)", "121");
    expect(
      screen.getByText("Đơn vị chỉ còn giao được 120 em cho cán bộ này."),
    ).toBeInTheDocument();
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

  it("người khác vừa đổi số: hiện lý do, giữ hộp với số mới, lưu lần nữa thì được", async () => {
    const user = userEvent.setup();
    const reason = "Chỉ tiêu của Cán bộ An vừa đổi thành 45. Xem lại rồi lưu.";
    let loads = 0;
    const changedByOther = coverage({
      units: [
        unitRow({
          allocated_target: 45,
          remaining_target: 75,
          officers: [officerRow({ annual_target: 45, held_target: 35 })],
        }),
      ],
    });
    const calls = await open(
      {},
      {
        [COVERAGE]: () => (loads++ === 0 ? coverage() : changedByOther),
        [ALLOCATE]: ({ body }) =>
          (body as AllocateRequest).items[0].current_target === 45
            ? ALLOCATED
            : refuse(409, "KPI_ALLOCATION_STALE", reason),
      },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Sửa" }));
    await retype(user, "Chỉ tiêu cả năm (em)", "55");
    await giveReason(user);
    await user.click(screen.getByRole("button", { name: "Lưu" }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason));
    expect(screen.getByLabelText("Chỉ tiêu cả năm (em)")).toHaveValue(55);
    await waitFor(() => expect(callsTo(calls, COVERAGE)).toHaveLength(2));
    expect(await screen.findByText(/Đang có 45 em cả năm/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(
      callsTo(calls, ALLOCATE).map((call) => (call.body as AllocateRequest).items),
    ).toEqual([
      [{ officer_id: 11, annual_target: 55, current_target: 40 }],
      [{ officer_id: 11, annual_target: 55, current_target: 45 }],
    ]);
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
    expect(within(dialog).getByRole("combobox", { name: "Trả về từ tháng" })).toHaveTextContent(
      "Tháng 8",
    );
    await giveReason(user);
    await user.click(within(dialog).getByRole("button", { name: "Trả về đơn vị" }));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Đã trả 25 em về đơn vị từ tháng 8"));
    expect(callsTo(calls, RELEASE).map((call) => [call.path, call.body])).toEqual([
      ["/api/admin/kpi-planning/plans/101/release", { from_month: 8, reason: REASON }],
    ]);
  });

  it("trả về các tháng 0 em: nói đã ngừng giao, không nói đã trả 0 em", async () => {
    const user = userEvent.setup();
    await open(
      { units: [unitRow({ officers: [officerRow({ held_target: 0 })] })] },
      { [RELEASE]: { from_month: 8, returned: 0, kept: 40, unit_target: 120, allocated: 40, remaining: 80 } },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Đã ngừng giao từ tháng 8, chỉ tiêu năm giữ nguyên 40 em",
      ),
    );
  });

  it("người khác vừa trả về trước: hộp nói không còn giữ gì, không gửi lại được", async () => {
    const user = userEvent.setup();
    const reason = "Cán bộ không còn tháng nào được giao từ tháng 8 trở đi.";
    let loads = 0;
    const releasedByOther = coverage({
      units: [
        unitRow({
          allocated_target: 10,
          remaining_target: 110,
          officers: [officerRow({ annual_target: 10, held_target: 0, is_holding: false })],
        }),
      ],
    });
    await open(
      {},
      {
        [COVERAGE]: () => (loads++ === 0 ? coverage() : releasedByOther),
        [RELEASE]: () => refuse(400, "KPI_NOTHING_TO_RELEASE", reason),
      },
    );
    await user.click(within(rowOf("Cán bộ An")).getByRole("button", { name: "Trả về đơn vị" }));
    await giveReason(user);
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Đang giữ 30 em từ tháng 7.");
    const confirm = within(dialog).getByRole("button", { name: "Trả về đơn vị" });
    await user.click(confirm);

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason));
    await waitFor(() =>
      expect(dialog).toHaveTextContent("Cán bộ này không còn giữ chỉ tiêu nào từ tháng 7."),
    );
    expect(dialog).not.toHaveTextContent("vẫn đang giao");
    expect(confirm).toBeDisabled();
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
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Trả về đơn vị" }));
    await waitFor(() => expect(callsTo(calls, RELEASE)).toHaveLength(1));
    expect(callsTo(calls, RELEASE)[0].body).toEqual({ from_month: 7, reason: REASON });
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

    /** Máy chủ giả chia đều 41 em; bỏ trống người nhận thì chọn người chưa được giao. */
    function suggest({ query }: Call): AllocationSuggestion {
      const asked = query.getAll("officer_ids").map(Number);
      const chosen = asked.length > 0 ? asked : [12, 13];
      const share = Math.floor(41 / chosen.length);
      let extra = 41 - share * chosen.length;
      return {
        from_month: Number(query.get("from_month")),
        pool: 41,
        remaining: 80,
        items: PEOPLE.map((person) => {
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
        reason: REASON,
      });
    });

    it("bỏ chọn một người thì hỏi lại máy chủ, phần của người ấy dồn cho người còn lại", async () => {
      const { user, calls, dialog } = await openSplit();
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

    it("đổi tháng thì chia lại từ đầu, bỏ số sửa tay và danh sách đã chọn", async () => {
      const { user, calls } = await openSplit();
      await user.clear(targetOf("Cán bộ Bình"));
      await user.type(targetOf("Cán bộ Bình"), "50");
      await pick(user, "Chia phần từ tháng", "Tháng 10");
      await waitFor(() => expect(callsTo(calls, SUGGEST)).toHaveLength(2));
      const last = callsTo(calls, SUGGEST)[1];
      expect(last.query.get("from_month")).toBe("10");
      expect(last.query.has("officer_ids")).toBe(false);
      await waitFor(() => expect(targetOf("Cán bộ Bình")).toHaveValue(21));
    });

    it("không chọn ai thì không hỏi máy chủ và không lưu được", async () => {
      const { user, calls, dialog } = await openSplit();
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Bình" }));
      await waitFor(() => expect(targetOf("Cán bộ Chi")).toHaveValue(41));
      await user.click(dialog.getByRole("checkbox", { name: "Chọn Cán bộ Chi" }));
      await giveReason(user);
      expect(dialog.getByRole("button", { name: "Lưu" })).toBeDisabled();
      expect(callsTo(calls, SUGGEST)).toHaveLength(2);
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

    it("máy chủ không chia được thì hiện lý do trong hộp", async () => {
      const user = userEvent.setup();
      await open(
        { units },
        { [SUGGEST]: () => refuse(400, "KPI_NO_MONTH_LEFT", "Đơn vị không còn tháng nào để chia.") },
      );
      await user.click(screen.getByRole("button", { name: "Chia đều" }));
      expect(await screen.findByText("Đơn vị không còn tháng nào để chia.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    });
  });
});
