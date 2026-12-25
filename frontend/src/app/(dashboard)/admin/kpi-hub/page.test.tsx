// @vitest-environment jsdom
/** Trang Tổng quan: số đếm lấy từ kế hoạch và định mức thật, không còn số "đồng bộ". */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LOCAL_FALLBACK } from "@/lib/hooks/use-kpi-catalog";
import {
  COVERAGE,
  coverage,
  idleOfficer,
  officerRow,
  serve,
  unitRow,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache as render } from "@/test/utils/test-utils";
import type { CoverageReport, KpiConfigItem } from "@/types/kpi-setup.types";
import KpiHubPage from "./page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const CONFIGS = "GET /api/admin/kpi-config/configs";

let nextId = 1;
const norm = (over: Partial<KpiConfigItem>): KpiConfigItem => ({
  id: nextId++,
  kpi_code: "win_rate",
  target_value: 40,
  period_type: "monthly",
  unit_id: null,
  officer_id: null,
  is_active: true,
  created_at: "2026-01-02T01:00:00Z",
  updated_at: "2026-01-02T01:00:00Z",
  ...over,
});

const label = (code: string) =>
  LOCAL_FALLBACK.find((metric) => metric.code === code)!.display_aliases.config;

async function open(report: Partial<CoverageReport> = {}, configs: KpiConfigItem[] = []) {
  serve({
    [COVERAGE]: coverage(report),
    [CONFIGS]: configs,
    "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
  });
  render(<KpiHubPage />);
  await screen.findByRole("heading", { name: "Đơn vị và chỉ tiêu" });
}

/** Chữ trong sáu ô của một chỉ số: tên, chu kỳ, mặc định, toàn trường, đơn vị, cán bộ. */
const metricRow = (code: string) =>
  within(screen.getByRole("cell", { name: label(code) }).closest("tr")!)
    .getAllByRole("cell")
    .map((cell) => cell.textContent);

describe("Tổng quan KPI", () => {
  beforeEach(() => vi.clearAllMocks());

  it("chỉ tiêu nhập học đếm theo kế hoạch, không có số mặc định hay số toàn trường", async () => {
    await open(
      {
        summary: {
          ...coverage().summary,
          total_units: 4,
          units_with_plan: 3,
          total_officers: 9,
          officers_with_target: 5,
        },
      },
      // Hàng định mức nhập học còn sót từ trước không được tính vào đâu.
      [norm({ kpi_code: "enrollments_monthly", target_value: 7 })],
    );
    for (const code of ["enrollments_monthly", "enrollments_annual"]) {
      expect(metricRow(code).slice(2)).toEqual(["—", "Theo kế hoạch", "3/4", "5/9"]);
    }
  });

  it("định mức: đếm mỗi đơn vị, mỗi cán bộ một lần, chỉ trong phân phối ngành và đang làm", async () => {
    await open(
      {
        units: [
          unitRow({
            officers: [
              officerRow(),
              idleOfficer(),
              officerRow({ officer_id: 13, officer_name: "Cán bộ Chi", standing: "locked" }),
            ],
          }),
          unitRow({
            unit_id: 9,
            unit_name: "Tổ Hành chính",
            is_distributing: false,
            officers: [idleOfficer({ officer_id: 91, officer_name: "Cán bộ Khoa" })],
          }),
        ],
      },
      [
        norm({ target_value: 40 }),
        norm({ unit_id: 1 }),
        norm({ unit_id: 1 }),
        norm({ unit_id: 9 }),
        norm({ unit_id: 1, officer_id: 11 }),
        norm({ unit_id: 1, officer_id: 13 }),
        norm({ unit_id: 9, officer_id: 91 }),
      ],
    );
    await waitFor(() => expect(metricRow("win_rate")[3]).toBe("40%"));
    expect(metricRow("win_rate").slice(2)).toEqual(["33%", "40%", "1/1", "1/2"]);
    expect(metricRow("consultations_daily").slice(2)).toEqual(["10", "Mặc định", "0/1", "0/2"]);
  });

  it("số tổng là chỉ tiêu, đã giao, đã nhập học, tiến độ", async () => {
    await open({
      summary: {
        ...coverage().summary,
        total_annual_target: 1200,
        total_allocated: 823,
        total_achieved_ytd: 60,
        progress_pct: 5,
      },
    });
    // Bảng cán bộ cũng có cột "Tiến độ": chỉ lấy tiêu đề của thẻ số tổng.
    const card = (title: string) =>
      screen.getByText(title, { selector: "p" }).parentElement!;
    expect(card("Tổng chỉ tiêu")).toHaveTextContent("1.200");
    expect(card("Đã giao cho cán bộ")).toHaveTextContent("823");
    expect(card("Đã nhập học")).toHaveTextContent("60");
    expect(card("Tiến độ")).toHaveTextContent("5%");
    expect(screen.queryByText(/đồng bộ/i)).not.toBeInTheDocument();
  });

  const MISSING_PLAN = {
    units: [
      unitRow({
        plan_id: null,
        annual_target: null,
        allocated_target: 0,
        remaining_target: null,
        officers: [],
      }),
    ],
    warnings: [
      {
        reason_code: "missing_unit_plan",
        action_hint: "create_plan",
        section: 1,
        detail: "Đơn vị Một chưa lập kế hoạch năm.",
        entity_id: 1,
      },
    ],
  };
  const warningBox = () =>
    within(screen.getByText("Đơn vị Một chưa lập kế hoạch năm.").parentElement!);

  it("quản trị lập kế hoạch ngay từ cảnh báo, đúng đơn vị", async () => {
    const user = userEvent.setup();
    await open(MISSING_PLAN);
    await user.click(warningBox().getByRole("button", { name: "Lập kế hoạch" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Đơn vị Một");
  });

  it("Quản lý thấy cùng cảnh báo nhưng chỉ có lối xem", async () => {
    await open({ ...MISSING_PLAN, can_allocate: false });
    expect(warningBox().getByRole("button", { name: "Xem đơn vị" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lập kế hoạch" })).not.toBeInTheDocument();
  });
});
