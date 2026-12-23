/**
 * CHỖ NỐI: khung dashboard thật có gắn bộ lưu lượt tư vấn không. Các ca của chính bộ lưu tự dựng bộ lưu nên vẫn xanh khi khung
 * quên gắn — mà khi ấy không một lượt tư vấn nào được gửi.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const lenh = vi.hoisted(() => [] as Array<{ leadId: number; statusId: string }>);

vi.mock("next/navigation", () => ({
  usePathname: () => "/leads",
  useRouter: () => ({ push: () => undefined }),
}));
vi.mock("next/dynamic", () => ({ default: () => () => null }));
vi.mock("./dashboard/AppSidebar", () => ({ AppSidebar: () => null }));
vi.mock("./dashboard/Header", () => ({ Header: () => null }));
vi.mock("./dashboard/MobileBottomNav", () => ({ MobileBottomNav: () => null }));
vi.mock("./SecurityBanner", () => ({
  SecurityBanner: () => null,
  useShouldShowSecurityBanner: () => false,
  SECURITY_BANNER_HEIGHT: 40,
}));
vi.mock("@/lib/socket/client", () => ({ socketService: { onReconnect: () => undefined } }));

const HEN = {
  id: "sts05",
  name: "Hẹn gọi lại",
  outcome_type: "neutral",
  is_final: false,
  is_universal: false,
  color_code: "#22C55E",
  stage_id: "stg02",
  display_order: 10,
};

vi.mock("@/lib/api/leads", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/leads")>();
  return {
    ...that,
    leadsApi: {
      ...that.leadsApi,
      getLead: async (id: number) => ({
        id,
        full_name: id === 1 ? "Học viên A" : "Học viên B",
        consultation_status_id: "sts05",
        consultation_status: HEN,
        pipeline_stage_id: "stg02",
      }),
      addConsultation: async (leadId: number, data: { status_id: string }) => {
        lenh.push({ leadId, statusId: data.status_id });
        return { consultation: { id: 1 }, status_updated: true, terminal_guard_reason: null };
      },
    },
  };
});
vi.mock("@/lib/api/pipeline", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/pipeline")>();
  return {
    ...that,
    pipelineApi: { ...that.pipelineApi, getAllowedNextStatuses: async () => [HEN] },
  };
});

import { Providers } from "@/app/providers";
import { QuickConsultationSectionV2 } from "@/components/leads/QuickConsultationSectionV2";
import { useAuthStore } from "@/lib/stores/auth.store";
import { useConsultationDraftStore } from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

import { DashboardLayout } from "./DashboardLayout";

function Khung({ leadId }: { leadId: number }) {
  return (
    <Providers>
      <DashboardLayout>
        <QuickConsultationSectionV2 key={leadId} leadId={leadId} />
      </DashboardLayout>
    </Providers>
  );
}

const troi = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  vi.useFakeTimers();
  lenh.length = 0;
  useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("DashboardLayout gắn bộ lưu lượt tư vấn", () => {
  it("chọn kết quả ở lead A rồi sang lead B: đúng giờ thì lưu một lần, đúng lead A", async () => {
    const man = render(<Khung leadId={1} />);
    await troi(20);
    fireEvent.click(screen.getByRole("button", { name: "Chuyển sang trạng thái: Hẹn gọi lại" }));
    await troi(2000);
    man.rerender(<Khung leadId={2} />);
    await troi(20);
    expect(screen.getByText("Sẽ lưu «Hẹn gọi lại» cho Học viên A")).toBeInTheDocument();
    expect(lenh).toEqual([]);
    await troi(3000);

    expect(lenh).toEqual([{ leadId: 1, statusId: "sts05" }]);
    await troi(10_000);
    expect(lenh).toHaveLength(1);
  });
});
