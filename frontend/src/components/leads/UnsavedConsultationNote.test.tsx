/**
 * Lead không mở được nữa (bị xoá, chuyển người) mà còn ghi chú chưa lưu: hai màn báo lỗi THẬT phải cho cán bộ lấy lại chữ và bỏ
 * được ô — không thì cảnh báo đóng tab kêu mãi mà không có chỗ nào gỡ.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AxiosError, type AxiosResponse } from "axios";
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
  usePathname: () => "/leads/1",
}));
vi.mock("@/hooks/useAuth", () => {
  // Cùng một đối tượng ở mọi lần vẽ như hook thật: có hộp thoại đặt lại form mỗi khi `user` đổi.
  const user = { id: 7, role: "officer" };
  return { useAuth: () => ({ user }) };
});
vi.mock("@/hooks/useWorkflowContext", async (importActual) => ({
  ...(await importActual<typeof import("@/hooks/useWorkflowContext")>()),
  useWorkflowContext: () => ({ data: undefined }),
}));
vi.mock("@/lib/api/pipeline", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/pipeline")>();
  return { ...that, pipelineApi: { ...that.pipelineApi, getAllowedNextStatuses: async () => [HEN] } };
});
/** Mã lỗi máy chủ trả cho mọi lần đọc lead; `null` ⇒ mất kết nối. */
const mayChu = vi.hoisted(() => ({ ma: 404 as number | null }));
vi.mock("@/lib/api/leads", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/leads")>();
  const khongThay = async () => {
    if (mayChu.ma === null) throw new AxiosError("Network Error", AxiosError.ERR_NETWORK);
    throw new AxiosError("Không tìm thấy lead", undefined, undefined, undefined, {
      status: mayChu.ma,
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
import { leadsKeys } from "@/hooks/useLeads";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  consultationDraftKey,
  useConsultationDraftStore,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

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

/** Hai lần bấm sát nhau là một thao tác: đẩy đồng hồ qua khoảng ấy mà không phải chờ thật. */
const choHetNhipBam = () => {
  const luc = Date.now() + 600;
  vi.spyOn(Date, "now").mockReturnValue(luc);
};

beforeEach(() => {
  // jsdom không có; bảng chi tiết cuộn về đầu khi đổi lead.
  Element.prototype.scrollTo = () => undefined;
  mayChu.ma = 404;
  useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
});
afterEach(() => {
  cleanup();
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

const scrollToGoc = Element.prototype.scrollTo;
afterAll(() => void (Element.prototype.scrollTo = scrollToGoc));

const LEAD_DA_TAI = {
  id: 1,
  full_name: "Học viên A",
  phone: "0900000000",
  consultation_status_id: "sts05",
  consultation_status: HEN,
  pipeline_stage_id: "stg02",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  admission_profiles: [],
  consultations: [],
};

it("trang chi tiết: tải lại dòng thời gian hỏng thì thẻ Lịch sử cũng nói là dữ liệu cũ, không chỉ dòng thời gian", async () => {
  const CAU = "Chưa cập nhật được dòng thời gian, đang hiện dữ liệu cũ";
  mayChu.ma = 503;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(leadsKeys.detail(1), LEAD_DA_TAI);
  client.setQueryData(leadsKeys.timeline(1), []);
  render(
    <QueryClientProvider client={client}>
      <LeadDetailClient leadId={1} />
    </QueryClientProvider>
  );
  await act(async () => void (await client.refetchQueries({ queryKey: leadsKeys.timeline(1) })));
  const truoc = (await screen.findAllByText(CAU)).length;
  fireEvent.click(screen.getByRole("button", { name: /^Lịch sử/ }));

  expect(screen.getAllByText(CAU)).toHaveLength(truoc + 1);
});

describe.each(MAN_LOI)("%s đã tải: nút gọi", (_ten, Man) => {
  it.each([
    ["máy chạm: là liên kết tel: thật", false],
    ["máy chuột: không có, vì bấm vào số là chép", true],
  ])("%s", async (_ca, laChuot) => {
    const goc = window.matchMedia;
    window.matchMedia = (query) => ({
      ...goc(query),
      matches: laChuot && query === "(hover: hover) and (pointer: fine)",
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    // Lead nóng thì bảng cạnh danh sách có thêm nút ở dòng nhắc.
    client.setQueryData(leadsKeys.detail(1), { ...LEAD_DA_TAI, is_hot_lead: true });
    const { container } = render(
      <QueryClientProvider client={client}>
        <Man />
      </QueryClientProvider>
    );
    await act(async () => undefined);

    // `PhoneLink` có nhãn riêng nên không tính ở đây.
    const nutGoi = container.querySelectorAll('a[data-slot="button"][href="tel:0900000000"]:not([aria-label])');
    expect([...nutGoi].map((nut) => nut.textContent)).toEqual(
      laChuot ? [] : Man === MAN_LOI[0][1] ? ["Gọi", "Gọi ngay"] : ["GỌI NGAYGọi"]
    );
  });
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

      // Một cú chạm nhầm không được làm mất ghi chú.
      fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
      expect(khoi()).toHaveTextContent("dặn gọi lại sau lễ");
      choHetNhipBam();
      fireEvent.click(screen.getByRole("button", { name: "Bấm lần nữa để bỏ" }));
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

  it("ô được sửa sau lần bấm đầu: hỏi lại từ đầu, chưa bỏ gì", async () => {
    ghi(7, "chữ cũ");
    await moManLoi(Man, tieuDe);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    choHetNhipBam();
    ghi(7, "chữ mới gõ thêm");

    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    expect(khoi()).toHaveTextContent("chữ mới gõ thêm");
    expect(screen.getByRole("button", { name: "Bấm lần nữa để bỏ" })).toBeInTheDocument();
  });

  it("lượt chưa rõ đã lưu hay chưa: khối không khẳng định là chưa lưu", async () => {
    ghi(7, "đã gửi rồi");
    act(() => {
      kho().selectOutcome(
        { userId: 7, leadId: 1, leadName: "Học viên A" },
        { id: "sts05", name: "Hẹn", isFinal: false, asksLossReason: false, requiresLossReason: false },
        0
      );
      const daGianh = kho().claimForSave(consultationDraftKey(7, 1), {
        trigger: "manual",
        userId: 7,
        now: 0,
      })!;
      kho().failSave(
        daGianh.key,
        daGianh.attemptId,
        { uncertain: true, reason: "Xem dòng thời gian của lead trước khi lưu lại." },
        0
      );
    });
    await moManLoi(Man, tieuDe);

    const khoiChuaRo = screen.getByRole("region", { name: "Ghi chú chưa rõ đã lưu hay chưa" });
    expect(khoiChuaRo).toHaveTextContent("đã gửi rồi");
    expect(khoiChuaRo).toHaveTextContent("Xem dòng thời gian của lead trước khi lưu lại.");
    expect(khoiChuaRo).not.toHaveTextContent("Ghi chú chưa lưu");
  });

  // Lượt lưu "chưa rõ" tự làm mới lead đúng lúc mạng đang hỏng: thay cả màn là lấy mất form đang ghi dở.
  it.each([
    ["mất kết nối", null, true],
    ["máy chủ lỗi", 500, true],
    ["phiên hết hạn", 401, true],
    ["quá giờ", 408, true],
    ["bị giới hạn lượt", 429, true],
    ["không có quyền", 403, false],
    ["không tìm thấy", 404, false],
    ["đã bị xoá", 410, false],
  ] as const)("đang mở mà lượt làm mới nền hỏng (%s): form còn hiện = %s", async (_ten, ma, conForm) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(leadsKeys.detail(1), LEAD_DA_TAI);
    mayChu.ma = ma;
    render(
      <QueryClientProvider client={client}>
        <Man />
      </QueryClientProvider>
    );
    await act(async () => void (await client.refetchQueries({ queryKey: leadsKeys.detail(1) })));
    await waitFor(() => expect(client.getQueryState(leadsKeys.detail(1))?.status).toBe("error"));

    if (conForm) {
      expect(await screen.findByLabelText("Nội dung tư vấn")).toBeInTheDocument();
      expect(screen.queryByText(tieuDe)).toBeNull();
    } else {
      expect(await screen.findByText(tieuDe)).toBeInTheDocument();
    }
  });
});
