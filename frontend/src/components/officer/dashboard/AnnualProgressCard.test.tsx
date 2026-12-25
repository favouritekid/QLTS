// src/components/officer/dashboard/AnnualProgressCard.test.tsx
// @vitest-environment jsdom
/**
 * Thẻ "Chỉ tiêu năm": chỉ hiện số máy chủ trả.
 *
 * Còn lại, mục tiêu mỗi tháng, trạng thái và mốc kỳ vọng chưa có cách tính được duyệt, nên
 * thẻ không được tự suy ra, kể cả khi máy chủ lỡ gửi kèm.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { AnnualProgressInfo } from "@/hooks/useDashboardStats";
import { AnnualProgressCard } from "./AnnualProgressCard";

const PROGRESS: AnnualProgressInfo = {
  kpi_code: "enrollments_annual",
  fiscal_year: 2026,
  as_of: "2026-06-30",
  annual_target: 1200,
  achieved_ytd: 45,
  progress_pct: 3.8,
};

describe("AnnualProgressCard", () => {
  it("hiện số đã đạt, chỉ tiêu, phần trăm và năm", () => {
    render(<AnnualProgressCard progress={PROGRESS} />);
    expect(screen.getByText("Chỉ tiêu năm 2026")).toBeInTheDocument();
    expect(screen.getByText("45")).toBeInTheDocument();
    expect(screen.getByText("/ 1.200")).toBeInTheDocument();
    expect(screen.getByText("3,8%")).toBeInTheDocument();
  });

  it("nói rõ số đã đạt tính tới ngày nào", () => {
    render(<AnnualProgressCard progress={PROGRESS} />);
    expect(screen.getByText("Đã nhập học tính tới 30/06/2026")).toBeInTheDocument();
  });

  it("chưa giao thì nói chưa giao, không hiện số 0 nào", () => {
    const { container } = render(<AnnualProgressCard progress={null} />);
    expect(screen.getByText("Chưa giao chỉ tiêu")).toBeInTheDocument();
    expect(container).not.toHaveTextContent("%");
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("trang đội: kèm số đã giao cho cán bộ", () => {
    render(<AnnualProgressCard progress={{ ...PROGRESS, allocated_target: 823 }} />);
    expect(
      screen.getByText("Đã giao cho cán bộ 823 trên 1.200 em"),
    ).toBeInTheDocument();
  });

  it("đội chưa giao em nào vẫn hiện 0, khác với trang cá nhân là không hiện dòng ấy", () => {
    const { rerender } = render(
      <AnnualProgressCard progress={{ ...PROGRESS, allocated_target: 0 }} />,
    );
    expect(screen.getByText("Đã giao cho cán bộ 0 trên 1.200 em")).toBeInTheDocument();

    rerender(<AnnualProgressCard progress={{ ...PROGRESS, allocated_target: null }} />);
    expect(screen.queryByText(/Đã giao cho cán bộ/)).not.toBeInTheDocument();
  });

  it("không vẽ còn lại, mục tiêu mỗi tháng, trạng thái hay mốc kỳ vọng dù có trong dữ liệu", () => {
    const { container } = render(
      <AnnualProgressCard
        progress={
          {
            ...PROGRESS,
            remaining: 1155,
            months_left: 3,
            monthly_target: 385,
            status: "at_risk",
            on_track: false,
            expected_progress_pct: 95,
          } as AnnualProgressInfo
        }
      />,
    );
    expect(container).not.toHaveTextContent(/1\.155|385|95|còn lại|mỗi tháng|\/tháng|nguy cơ|tăng tốc/i);
    expect(container.querySelector("[title]")).toBeNull();
  });
});
