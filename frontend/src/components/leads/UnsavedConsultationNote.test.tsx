/**
 * Lead không mở được nữa (bị xoá, chuyển người) mà còn ghi chú chưa lưu: hai màn báo lỗi THẬT phải cho cán bộ lấy lại chữ và bỏ
 * được ô — không thì cảnh báo đóng tab kêu mãi mà không có chỗ nào gỡ.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AxiosError, type AxiosResponse } from "axios";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
  usePathname: () => "/leads/1",
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 7, role: "officer" } }) }));
vi.mock("@/hooks/useWorkflowContext", async (importActual) => ({
  ...(await importActual<typeof import("@/hooks/useWorkflowContext")>()),
  useWorkflowContext: () => ({ data: undefined }),
}));
vi.mock("@/lib/api/leads", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/leads")>();
  const khongThay = async () => {
    throw new AxiosError("Không tìm thấy lead", undefined, undefined, undefined, {
      status: 404,
      data: { detail: "Không tìm thấy lead" },
    } as AxiosResponse);
  };
  return {
    ...that,
    leadsApi: {
      ...that.leadsApi,
      getLead: khongThay,
      getLeadTimeline: khongThay,
      getLeadInsights: khongThay,
    },
  };
});

import { LeadDetailClient } from "@/app/(dashboard)/leads/[id]/_components/LeadDetailClient";
import { LeadDetailPanel } from "@/components/leads/command-center/LeadDetailPanel";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  consultationDraftKey,
  useConsultationDraftStore,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

const khongLam = () => undefined;
const MAN_LOI = [
  [
    "bảng chi tiết cạnh danh sách",
    () => (
      <LeadDetailPanel leadId={1} onEdit={khongLam} onDelete={khongLam} onAssign={khongLam} />
    ),
    "Không tải được thông tin lead",
  ],
  ["trang chi tiết lead", () => <LeadDetailClient leadId={1} />, "Lỗi Tải Lead"],
] as const;

const kho = () => useConsultationDraftStore.getState();
const ghi = (userId: number, notes: string) =>
  act(() => kho().editFields({ userId, leadId: 1, leadName: "Học viên A" }, { notes }));

async function moManLoi(Man: () => React.ReactElement, tieuDe: string) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Man />
    </QueryClientProvider>
  );
  await screen.findByText(tieuDe);
}

const khoi = () => screen.queryByRole("region", { name: "Ghi chú chưa lưu" });

beforeEach(() => {
  useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
});
afterEach(() => {
  cleanup();
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe.each(MAN_LOI)("%s báo lỗi", (_ten, Man, tieuDe) => {
  it("hiện ghi chú chưa lưu của lead ấy; sao chép được; bỏ thì khối và ô đều mất", async () => {
    const chep = vi.fn(async (_chu: string) => undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: chep },
    });
    try {
      ghi(7, "dặn gọi lại sau lễ");
      await moManLoi(Man, tieuDe);
      expect(khoi()).toHaveTextContent("dặn gọi lại sau lễ");
      expect(khoi()).toHaveTextContent("Học viên A");

      fireEvent.click(screen.getByRole("button", { name: "Sao chép ghi chú" }));
      await waitFor(() => expect(chep).toHaveBeenCalledWith("dặn gọi lại sau lễ"));

      fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
      expect(khoi()).toBeNull();
      expect(kho().drafts).toEqual({});
    } finally {
      Reflect.deleteProperty(navigator, "clipboard");
    }
  });

  it("không có ghi chú, hoặc ghi chú là của người khác ⇒ không hiện khối", async () => {
    ghi(8, "của người khác");
    await moManLoi(Man, tieuDe);

    expect(khoi()).toBeNull();
    expect(screen.queryByText(/của người khác/)).toBeNull();
    expect(kho().drafts[consultationDraftKey(8, 1)]).toBeDefined();
  });
});
