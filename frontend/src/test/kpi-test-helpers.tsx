/**
 * Dữ liệu bịa, máy chủ giả và thao tác chung cho các ca về chỉ tiêu.
 *
 * Các ca dựng màn hình thật với hook thật, chỉ giả máy chủ: thứ được khoá là đường gọi và
 * dữ liệu gửi lên, đúng chỗ giao diện và máy chủ dễ lệch nhau.
 */
import { screen } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { http, HttpResponse, type JsonBodyType } from "msw";

import { server } from "@/test/mocks/server";
import type {
  KpiPlan,
  KpiPlanMonth,
  KpiPlanPreviewResponse,
} from "@/types/kpi-planning.types";
import type {
  CoverageReport,
  OfficerCoverage,
  UnitCoverage,
} from "@/types/kpi-setup.types";

// jsdom thiếu ba hàm này, ô chọn của Radix gọi tới. Hàm thường: `mockReset` không xoá.
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.releasePointerCapture ??= () => undefined;
Element.prototype.scrollIntoView ??= () => undefined;

const API = "http://localhost:8000";

export const COVERAGE = "GET /api/admin/kpi-setup/coverage";
export const PREVIEW = "POST /api/admin/kpi-planning/plans/preview";

// =============================================================================
// MÁY CHỦ GIẢ
// =============================================================================

export interface Call {
  route: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

type Answer = JsonBodyType | Response;
type Reply = JsonBodyType | ((call: Call) => Answer | Promise<Answer>);

/** `{"POST /đường/:id": câu trả lời}`. Trả về danh sách lời gọi, dài thêm theo thời gian. */
export function serve(routes: Record<string, Reply>): Call[] {
  const calls: Call[] = [];
  server.use(
    ...Object.entries(routes).map(([route, reply]) => {
      const [method, path] = route.split(" ");
      const verb = method.toLowerCase() as "get" | "post" | "put" | "delete";
      return http[verb](`${API}${path}`, async ({ request }) => {
        const url = new URL(request.url);
        const text = await request.text();
        const call: Call = {
          route,
          path: url.pathname,
          query: url.searchParams,
          body: text ? JSON.parse(text) : undefined,
        };
        calls.push(call);
        const result = typeof reply === "function" ? await reply(call) : reply;
        return result instanceof Response ? result : HttpResponse.json(result);
      });
    }),
  );
  return calls;
}

/** Câu từ chối đúng dạng máy chủ trả. */
export const refuse = (status: number, error_code: string, detail: string) =>
  HttpResponse.json({ detail, error_code }, { status });

export const callsTo = (calls: Call[], route: string) =>
  calls.filter((call) => call.route === route);

// =============================================================================
// THAO TÁC
// =============================================================================

/** Chọn một mục trong ô chọn của Radix. */
export async function pick(user: UserEvent, label: string, option: string) {
  await user.click(screen.getByRole("combobox", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
}

/** Xoá trắng rồi gõ lại một ô. */
export async function retype(user: UserEvent, label: string | RegExp, text: string) {
  const field = screen.getByLabelText(label);
  await user.clear(field);
  await user.type(field, text);
}

export const REASON = "Theo họp giao ban";

export const giveReason = (user: UserEvent) =>
  user.type(screen.getByLabelText("Lý do"), REASON);

// =============================================================================
// DỮ LIỆU BỊA
// =============================================================================

export const YEAR = new Date().getFullYear();

/** Trả về từ tháng nào thì đơn vị nhận lại bao nhiêu em, khi mỗi tháng từ `open` giữ `each`. */
export const returnableBy = (open: number, each: number): Record<number, number> =>
  Object.fromEntries(
    Array.from({ length: 13 - open }, (_, i) => [open + i, (13 - open - i) * each]),
  );

export const officerRow = (over: Partial<OfficerCoverage> = {}): OfficerCoverage => ({
  officer_id: 11,
  officer_name: "Cán bộ An",
  standing: "active",
  plan_id: 101,
  annual_target: 40,
  held_target: 30,
  is_holding: true,
  returnable: returnableBy(7, 5),
  achieved_ytd: 4,
  progress_pct: 10,
  ...over,
});

/** Cán bộ chưa được giao em nào. */
export const idleOfficer = (over: Partial<OfficerCoverage> = {}) =>
  officerRow({
    officer_id: 12,
    officer_name: "Cán bộ Bình",
    plan_id: null,
    annual_target: null,
    held_target: 0,
    is_holding: false,
    returnable: {},
    achieved_ytd: 0,
    progress_pct: 0,
    ...over,
  });

export const unitRow = (over: Partial<UnitCoverage> = {}): UnitCoverage => ({
  unit_id: 1,
  unit_name: "Đơn vị Một",
  is_distributing: true,
  plan_id: 100,
  annual_target: 120,
  allocated_target: 40,
  remaining_target: 80,
  held_beyond_unit: 0,
  officers: [officerRow(), idleOfficer()],
  ...over,
});

export const coverage = (over: Partial<CoverageReport> = {}): CoverageReport => ({
  fiscal_year: YEAR,
  open_month: 7,
  default_release_month: 8,
  can_allocate: true,
  holiday_status: { total_holidays: 11, is_complete: true },
  units: [unitRow()],
  warnings: [],
  summary: {
    total_units: 1,
    units_with_plan: 1,
    total_officers: 2,
    officers_with_target: 1,
    total_annual_target: 120,
    total_allocated: 40,
    total_achieved_ytd: 4,
    progress_pct: 3.3,
  },
  ...over,
});

export const planMonth = (
  month: number,
  over: Partial<KpiPlanMonth> = {},
): KpiPlanMonth => ({
  id: 1000 + month,
  month,
  enrollment_target: 10,
  working_days: 22,
  weight: 0.0833,
  k_factor: 1,
  lead_forecast: 60,
  close_forecast: 30,
  consultations_daily: 12,
  conversion_rate: 16.7,
  win_rate: 33.3,
  consultation_effectiveness: 25,
  overridden_fields: {},
  override_reason: null,
  overridden_by: null,
  overridden_at: null,
  actual_enrollments: null,
  actual_consultations_avg: null,
  actual_conversion_rate: null,
  actual_win_rate: null,
  actual_consultation_effectiveness: null,
  actual_sla_compliance_rate: null,
  ...over,
});

export const unitPlan = (over: Partial<KpiPlan> = {}): KpiPlan => ({
  id: 100,
  unit_id: 1,
  officer_id: null,
  fiscal_year: YEAR,
  annual_enrollment_target: 120,
  sla_target: 80,
  response_time_target: 2,
  seasonal_weights: null,
  is_active: true,
  created_by: 1,
  created_at: `${YEAR}-01-02T01:00:00Z`,
  updated_at: `${YEAR}-01-02T01:00:00Z`,
  months: Array.from({ length: 12 }, (_, i) => planMonth(i + 1)),
  ...over,
});

export const previewOf = (
  annualTarget: number,
  over: Partial<KpiPlanPreviewResponse> = {},
): KpiPlanPreviewResponse => ({
  annual_enrollment_target: annualTarget,
  current_annual_target: null,
  allocated: 0,
  from_month: 1,
  months: Array.from({ length: 12 }, (_, i) => ({
    month: i + 1,
    current_target: null,
    enrollment_target: Math.round(annualTarget / 12),
    working_days: 22,
    weight: 0.0833,
    consultations_daily: 12,
    conversion_rate: 16.7,
    win_rate: 33.3,
    consultation_effectiveness: 25,
  })),
  holiday_warning: null,
  ...over,
});
