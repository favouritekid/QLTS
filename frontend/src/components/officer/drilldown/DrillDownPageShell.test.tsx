// @vitest-environment jsdom
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import CohortsPage from "@/app/(dashboard)/dashboard/drilldown/cohorts/page";
import ConsultationsPage from "@/app/(dashboard)/dashboard/drilldown/consultations/page";
import TransitionsPage from "@/app/(dashboard)/dashboard/drilldown/transitions/page";
import type { DrillDownMetadata } from "@/lib/api/drilldown";
import { server } from "@/test/mocks/server";
import { chanRequestRo } from "@/test/review-sessions-msw";
import { createTestQueryClient } from "@/test/utils/test-utils";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), back: vi.fn() }),
  useSearchParams: () => new URLSearchParams("metric_key=win_rate"),
}));
chanRequestRo();

const GIAI_THICH = "Chỉ gồm em bạn còn quyền xem, nên có thể ít hơn con số vừa bấm.";

describe.each([
  ["Chi tiết tư vấn", "consultations", ConsultationsPage],
  ["Chi tiết chuyển đổi", "transitions", TransitionsPage],
  ["Chi tiết nhóm leads", "cohorts", CohortsPage],
])("%s", (_ten, duong, Trang) => {
  async function moTrang(them: Partial<DrillDownMetadata>) {
    server.use(
      http.get(`*/api/officer/drilldowns/${duong}`, () =>
        HttpResponse.json({
          metadata: {
            metric_key: "win_rate",
            exactness: "exact",
            page: 1,
            page_size: 20,
            total_count: 0,
            ...them,
          },
          rows: [],
        }),
      ),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <Trang />
      </QueryClientProvider>,
    );
    await screen.findByText("0 bản ghi");
  }

  it("đã lọc theo quyền thì nói rõ vì sao ít hơn con số vừa bấm, kể cả khi trống", async () => {
    await moTrang({ visible_only: true });
    expect(screen.getByText(GIAI_THICH)).toBeInTheDocument();
  });

  it("danh sách đủ thì không có dòng giải thích", async () => {
    await moTrang({});
    expect(screen.queryByText(GIAI_THICH)).not.toBeInTheDocument();
  });
});
