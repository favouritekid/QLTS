// src/components/officer/PerformanceChart.test.tsx
// @vitest-environment jsdom
/**
 * Tests for PerformanceChart benchmark strip.
 *
 * Validates:
 * - Rolling leads baseline shown in summary strip
 * - Đường "Mục tiêu" chỉ vẽ khi có mục tiêu tư vấn, không tự lấy số nào
 */
import { render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

vi.mock("@/contexts/DashboardDateContext", () => ({
  useDashboardDate: () => ({
    dateRange: { from: new Date(2026, 2, 7), to: new Date(2026, 2, 13) },
  }),
}));

vi.mock("@/components/ui/card", () => ({
  Card: ({ children }: any) => <div>{children}</div>,
  CardContent: ({ children }: any) => <div>{children}</div>,
  CardHeader: ({ children }: any) => <div>{children}</div>,
  CardTitle: ({ children }: any) => <div>{children}</div>,
  CardDescription: ({ children }: any) => <div>{children}</div>,
}));

vi.mock("recharts", () => ({
  LineChart: ({ children }: any) => <div>{children}</div>,
  Line: () => null,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  Tooltip: () => null,
  Legend: () => null,
  ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
  ReferenceLine: ({ y, label }: any) => <div data-testid="reference-line" data-y={y}>{label?.value}</div>,
}));

vi.mock("date-fns", () => ({
  format: (d: Date, fmt: string) => "07/03",
}));

vi.mock("date-fns/locale", () => ({
  vi: {},
}));

import { PerformanceChart } from "./PerformanceChart";

const TRENDS = [
  { date: "2026-03-07", leads_assigned: 8, consultations: 6, converted: 2, enrolled: 1, lost: 1 },
  { date: "2026-03-08", leads_assigned: 10, consultations: 7, converted: 3, enrolled: 2, lost: 0 },
  { date: "2026-03-09", leads_assigned: 6, consultations: 5, converted: 1, enrolled: 0, lost: 2 },
];

describe("PerformanceChart benchmark strip", () => {
  it("shows rolling leads baseline in summary strip", () => {
    render(<PerformanceChart trends={TRENDS} />);
    // avg leads = (8+10+6)/3 = 8
    expect(screen.getByText(/Baseline leads: 8\/ngày/)).toBeInTheDocument();
  });

  // Đường trung bình của chính cán bộ luôn được vẽ và không có nhãn.
  it("vẽ đường mục tiêu tư vấn đúng số máy chủ trả", () => {
    render(<PerformanceChart trends={TRENDS} dailyGoal={37.5} />);
    expect(screen.getAllByTestId("reference-line")).toHaveLength(2);
    expect(screen.getByText("Mục tiêu: 37,5")).toHaveAttribute("data-y", "37.5");
  });

  it.each([undefined, null, 0])("chưa đặt mục tiêu (%s) thì không vẽ đường mục tiêu", (dailyGoal) => {
    render(<PerformanceChart trends={TRENDS} dailyGoal={dailyGoal} />);
    expect(screen.getAllByTestId("reference-line")).toHaveLength(1);
    expect(screen.queryByText(/Mục tiêu:/)).not.toBeInTheDocument();
  });

  it("không còn dòng nhịp nhập học tự suy ra", () => {
    render(<PerformanceChart trends={TRENDS} dailyGoal={5} />);
    expect(screen.queryByTestId("enrollment-pace")).not.toBeInTheDocument();
    expect(screen.queryByText(/Pace nhập học/)).not.toBeInTheDocument();
  });
});
