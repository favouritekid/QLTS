// src/components/officer/dashboard/KpiSummaryBanner.test.tsx
// @vitest-environment jsdom
/**
 * Tests for KpiSummaryBanner — actionable KPI summary near dashboard top.
 *
 * Validates:
 * - Không nhắc tiến độ nhập học năm hay tháng: hai thẻ bên dưới đã hiện, và "cần tăng tốc"
 *   chưa có cách tính được duyệt
 * - Today's consultation — only shown when met (not-met is already on KPI card)
 * - Comparable KPIs below target (win_rate, sla_compliance_rate)
 * - Non-comparable metrics never mentioned
 * - Attention items prioritized over good items
 * - Max 4 items cap
 * - Empty state: returns null when no items
 */
import { render, screen } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";

// ---------------------------------------------------------------------------
// Mocks
// ---------------------------------------------------------------------------

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/lib/utils", () => ({
  cn: (...args: any[]) => args.filter(Boolean).join(" "),
}));

vi.mock("lucide-react", () => ({
  CheckCircle2: () => <span data-testid="icon-good" />,
  AlertTriangle: () => <span data-testid="icon-attention" />,
  Info: () => <span data-testid="icon-neutral" />,
}));

// Mock DashboardDateContext
const mockUseDashboardDate = vi.fn();
vi.mock("@/contexts/DashboardDateContext", () => ({
  useDashboardDate: () => mockUseDashboardDate(),
  formatDateForAPI: (d: Date) => {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${dd}`;
  },
}));

// Mock useKpiCatalog
const mockCanShowTarget = vi.fn();
vi.mock("@/lib/hooks/use-kpi-catalog", () => ({
  useKpiCatalog: () => ({ canShowTarget: mockCanShowTarget }),
}));

import { KpiSummaryBanner } from "./KpiSummaryBanner";
import type { KPIStats } from "@/hooks/useDashboardStats";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeKpis(overrides: Record<string, any> = {}): KPIStats {
  return {
    consultations_today: 5,
    consultations_target: 10,
    consultations_trend: { value: 0, direction: "neutral", comparison: "" },
    active_leads: 12,
    active_leads_trend: { value: 0, direction: "neutral", comparison: "" },
    win_rate: 40,
    new_lead_conversion_rate: 20,
    avg_response_time: 2,
    avg_response_time_trend: { value: 0, direction: "neutral", comparison: "" },
    sla_compliance_rate: 85,
    consultation_effectiveness: 55,
    win_rate_target: 33,
    sla_compliance_rate_target: 80,
    new_lead_conversion_rate_target: null,
    consultation_effectiveness_target: null,
    ...overrides,
  };
}

/** Set up date mocks so today IS within the dashboard range */
function setTodayInRange() {
  const today = new Date();
  const weekAgo = new Date(today);
  weekAgo.setDate(weekAgo.getDate() - 6);
  mockUseDashboardDate.mockReturnValue({
    dateRange: { from: weekAgo, to: today },
    preset: "7d",
    startDate: "2026-03-07",
    endDate: "2026-03-13",
  });
}

/** Set up date mocks so today is NOT within the dashboard range */
function setTodayOutOfRange() {
  const pastEnd = new Date();
  pastEnd.setDate(pastEnd.getDate() - 10);
  const pastStart = new Date(pastEnd);
  pastStart.setDate(pastStart.getDate() - 6);
  mockUseDashboardDate.mockReturnValue({
    dateRange: { from: pastStart, to: pastEnd },
    preset: "custom",
    startDate: "2026-03-01",
    endDate: "2026-03-03",
  });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("KpiSummaryBanner", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setTodayInRange();
    mockCanShowTarget.mockReturnValue(true);
  });

  it("renders null when no data produces summary items", () => {
    mockUseDashboardDate.mockReturnValue({ dateRange: null, preset: "7d" });
    const { container } = render(
      <KpiSummaryBanner kpis={makeKpis({ consultations_target: 0 })} />
    );
    expect(container.firstChild).toBeNull();
  });

  // === Nhập học ===

  it("không nhắc nhập học, dù dữ liệu chỉ số có chỉ tiêu nhập học tháng", () => {
    render(
      <KpiSummaryBanner
        kpis={makeKpis({
          consultations_today: 10,
          enrollments_monthly: 1,
          enrollments_monthly_target: 7,
        })}
      />
    );
    // Mốc dương: băng có vẽ, nên "không thấy nhập học" không phải vì băng trống.
    expect(screen.getByText(/đạt mục tiêu/)).toBeTruthy();
    expect(screen.queryByText(/nhập học/i)).toBeNull();
  });

  // === Today's consultations ===

  it("does not show today consultations when not yet met (already on KPI card)", () => {
    // 5/10 not met → skipped
    const { container } = render(
      <KpiSummaryBanner kpis={makeKpis({ consultations_target: 10 })} />
    );
    expect(screen.queryByText(/Tư vấn hôm nay: 5\/10/)).toBeNull();
  });

  it("does not show today consultations when today is out of range", () => {
    setTodayOutOfRange();
    render(<KpiSummaryBanner kpis={makeKpis({ consultations_today: 10 })} />);
    expect(screen.queryByText(/Tư vấn hôm nay/)).toBeNull();
  });

  it("mục tiêu tư vấn của đội là số lẻ: viết theo cách tiếng Việt", () => {
    render(<KpiSummaryBanner kpis={makeKpis({ consultations_today: 40, consultations_target: 37.5 })} />);
    expect(screen.getByText(/Tư vấn hôm nay: 40\/37,5/)).toBeTruthy();
  });

  it("chưa đặt mục tiêu tư vấn thì không khen đạt", () => {
    render(<KpiSummaryBanner kpis={makeKpis({ consultations_today: 10, consultations_target: 0, win_rate: 20 })} />);
    expect(screen.getByText(/dưới mục tiêu/)).toBeTruthy();
    expect(screen.queryByText(/Tư vấn hôm nay/)).toBeNull();
  });

  it("shows met text when consultations meet target", () => {
    render(<KpiSummaryBanner kpis={makeKpis({ consultations_today: 10 })} />);
    expect(screen.getByText(/đạt mục tiêu/)).toBeTruthy();
  });

  // === Comparable KPIs below target ===

  it("shows attention when win_rate is below target", () => {
    render(<KpiSummaryBanner kpis={makeKpis({ win_rate: 25, win_rate_target: 33 })} />);
    expect(screen.getByText(/Tỷ lệ chốt đơn.*dưới mục tiêu/)).toBeTruthy();
  });

  it("does not show win_rate when it meets target", () => {
    render(<KpiSummaryBanner kpis={makeKpis({ win_rate: 40, win_rate_target: 33 })} />);
    expect(screen.queryByText(/Tỷ lệ chốt đơn.*dưới mục tiêu/)).toBeNull();
  });

  it("does not show win_rate when canShowTarget returns false", () => {
    mockCanShowTarget.mockImplementation((code: string) => code !== "win_rate");
    render(<KpiSummaryBanner kpis={makeKpis({ win_rate: 10, win_rate_target: 33 })} />);
    expect(screen.queryByText(/Tỷ lệ chốt đơn/)).toBeNull();
  });

  it("shows attention when SLA is below target", () => {
    render(
      <KpiSummaryBanner kpis={makeKpis({ sla_compliance_rate: 70, sla_compliance_rate_target: 80 })} />
    );
    expect(screen.getByText(/SLA tuân thủ.*dưới mục tiêu/)).toBeTruthy();
  });

  // === Non-comparable metrics never mentioned ===

  it("never shows conversion_rate or consultation_effectiveness", () => {
    render(
      <KpiSummaryBanner
        kpis={makeKpis({
          new_lead_conversion_rate: 5,
          consultation_effectiveness: 10,
        })}
      />
    );
    expect(screen.queryByText(/chuyển đổi/i)).toBeNull();
    expect(screen.queryByText(/hiệu quả tư vấn/i)).toBeNull();
  });

  // === Prioritization & cap ===

  it("prioritizes attention items over good items", () => {
    // Tư vấn đạt là dòng được thêm vào TRƯỚC trong mã, nên thứ tự ở đây do phép xếp mà có.
    render(
      <KpiSummaryBanner
        kpis={makeKpis({
          consultations_today: 10,
          win_rate: 20,
          win_rate_target: 33,
          sla_compliance_rate: 70,
          sla_compliance_rate_target: 80,
        })}
      />
    );
    const items = screen.getByTestId("kpi-summary-banner").querySelectorAll("li");
    expect(items).toHaveLength(3);
    expect(items[0].textContent).toMatch(/Tỷ lệ chốt đơn.*dưới mục tiêu/);
    expect(items[1].textContent).toMatch(/SLA tuân thủ.*dưới mục tiêu/);
    expect(items[2].textContent).toMatch(/đạt mục tiêu/);
  });

  it("nhiều nhất bốn dòng: ba điều cần chú ý và một điều đạt", () => {
    render(
      <KpiSummaryBanner
        kpis={makeKpis({
          consultations_today: 10,
          win_rate: 20,
          win_rate_target: 33,
          sla_compliance_rate: 70,
          sla_compliance_rate_target: 80,
          avg_response_time: 9,
          avg_response_time_target: 4,
        })}
      />
    );
    const items = screen.getByTestId("kpi-summary-banner").querySelectorAll("li");
    expect(items).toHaveLength(4);
    expect(items[3].textContent).toMatch(/đạt mục tiêu/);
  });

  // === data-testid ===

  it("renders with data-testid for e2e targeting", () => {
    // Need at least one item to render — use win_rate below target
    render(<KpiSummaryBanner kpis={makeKpis({ win_rate: 20, win_rate_target: 33 })} />);
    expect(screen.getByTestId("kpi-summary-banner")).toBeTruthy();
  });
});
