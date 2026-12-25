// @vitest-environment jsdom
/** Trang riêng của một kế hoạch: lấy đúng kế hoạch trên địa chỉ và dẫn sang đúng năm. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { LOCAL_FALLBACK } from "@/lib/hooks/use-kpi-catalog";
import {
  callsTo,
  COVERAGE,
  coverage,
  PREVIEW,
  previewOf,
  retype,
  serve,
  unitPlan,
  YEAR,
} from "@/test/kpi-test-helpers";
import { goTo, renderAt } from "@/test/retained-page";
import PlanDetailPage from "./page";

// `useParams` thật cũng đọc địa chỉ chung: sang trang khác thì trang đang ẩn mất mã kế hoạch.
vi.mock("next/navigation", async () => {
  const { navigation } = await import("@/test/retained-page");
  return {
    ...navigation,
    useParams: () => ({ id: /\d+$/.exec(navigation.usePathname())?.[0] }),
  };
});

const PLAN = "GET /api/admin/kpi-planning/plans/:id";
const PATH = "/admin/kpi-planning/100";

async function open(fiscalYear = YEAR) {
  const calls = serve({
    [PLAN]: unitPlan({ fiscal_year: fiscalYear }),
    [COVERAGE]: coverage({ fiscal_year: fiscalYear }),
    [PREVIEW]: previewOf(120, { current_annual_target: 120 }),
    "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
  });
  goTo(PATH);
  await renderAt(PATH, <PlanDetailPage params={Promise.resolve({ id: "100" })} />);
  await screen.findByRole("heading", { name: `Kế hoạch năm ${fiscalYear}: Đơn vị Một` });
  return calls;
}

it("mở kế hoạch của năm khác thì liên kết sang Bảng chỉ tiêu mang đúng năm ấy", async () => {
  const calls = await open(YEAR + 1);
  expect(callsTo(calls, PLAN)[0].path).toBe("/api/admin/kpi-planning/plans/100");
  expect(
    screen.getByRole("link", { name: "Giao chỉ tiêu cho cán bộ ở Bảng chỉ tiêu" }),
  ).toHaveAttribute("href", `/admin/kpi-setup?fiscal_year=${YEAR + 1}`);
});

it("trang mở đã lâu, người khác vừa sửa kế hoạch: hộp sửa lấy số mới, không sửa trên số cũ", async () => {
  const user = userEvent.setup();
  await open();
  serve({ [PLAN]: unitPlan({ annual_enrollment_target: 300 }) });
  await user.click(screen.getByRole("button", { name: "Sửa kế hoạch" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Chỉ tiêu nhập học cả năm (em)")).toHaveValue(300),
  );
});

it("đang sửa kế hoạch, sang Lịch nghỉ rồi quay lại: hộp và số đang gõ còn nguyên", async () => {
  const user = userEvent.setup();
  await open();
  await user.click(screen.getByRole("button", { name: "Sửa kế hoạch" }));
  await retype(user, "Chỉ tiêu nhập học cả năm (em)", "155");

  goTo("/admin/kpi-planning/holidays");
  goTo(PATH);
  expect(
    await screen.findByRole("dialog", { name: `Sửa kế hoạch năm ${YEAR}` }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("Chỉ tiêu nhập học cả năm (em)")).toHaveValue(155);
});
