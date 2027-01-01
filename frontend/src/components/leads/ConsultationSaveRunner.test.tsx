/**
 * Bộ lưu lượt tư vấn + form thật + `Providers` thật (QueryClient, khung thông báo) — chỉ giả TẦNG GỌI API và đồng hồ.
 *
 * Giả `mutateAsync` thì không thấy được thứ hay hỏng nhất ở đây: mỗi lượt lưu có đúng một lệnh gửi, lượt nào dọn ô nấy, và câu
 * báo của lượt hỏng còn trên màn hình sau khi form đã biến mất. Nên các ca đếm lệnh ở `leadsApi.addConsultation` và đọc thông
 * báo trên DOM.
 */
import fs from "node:fs";
import path from "node:path";

import { Activity, StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { onlineManager, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { AxiosError, type AxiosResponse } from "axios";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface LenhLuu {
  leadId: number;
  data: Record<string, unknown>;
  nguoiGui: number | undefined;
  xong: (ketQua?: Record<string, unknown>) => void;
  hong: (loi: unknown) => void;
}

const mayChu = vi.hoisted(() => ({ lenh: [] as LenhLuu[] }));
const DA_LUU = { consultation: { id: 1 }, status_updated: true, terminal_guard_reason: null };

vi.mock("@/lib/api/leads", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/leads")>();
  return {
    ...that,
    leadsApi: {
      ...that.leadsApi,
      getLead: async (id: number) => leadGia(id),
      getLeadTimeline: async () => [],
      addConsultation: (
        leadId: number,
        data: Record<string, unknown>,
        guiKem: { senderId?: number } = {}
      ) =>
        new Promise((giai, tuChoi) => {
          mayChu.lenh.push({
            leadId,
            data,
            nguoiGui: guiKem.senderId,
            xong: (ketQua = {}) => giai({ ...DA_LUU, ...ketQua }),
            hong: tuChoi,
          });
        }),
    },
  };
});

vi.mock("@/lib/api/pipeline", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/pipeline")>();
  const { LOSS_REASONS } = await import("@/lib/loss-reasons");
  return {
    ...that,
    pipelineApi: {
      ...that.pipelineApi,
      getAllowedNextStatuses: async () => KET_QUA,
      getLossReasons: async () => LOSS_REASONS,
    },
  };
});

vi.mock("@/lib/socket/client", () => ({ socketService: { onReconnect: () => undefined } }));

import { Providers } from "@/app/providers";
import { QuickConsultationSectionV2 } from "@/components/leads/QuickConsultationSectionV2";
import {
  LOGIN_EPOCH_KEY,
  markLeavingByForce,
  setApiLoggedOut,
} from "@/lib/api/session-flags";
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  consultationDraftKey,
  requestSaveNow,
  useConsultationDraftStore,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

import { ConsultationSaveRunner } from "./ConsultationSaveRunner";

// ---------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------

const GIAI_DOAN = { id: "stg02", name: "Đang tư vấn", order: 2 };
const ketQua = (id: string, name: string, outcome_type: string, is_final = false) => ({
  id,
  name,
  outcome_type,
  is_final,
  color_code: "#22C55E",
  stage_id: GIAI_DOAN.id,
  stage: GIAI_DOAN,
  is_universal: false,
  display_order: 10,
});
const KET_QUA = [
  ketQua("sts05", "Hẹn gọi lại", "neutral"),
  ketQua("sts06", "Đồng ý tư vấn", "positive"),
  ketQua("sts08", "Chưa quan tâm", "negative"),
  ketQua("sts20", "Ngừng tư vấn", "negative", true),
];
const TEN: Record<number, string> = { 1: "Học viên A", 2: "Học viên B" };
/** Giờ hẹn máy chủ đang giữ của từng lead. */
const henTrenMayChu: Record<number, string | null> = {};

function leadGia(id: number) {
  return {
    id,
    full_name: TEN[id],
    consultation_status_id: "sts03",
    consultation_status: ketQua("sts03", "Có nhu cầu", "neutral"),
    pipeline_stage_id: GIAI_DOAN.id,
    pipeline_stage: GIAI_DOAN,
    next_activity_at: henTrenMayChu[id] ?? null,
  };
}

const nguoi = (id: number) => ({ id, username: `canbo${id}`, role: "officer" }) as unknown as User;

function loiMayChu(status: number, detail: string) {
  return new AxiosError("loi", undefined, undefined, undefined, {
    status,
    data: { detail },
  } as AxiosResponse);
}

// ---------------------------------------------------------------------------
// Dựng màn hình + thao tác
// ---------------------------------------------------------------------------

let queryClient: QueryClient;
function LayQueryClient() {
  queryClient = useQueryClient();
  return null;
}

interface TuyChonMan {
  /** Trang bị ẩn bằng `<Activity>`. */
  an?: boolean;
  /** Khung dashboard (nơi gắn bộ lưu) bị gỡ; khung thông báo vẫn còn. */
  goKhung?: boolean;
}

function Man({ leadId, an = false, goKhung = false }: { leadId: number | null } & TuyChonMan) {
  return (
    <Providers>
      <LayQueryClient />
      {!goKhung && <ConsultationSaveRunner />}
      <Activity mode={an ? "hidden" : "visible"}>
        {leadId !== null && <QuickConsultationSectionV2 key={leadId} leadId={leadId} />}
      </Activity>
    </Providers>
  );
}

/**
 * Trôi đồng hồ giả (kể cả `Date.now()`) theo từng bước ngắn: React chỉ vẽ lại khi ra khỏi `act`, mà nhiều việc ở đây nối nhau
 * qua lần vẽ (vẽ xong mới hẹn giờ gỡ thông báo).
 */
async function troi(ms: number) {
  for (let con = ms; con > 0; con -= 200) {
    await act(async () => void (await vi.advanceTimersByTimeAsync(Math.min(con, 200))));
  }
}

async function mo(leadId: number) {
  const man = render(<Man leadId={leadId} />);
  await troi(20);
  return {
    sang: async (leadMoi: number | null, tuyChon?: TuyChonMan) => {
      man.rerender(<Man leadId={leadMoi} {...tuyChon} />);
      await troi(20);
    },
    dong: () => man.unmount(),
  };
}

const nutKetQua = (ten: string) =>
  screen.getByRole("button", { name: `Chuyển sang trạng thái: ${ten}` });
const chon = (ten: string) => fireEvent.click(nutKetQua(ten));
const chonLyDo = (ten: string) =>
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${ten}: `) }));
const oGhiChu = () => screen.getByLabelText<HTMLTextAreaElement>("Nội dung tư vấn");
const ghi = (chu: string) => fireEvent.change(oGhiChu(), { target: { value: chu } });
const bamLuuNgay = () => fireEvent.click(screen.getByRole("button", { name: /Lưu ngay/ }));
const bamVanLuuLai = () => fireEvent.click(screen.getByRole("button", { name: /Vẫn lưu lại/ }));
/** Phím tới phần tử đang có tiêu điểm; không có thì tới `body` — như trình duyệt. */
const ctrlEnter = () =>
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Enter", ctrlKey: true });
const nut = (ten: string) => screen.queryByRole("button", { name: ten });

const o = (leadId: number, userId = 7) =>
  useConsultationDraftStore.getState().drafts[consultationDraftKey(userId, leadId)];
const lenh = () => mayChu.lenh.map((l) => [l.leadId, l.data.status_id]);

/** Trình duyệt có hỏi trước khi rời trang không. */
function hoiKhiRoiTrang() {
  const suKien = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(suKien);
  return suKien.defaultPrevented;
}

beforeEach(() => {
  vi.useFakeTimers();
  mayChu.lenh.length = 0;
  delete henTrenMayChu[1];
  setApiLoggedOut(false);
  useAuthStore.setState({ user: nguoi(7), isAuthenticated: true });
});

afterEach(() => {
  cleanup();
  toast.dismiss();
  act(() => void vi.runOnlyPendingTimers());
  vi.useRealTimers();
  onlineManager.setOnline(true);
  setApiLoggedOut(false);
  // Trang thật thì tài liệu mới xoá cờ này; ở đây các ca dùng chung một `window`.
  Reflect.deleteProperty(window, "__qlts_leaving_by_force");
  localStorage.removeItem(LOGIN_EPOCH_KEY);
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

// ---------------------------------------------------------------------------
// Một lượt chỉ gửi một lần
// ---------------------------------------------------------------------------

describe("một lượt chỉ gửi một lần", () => {
  it("đồng hồ tới giờ đúng lúc bấm Lưu ngay: gửi đúng một lệnh", async () => {
    await mo(1);
    chon("Hẹn gọi lại");
    await troi(4990);
    expect(mayChu.lenh).toHaveLength(0);

    // Cùng một nhịp: đồng hồ nổ rồi tới cú bấm, form chưa kịp vẽ lại để khoá nút.
    await act(async () => {
      vi.advanceTimersByTime(10);
      bamLuuNgay();
      ctrlEnter();
    });
    await troi(6000);

    expect(lenh()).toEqual([[1, "sts05"]]);
  });

  it("bấm Lưu ngay trước giờ: đồng hồ không gửi thêm lần nữa", async () => {
    await mo(1);
    chon("Hẹn gọi lại");
    await troi(4000);
    bamLuuNgay();
    await troi(6000);

    expect(lenh()).toEqual([[1, "sts05"]]);
  });

  it("mở lại lead khi đang lưu: nút và ô ghi chú bị khoá, mọi đường lưu đều không gửi thêm", async () => {
    const man = await mo(1);
    ghi("đã gọi");
    chon("Hẹn gọi lại");
    await troi(5000);
    expect(mayChu.lenh).toHaveLength(1);

    await man.sang(2);
    await man.sang(1);
    expect(nutKetQua("Đồng ý tư vấn")).toBeDisabled();
    expect(oGhiChu()).toBeDisabled();
    expect(oGhiChu().value).toBe("đã gọi");
    chon("Hẹn gọi lại");
    ctrlEnter();
    act(() => requestSaveNow(consultationDraftKey(7, 1)));
    await troi(6000);

    expect(mayChu.lenh).toHaveLength(1);
    mayChu.lenh[0].xong();
    await troi(50);
    expect(o(1)).toBeUndefined();
    expect(oGhiChu()).toBeEnabled();
    expect(oGhiChu().value).toBe("");
  });

  it("hai bộ lưu cùng gắn, effect chạy hai lần (StrictMode): vẫn một lệnh", async () => {
    render(
      <StrictMode>
        <Man leadId={1} />
        <Providers>
          <ConsultationSaveRunner />
        </Providers>
      </StrictMode>
    );
    await troi(20);
    chon("Hẹn gọi lại");
    await troi(6000);

    expect(mayChu.lenh).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// Giờ hẹn gửi đi
// ---------------------------------------------------------------------------

describe("giờ hẹn trong lệnh lưu", () => {
  const TU_CHON = new Date(2030, 0, 12, 10, 15);

  it.each([
    ["30m", new Date(2030, 0, 10, 14, 59, 42, 500)],
    ["1h", new Date(2030, 0, 10, 15, 29, 42, 500)],
    ["tomorrow", new Date(2030, 0, 11, 9)],
    ["custom", TU_CHON],
    ["none", null],
  ] as const)("chọn «%s»: tính từ lúc GỬI chứ không từ lúc chọn", async (scheduleOption, gio) => {
    await mo(1);
    act(() =>
      useConsultationDraftStore
        .getState()
        .editFields({ userId: 7, leadId: 1, leadName: TEN[1] }, { scheduleOption, customDateTime: TU_CHON })
    );
    chon("Hẹn gọi lại");
    vi.setSystemTime(new Date(2030, 0, 10, 14, 29, 42, 500));
    await act(async () => bamLuuNgay());

    expect(mayChu.lenh.map((l) => l.data.scheduled_at)).toEqual([gio?.toISOString() ?? null]);
  });
});

// ---------------------------------------------------------------------------
// Rời lead khi đang đếm
// ---------------------------------------------------------------------------

describe("rời lead khi đang đếm", () => {
  const CAU_SE_LUU = "Sẽ lưu «Hẹn gọi lại» cho Học viên A";

  it("chọn kết quả ở lead A rồi sang B: đúng giờ thì lưu một lần, đúng lead A", async () => {
    const man = await mo(1);
    ghi("hẹn chiều mai");
    chon("Hẹn gọi lại");
    await troi(2000);
    expect(screen.queryByText(CAU_SE_LUU)).toBeNull();

    await man.sang(2);
    expect(screen.getByText(CAU_SE_LUU)).toBeInTheDocument();
    expect(mayChu.lenh).toHaveLength(0);
    await troi(3000);

    expect(lenh()).toEqual([[1, "sts05"]]);
    expect(mayChu.lenh[0].data.notes).toBe("hẹn chiều mai");
    await troi(500);
    expect(screen.queryByText(CAU_SE_LUU)).toBeNull();

    mayChu.lenh[0].xong();
    await troi(50);
    expect(screen.getByText("Ghi nhận tư vấn thành công cho Học viên A!")).toBeInTheDocument();
    await troi(10_000);
    expect(mayChu.lenh).toHaveLength(1);
  });

  it("quay lại giữa chừng: thông báo đóng, giờ đếm tiếp chứ không chạy lại từ đầu", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    await troi(1000);
    await man.sang(2);
    await troi(2000);
    await man.sang(1);
    await troi(600);
    expect(screen.queryByText(CAU_SE_LUU)).toBeNull();
    expect(screen.getByText("2s")).toBeInTheDocument();
    expect(mayChu.lenh).toHaveLength(0);
    await troi(1400);

    expect(mayChu.lenh).toHaveLength(1);
  });

  it("rời đi, quay lại rồi rời đi ngay trong chốc lát: thông báo vẫn hiện", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    await man.sang(2);
    await man.sang(1);
    await man.sang(2);
    await troi(1000);

    expect(screen.getAllByText(CAU_SE_LUU)).toHaveLength(1);
    expect(nut("Huỷ")).toBeInTheDocument();
  });

  it("bấm Huỷ trước hạn: không lưu, ghi chú còn; mở lại rồi Ctrl+Enter cũng không lưu", async () => {
    const man = await mo(1);
    ghi("ghi dở");
    chon("Hẹn gọi lại");
    await man.sang(2);
    fireEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    await troi(10_000);
    expect(screen.queryByText(CAU_SE_LUU)).toBeNull();

    await man.sang(1);
    expect(oGhiChu().value).toBe("ghi dở");
    ctrlEnter();
    act(() => requestSaveNow(consultationDraftKey(7, 1)));
    await troi(10_000);

    expect(mayChu.lenh).toHaveLength(0);
    expect(o(1)).toMatchObject({ phase: "editing", outcome: null, notes: "ghi dở" });
  });

  it("bấm Huỷ sau khi đã gửi: không có tác dụng, vẫn một lượt, thông báo đã đóng", async () => {
    const man = await mo(1);
    ghi("ghi rồi");
    chon("Hẹn gọi lại");
    await man.sang(2);
    const nutHuy = screen.getByRole("button", { name: "Huỷ" });
    await act(async () => {
      vi.advanceTimersByTime(5000);
      fireEvent.click(nutHuy);
    });
    expect(o(1)).toMatchObject({ phase: "saving", outcome: { id: "sts05" } });
    await troi(500);
    expect(nut("Huỷ")).toBeNull();

    mayChu.lenh[0].xong();
    await troi(10_000);
    expect(mayChu.lenh).toHaveLength(1);
    expect(o(1)).toBeUndefined();
  });

  it("nút Huỷ của lượt cũ không huỷ được lượt mới của cùng lead", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    await man.sang(2);
    const nutHuyCu = screen.getByRole("button", { name: "Huỷ" });
    await act(async () => {
      useConsultationDraftStore.getState().selectOutcome(
        { userId: 7, leadId: 1, leadName: "Học viên A" },
        {
          id: "sts06",
          name: "Đồng ý tư vấn",
          isFinal: false,
          asksLossReason: false,
          requiresLossReason: false,
        },
        Date.now()
      );
      fireEvent.click(nutHuyCu);
    });
    await troi(5000);

    expect(lenh()).toEqual([[1, "sts06"]]);
  });

  it("đóng thông báo bằng nút X chỉ là đóng: vẫn lưu đúng giờ", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    await man.sang(2);
    fireEvent.click(screen.getByRole("button", { name: "Close toast" }));
    await troi(1000);
    expect(screen.queryByText(CAU_SE_LUU)).toBeNull();
    await troi(4000);

    expect(mayChu.lenh).toHaveLength(1);
  });

  it("trang bị ẩn bằng <Activity> giữa lúc đếm: lưu đúng một lần", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    await troi(2000);
    await man.sang(1, { an: true });
    expect(screen.getByText(CAU_SE_LUU)).toBeInTheDocument();
    await troi(3000);
    expect(lenh()).toEqual([[1, "sts05"]]);

    mayChu.lenh[0].xong();
    await troi(50);
    await man.sang(1);
    await troi(10_000);
    expect(mayChu.lenh).toHaveLength(1);
    expect(oGhiChu()).toBeEnabled();
  });
});

// ---------------------------------------------------------------------------
// Kết quả từ chối và lý do
// ---------------------------------------------------------------------------

describe("kết quả từ chối chờ chọn lý do", () => {
  it.each(["Ngừng tư vấn", "Chưa quan tâm"])(
    "«%s» chưa chọn lý do, chuyển lead: không lưu, mở lại còn nguyên",
    async (ten) => {
      const man = await mo(1);
      ghi("đang hỏi thêm");
      chon(ten);
      await troi(3000);
      await man.sang(2);
      expect(screen.queryByText(/^Sẽ lưu «/)).toBeNull();
      await troi(60_000);
      expect(mayChu.lenh).toHaveLength(0);

      await man.sang(1);
      expect(oGhiChu().value).toBe("đang hỏi thêm");
      expect(o(1)).toMatchObject({ phase: "editing", outcome: { name: ten } });
      expect(screen.getByRole("button", { name: "Học phí: chưa chọn" })).toBeInTheDocument();
    }
  );

  it.each([
    ["bấm Khác", "Khác"],
    ["bỏ lý do đã chọn", "Học phí"],
  ])("đang đếm mà %s: dừng đếm", async (_ten, lanHai) => {
    await mo(1);
    chon("Chưa quan tâm");
    chonLyDo("Học phí");
    expect(o(1)?.phase).toBe("counting");
    await troi(3000);
    chonLyDo(lanHai);
    await troi(20_000);

    expect(mayChu.lenh).toHaveLength(0);
    expect(o(1)).toMatchObject({ phase: "editing", saveAt: null });
  });

  it("«Khác» chưa có chữ: không đường nào gửi được", async () => {
    const man = await mo(1);
    chon("Ngừng tư vấn");
    chonLyDo("Khác");
    bamLuuNgay();
    await troi(50);
    expect(screen.getAllByText("Vui lòng nhập lý do cụ thể").length).toBeGreaterThan(0);
    ctrlEnter();
    act(() => requestSaveNow(consultationDraftKey(7, 1)));
    // Kể cả khi ô bị đặt vào trạng thái đang đếm: đồng hồ cũng đi qua cùng phép kiểm.
    act(() => {
      const draft = o(1);
      useConsultationDraftStore.setState({
        drafts: { [draft.key]: { ...draft, phase: "counting", saveAt: Date.now() + 100 } },
      });
    });
    await troi(1000);
    await man.sang(2);
    await troi(10_000);

    expect(mayChu.lenh).toHaveLength(0);
  });

  it.each(["Ngừng tư vấn", "Chưa quan tâm"])(
    "«%s» chưa có lý do: không tự lưu, không có Lưu ngay, Ctrl+Enter báo thiếu; chọn lý do thì lưu",
    async (ten) => {
      await mo(1);
      chon(ten);
      await troi(20_000);
      expect(screen.getByText(/^Chưa lưu:/)).toHaveTextContent(`Chưa lưu: ${ten}. Chọn lý do để lưu.`);
      expect(screen.queryByRole("button", { name: /Lưu ngay/ })).toBeNull();
      ctrlEnter();
      await troi(50);
      expect(screen.getByText("Vui lòng chọn lý do từ chối trước khi lưu")).toBeInTheDocument();
      expect(mayChu.lenh).toHaveLength(0);

      chonLyDo("Học phí");
      await troi(50);
      expect(screen.queryByText(/Chọn lý do để lưu/)).toBeNull();
      bamLuuNgay();
      await troi(50);
      expect(mayChu.lenh.map((l) => l.data.loss_reason_code)).toEqual(["PRICE_HIGH"]);
    }
  );

  it("chạm nhầm kết quả từ chối: Hoàn tác thì hết kết quả và ô lý do, ghi chú còn nguyên", async () => {
    await mo(1);
    ghi("đang hỏi thêm");
    chon("Chưa quan tâm");
    fireEvent.click(screen.getByRole("button", { name: "Hoàn tác" }));
    await troi(20_000);

    expect(screen.queryByRole("button", { name: "Học phí: chưa chọn" })).toBeNull();
    expect(o(1)).toMatchObject({ outcome: null, notes: "đang hỏi thêm" });
    expect(mayChu.lenh).toHaveLength(0);
  });

  it("«Khác» có chữ: không tự đếm, bấm Lưu ngay thì gửi kèm lý do; hỏng rồi bấm lại thì gửi lại", async () => {
    await mo(1);
    chon("Ngừng tư vấn");
    chonLyDo("Khác");
    fireEvent.change(screen.getByPlaceholderText("Mô tả ngắn gọn lý do..."), {
      target: { value: "chuyển nhà" },
    });
    await troi(20_000);
    expect(mayChu.lenh).toHaveLength(0);

    bamLuuNgay();
    await troi(50);
    expect(mayChu.lenh[0].data).toMatchObject({
      status_id: "sts20",
      loss_reason_code: "OTHER",
      loss_reason_note: "chuyển nhà",
    });

    mayChu.lenh[0].hong(loiMayChu(400, "Lead đang bị khoá"));
    await troi(50);
    expect(screen.getByText(/Chưa lưu được:/)).toBeInTheDocument();
    bamLuuNgay();
    await troi(500);
    expect(mayChu.lenh).toHaveLength(2);
    expect(mayChu.lenh[1].data).toMatchObject({ status_id: "sts20", loss_reason_note: "chuyển nhà" });
    // Lượt mới đang gửi thì câu báo hỏng của lượt cũ phải biến mất.
    expect(screen.queryByText("Lead đang bị khoá")).toBeNull();
  });

  it("đổi từ «Khác» sang lý do cụ thể: không gửi kèm chữ đã gõ cho «Khác»", async () => {
    await mo(1);
    chon("Ngừng tư vấn");
    chonLyDo("Khác");
    expect(screen.getByText(/^Bắt buộc/)).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("Mô tả ngắn gọn lý do..."), {
      target: { value: "chuyển nhà" },
    });
    chonLyDo("Học phí");
    await troi(5000);

    expect(mayChu.lenh).toHaveLength(1);
    expect(mayChu.lenh[0].data).toHaveProperty("loss_reason_code");
    expect(mayChu.lenh[0].data).not.toHaveProperty("loss_reason_note");
  });

  it("đổi kết quả ở giây thứ ba: giây thứ năm chưa lưu, giây thứ tám lưu kết quả sau, không kèm lý do cũ", async () => {
    await mo(1);
    chon("Chưa quan tâm");
    chonLyDo("Học phí");
    await troi(3000);
    chon("Đồng ý tư vấn");
    await troi(2500);
    expect(mayChu.lenh).toHaveLength(0);
    await troi(2500);

    expect(lenh()).toEqual([[1, "sts06"]]);
    expect(mayChu.lenh[0].data).not.toHaveProperty("loss_reason_code");
    expect(mayChu.lenh[0].data).not.toHaveProperty("loss_reason_note");
  });
});

// ---------------------------------------------------------------------------
// Lưu hỏng, lưu chồng nhau
// ---------------------------------------------------------------------------

const CAU_HONG = "Chưa lưu được tư vấn cho Học viên A";
const loiBiTuChoi = () => loiMayChu(409, "Lead đã chuyển cho cán bộ khác");

/** Gửi lượt tư vấn của lead 1 rồi sang lead 2; lệnh còn đang chờ trả lời. */
async function guiRoiSangLeadKhac() {
  const man = await mo(1);
  ghi("nội dung quan trọng");
  chon("Hẹn gọi lại");
  await man.sang(2);
  await troi(5000);
  expect(mayChu.lenh).toHaveLength(1);
  return man;
}

async function luuHongSauKhiRoi(loi: unknown) {
  const man = await guiRoiSangLeadKhac();
  mayChu.lenh[0].hong(loi);
  await troi(50);
  return man;
}

async function voiKhayChep(viec: (chep: ReturnType<typeof vi.fn>) => Promise<void>) {
  const chep = vi.fn(async (_chu: string) => undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: chep } });
  try {
    await viec(chep);
  } finally {
    Reflect.deleteProperty(navigator, "clipboard");
  }
}

describe("kết quả của lệnh lưu", () => {
  it("giữ hẹn mà người khác vừa huỷ: máy chủ từ chối, chữ còn nguyên, form thấy hẹn hiện tại rồi lưu lại được", async () => {
    const hen = new Date(Date.now() + 86_400_000).toISOString();
    henTrenMayChu[1] = hen;
    await mo(1);
    ghi("khách hỏi học phí");
    fireEvent.click(screen.getByRole("button", { name: "Giữ giờ hẹn này" }));
    chon("Đồng ý tư vấn");
    henTrenMayChu[1] = null; // người khác huỷ, màn hình này chưa biết
    bamLuuNgay();
    await troi(20);
    expect(mayChu.lenh[0].data).toMatchObject({ scheduled_at: hen, keep_appointment: true });

    mayChu.lenh[0].hong(loiMayChu(409, "Giờ hẹn bạn chọn giữ không còn nữa."));
    await troi(400);
    expect(o(1)).toMatchObject({ phase: "failed", notes: "khách hỏi học phí", uncertainSince: null });
    expect(screen.getByText(/^Hẹn bạn chọn giữ không còn nữa\./)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Không giữ hẹn" }));
    bamLuuNgay();
    await troi(20);
    expect(mayChu.lenh).toHaveLength(2);
    expect(mayChu.lenh[1].data).toMatchObject({ notes: "khách hỏi học phí", scheduled_at: null });
    expect(mayChu.lenh[1].data).not.toHaveProperty("keep_appointment");
  });

  it("hỏng sau khi rời lead: nội dung còn, câu báo có tên và lý do máy chủ, không tự tắt", async () => {
    const man = await luuHongSauKhiRoi(loiMayChu(409, "Lead đã chuyển cho cán bộ khác"));
    expect(o(1)).toMatchObject({ phase: "failed", notes: "nội dung quan trọng" });

    await troi(60_000);
    expect(screen.getByText("Chưa lưu được tư vấn cho Học viên A")).toBeInTheDocument();
    expect(screen.getByText("Lead đã chuyển cho cán bộ khác")).toBeInTheDocument();
    expect(mayChu.lenh).toHaveLength(1);

    await man.sang(1);
    expect(oGhiChu().value).toBe("nội dung quan trọng");
    expect(oGhiChu()).toBeEnabled();
  });

  it("Sao chép ghi chú: chép đúng chữ và không đóng câu báo", async () => {
    await voiKhayChep(async (chep) => {
      await luuHongSauKhiRoi(loiMayChu(409, "Lead đã chuyển cho cán bộ khác"));
      fireEvent.click(screen.getByRole("button", { name: "Sao chép ghi chú" }));
      await troi(1000);
      expect(chep).toHaveBeenCalledWith("nội dung quan trọng");
      expect(screen.getByText("Đã sao chép ghi chú")).toBeInTheDocument();
      expect(screen.getByText("Chưa lưu được tư vấn cho Học viên A")).toBeInTheDocument();
    });
  });

  it("Bỏ nội dung: ô bị xoá, câu báo đóng, trình duyệt không hỏi khi rời trang nữa", async () => {
    await luuHongSauKhiRoi(loiMayChu(409, "Lead đã chuyển cho cán bộ khác"));
    expect(hoiKhiRoiTrang()).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    await troi(1000);
    // Một cú chạm nhầm không được làm mất ghi chú.
    expect(o(1)?.notes).toBe("nội dung quan trọng");
    expect(screen.getByText(CAU_HONG)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bấm lần nữa để bỏ" }));
    await troi(1000);

    expect(o(1)).toBeUndefined();
    expect(screen.queryByText("Chưa lưu được tư vấn cho Học viên A")).toBeNull();
    expect(hoiKhiRoiTrang()).toBe(false);
  });

  it("Bỏ nội dung của lượt cũ không xoá được lượt đang ghi mới", async () => {
    const man = await luuHongSauKhiRoi(loiMayChu(409, "Lead đã chuyển cho cán bộ khác"));
    await man.sang(1);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    await troi(600);
    const nutBoCu = screen.getByRole("button", { name: "Bấm lần nữa để bỏ" });
    await act(async () => {
      chon("Đồng ý tư vấn");
      fireEvent.click(nutBoCu);
    });

    expect(o(1)).toMatchObject({ phase: "counting", notes: "nội dung quan trọng" });
  });

  it("ghi chú được sửa sau lần bấm «Bỏ nội dung» đầu: hỏi lại từ đầu, chưa bỏ gì", async () => {
    const man = await luuHongSauKhiRoi(loiBiTuChoi());
    await man.sang(1);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    await troi(600);
    ghi("nội dung quan trọng, vừa gõ thêm");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));

    expect(o(1)?.notes).toBe("nội dung quan trọng, vừa gõ thêm");
    expect(nut("Bấm lần nữa để bỏ")).toBeInTheDocument();
  });

  it("lời xác nhận bỏ tự hết hiệu lực", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    await troi(6000);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }));
    expect(o(1)).toBeDefined();
  });

  // Mỗi cú chạm trên máy cảm ứng có thể mang `detail` là 1, nên không phân biệt được bằng `detail`.
  it("chạm đúp hay chạm dồn «Bỏ nội dung» bao lâu cũng không bỏ; ngừng tay rồi bấm mới bỏ", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    fireEvent.click(screen.getByRole("button", { name: "Bỏ nội dung" }), { detail: 1 });
    for (let lan = 0; lan < 8; lan += 1) {
      await troi(300);
      fireEvent.click(screen.getByRole("button", { name: "Bấm lần nữa để bỏ" }), { detail: 1 });
    }
    expect(o(1)?.notes).toBe("nội dung quan trọng");

    await troi(600);
    fireEvent.click(screen.getByRole("button", { name: "Bấm lần nữa để bỏ" }), { detail: 1 });
    expect(o(1)).toBeUndefined();
  });

  it("giữ phím Enter trên «Bỏ nội dung»: nhịp lặp bị nuốt, kể cả nhịp đầu tới sau cả giây", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    // Trình duyệt sinh cú click từ phím Enter, trừ khi phím bị chặn.
    const phimEnter = (repeat: boolean) => {
      const nutBo = screen.getByRole("button", { name: /^(Bỏ nội dung|Bấm lần nữa để bỏ)$/ });
      if (fireEvent.keyDown(nutBo, { key: "Enter", repeat })) fireEvent.click(nutBo, { detail: 0 });
    };
    phimEnter(false);
    expect(nut("Bấm lần nữa để bỏ")).toBeInTheDocument();
    for (let nhip = 0; nhip < 3; nhip += 1) {
      await troi(1000);
      phimEnter(true);
    }
    expect(o(1)?.notes).toBe("nội dung quan trọng");

    phimEnter(false);
    expect(o(1)).toBeUndefined();
  });

  it("thoát phiên khi còn câu báo hỏng: câu báo có tên lead cũng đóng theo", async () => {
    await luuHongSauKhiRoi(loiMayChu(409, "Lead đã chuyển cho cán bộ khác"));
    act(() => clearClientAuthState());
    await troi(1000);

    expect(screen.queryByText(/Học viên A/)).toBeNull();
  });

  it("mất mạng khi đang gửi: câu báo nói phải xem dòng thời gian trước khi lưu lại", async () => {
    await luuHongSauKhiRoi(new AxiosError("Network Error", AxiosError.ERR_NETWORK));

    expect(screen.getByText("Chưa rõ đã lưu tư vấn cho Học viên A hay chưa")).toBeInTheDocument();
    expect(screen.getByText(/Xem dòng thời gian của lead trước khi lưu lại/)).toBeInTheDocument();
    expect(o(1)?.phase).toBe("failed");
  });

  it("máy chủ lỗi giữa chừng: form và câu báo cùng nói chưa rõ, nút ghi «Vẫn lưu lại» và gửi lại được", async () => {
    const man = await luuHongSauKhiRoi(loiMayChu(500, "Lỗi hệ thống"));
    expect(screen.getByText("Chưa rõ đã lưu tư vấn cho Học viên A hay chưa")).toBeInTheDocument();
    await man.sang(1);

    expect(
      screen.getByText(/Chưa rõ đã lưu hay chưa, hãy xem dòng thời gian trước khi lưu lại/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Chưa lưu được/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Lưu ngay/ })).toBeNull();
    bamVanLuuLai();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
    expect(mayChu.lenh[1].data.notes).toBe("nội dung quan trọng");
  });

  // Hai lần hỏi trạng thái mạng không thấy được khoảng giữa: mạng có thể về đủ lâu để lệnh đi rồi mất lại.
  it.each([
    ["mất mạng ở cả lúc gửi lẫn lúc hỏng", [false, false]],
    ["mạng về giữa chừng", [false, true]],
    ["mất mạng sau khi đã gửi", [true, false]],
  ])("%s: không có câu trả lời thì luôn là chưa rõ", async (_ten, [mangLucGui, mangLucHong]) => {
    const mang = vi.spyOn(navigator, "onLine", "get").mockReturnValue(mangLucGui);
    const man = await guiRoiSangLeadKhac();
    mang.mockReturnValue(mangLucHong);
    mayChu.lenh[0].hong(new AxiosError("Network Error", AxiosError.ERR_NETWORK));
    await troi(50);
    await man.sang(1);

    expect(o(1)?.failure?.uncertain).toBe(true);
    expect(screen.queryByText(/Chưa lưu được/)).toBeNull();
    expect(screen.queryAllByText(/Chưa rõ đã lưu/).length).toBeGreaterThan(0);
  });

  it("trình duyệt báo mất mạng suốt mà máy chủ vẫn trả lời 500: lệnh đã tới nơi, nên là chưa rõ", async () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    const man = await luuHongSauKhiRoi(loiMayChu(500, "Lỗi hệ thống"));
    await man.sang(1);

    expect(o(1)?.failure?.uncertain).toBe(true);
    expect(screen.queryByText(/Chưa lưu được/)).toBeNull();
    expect(screen.queryByText(/Mất kết nối/)).toBeNull();
  });

  it("trình duyệt đang báo mất mạng: gửi và báo ngay, không treo lệnh để tự gửi về sau", async () => {
    await mo(1);
    act(() => onlineManager.setOnline(false));
    chon("Hẹn gọi lại");
    await troi(5000);

    expect(mayChu.lenh).toHaveLength(1);
    mayChu.lenh[0].hong(new AxiosError("Network Error", AxiosError.ERR_NETWORK));
    await troi(50);
    expect(o(1)?.phase).toBe("failed");
  });

  it("hai lead lưu chồng nhau, lượt đầu trả lời sau: cả hai ô được dọn", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    bamLuuNgay();
    await man.sang(2);
    chon("Đồng ý tư vấn");
    bamLuuNgay();
    await troi(50);
    expect(lenh()).toEqual([
      [1, "sts05"],
      [2, "sts06"],
    ]);

    mayChu.lenh[1].xong();
    await troi(50);
    expect(o(2)).toBeUndefined();
    expect(o(1)?.phase).toBe("saving");
    mayChu.lenh[0].xong();
    await troi(50);
    expect(useConsultationDraftStore.getState().drafts).toEqual({});
  });

  it("hai lead lưu chồng nhau, lượt đầu hỏng: vẫn có câu báo đúng tên và giữ ô", async () => {
    const man = await mo(1);
    chon("Hẹn gọi lại");
    bamLuuNgay();
    await man.sang(2);
    chon("Đồng ý tư vấn");
    bamLuuNgay();
    await troi(50);
    mayChu.lenh[1].xong();
    await troi(50);
    mayChu.lenh[0].hong(loiMayChu(400, "Không chuyển được trạng thái"));
    await troi(50);

    expect(screen.getByText("Chưa lưu được tư vấn cho Học viên A")).toBeInTheDocument();
    expect(o(1)?.phase).toBe("failed");
    expect(o(2)).toBeUndefined();
  });

  it("máy chủ lưu nhưng không đổi trạng thái: có cảnh báo kèm tên lead", async () => {
    await mo(1);
    chon("Hẹn gọi lại");
    bamLuuNgay();
    await troi(50);
    mayChu.lenh[0].xong({
      status_updated: false,
      terminal_guard_reason: "Lead đã ngừng tư vấn, chỉ ghi nhật ký",
    });
    await troi(50);

    expect(
      screen.getByText("Học viên A: Lead đã ngừng tư vấn, chỉ ghi nhật ký")
    ).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// Câu báo hỏng theo kho, không theo khung
// ---------------------------------------------------------------------------

describe("câu báo hỏng sống theo ô trong kho", () => {
  it("khung bị gỡ trước lúc dọn phiên: ô mất thì câu báo có tên lead cũng đóng", async () => {
    const man = await luuHongSauKhiRoi(loiBiTuChoi());
    await man.sang(null, { goKhung: true });
    expect(screen.getByText(CAU_HONG)).toBeInTheDocument();
    act(() => clearClientAuthState());
    await troi(1000);

    expect(screen.queryByText(/Học viên A/)).toBeNull();
  });

  it("khung gắn lại khi ô vẫn hỏng: còn đúng một câu báo, kể cả khi người dùng đã đóng nó", async () => {
    const man = await luuHongSauKhiRoi(loiBiTuChoi());
    await man.sang(null, { goKhung: true });
    await man.sang(2);
    await troi(1000);
    expect(screen.getAllByText(CAU_HONG)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Close toast" }));
    await troi(1000);
    expect(screen.queryByText(CAU_HONG)).toBeNull();
    await man.sang(null, { goKhung: true });
    await man.sang(2);
    await troi(1000);
    expect(screen.getAllByText(CAU_HONG)).toHaveLength(1);
  });

  it("lệnh hỏng về lúc khung đang bị gỡ: vẫn báo, nội dung còn", async () => {
    const man = await guiRoiSangLeadKhac();
    await man.sang(null, { goKhung: true });
    mayChu.lenh[0].hong(loiBiTuChoi());
    await troi(50);

    expect(screen.getByText(CAU_HONG)).toBeInTheDocument();
    expect(o(1)).toMatchObject({ phase: "failed", notes: "nội dung quan trọng" });
  });

  it("lệnh hỏng về sau khi đã thoát phiên: im lặng, không để lại tên lead", async () => {
    await guiRoiSangLeadKhac();
    act(() => clearClientAuthState());
    mayChu.lenh[0].hong(loiBiTuChoi());
    await troi(1000);

    expect(screen.queryByText(/Học viên A/)).toBeNull();
  });

  it.each<[string, () => void]>([
    ["đã thoát phiên", () => clearClientAuthState()],
    ["đã sang người khác mà kho chưa dọn", () => useAuthStore.setState({ user: nguoi(8) })],
  ])("lệnh thành công về sau khi %s: không câu nào in tên lead", async (_ten, doi) => {
    await guiRoiSangLeadKhac();
    act(doi);
    mayChu.lenh[0].xong({
      status_updated: false,
      terminal_guard_reason: "Lead đã ngừng tư vấn, chỉ ghi nhật ký",
    });
    await troi(1000);

    expect(screen.queryByText(/Học viên A/)).toBeNull();
    expect(screen.queryByText(/Ghi nhận tư vấn thành công/)).toBeNull();
    expect(o(1)).toBeUndefined();
  });

  it("đổi người khi kho chưa dọn: câu của người trước đóng; người ấy trở lại thì thấy lại", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    act(() => useAuthStore.setState({ user: nguoi(8) }));
    await troi(1000);
    expect(screen.queryByText(CAU_HONG)).toBeNull();

    act(() => useAuthStore.setState({ user: nguoi(7) }));
    await troi(1000);
    expect(screen.getAllByText(CAU_HONG)).toHaveLength(1);
  });

  it("ô không còn mà nút chưa kịp biến mất: «Sao chép ghi chú» không chép gì", async () => {
    await voiKhayChep(async (chep) => {
      await luuHongSauKhiRoi(loiBiTuChoi());
      const nutChep = screen.getByRole("button", { name: "Sao chép ghi chú" });
      await act(async () => {
        clearClientAuthState();
        fireEvent.click(nutChep);
      });
      await troi(50);

      expect(chep).not.toHaveBeenCalled();
    });
  });
});

// ---------------------------------------------------------------------------
// Thông báo xếp chồng
// ---------------------------------------------------------------------------

/**
 * Nội dung của thông báo phía sau chỉ trong suốt chứ không mất: nút của nó đè lên trang và nhận cú chạm nhắm vào nút "Gọi". Luật
 * nằm ở CSS, nên các ca dưới nạp ĐÚNG tệp CSS của ứng dụng rồi hỏi kiểu đã tính trên nút sonner sinh ra.
 */
describe("thông báo xếp chồng: phần không nhìn thấy không nhận chạm", () => {
  const THU_MUC = path.resolve(__dirname, "../../styles");
  let kieu: HTMLStyleElement;
  beforeEach(() => {
    kieu = document.createElement("style");
    // Lớp Tailwind mà `Providers` gắn cho nút: chính nó bật lại chạm trên nút của thông báo ẩn, nên phải có mặt ở đây. Đặt TRƯỚC
    // tệp luật vì jsdom lấy luật đứng sau, không xét `!important`.
    kieu.textContent =
      ".pointer-events-auto { pointer-events: auto; }\n" +
      fs.readFileSync(path.join(THU_MUC, "toasts.css"), "utf8");
    document.head.appendChild(kieu);
  });
  afterEach(() => {
    kieu.remove();
    document.body.style.pointerEvents = "";
  });

  const nhanCham = (dich: Element) => getComputedStyle(dich).pointerEvents !== "none";
  const nutNhanCham = (ten: string) => nhanCham(screen.getByRole("button", { name: ten }));
  const hienThem = async (chu = "Thông báo khác") => {
    let ma: string | number = "";
    act(() => void (ma = toast.success(chu, { duration: Infinity })));
    await troi(500);
    return ma;
  };

  it("tệp luật được nạp cùng CSS chung của ứng dụng", () => {
    const chung = fs.readFileSync(path.join(THU_MUC, "globals.css"), "utf8");
    expect(chung).toMatch(/^@import "\.\/toasts\.css";$/m);
  });

  it.each([
    [
      "câu lưu hỏng",
      () => luuHongSauKhiRoi(loiBiTuChoi()),
      CAU_HONG,
      ["Bỏ nội dung", "Sao chép ghi chú"],
    ],
    [
      "câu «Sẽ lưu»",
      async () => {
        const man = await mo(1);
        chon("Hẹn gọi lại");
        await man.sang(2);
      },
      "Sẽ lưu «Hẹn gọi lại» cho Học viên A",
      ["Huỷ"],
    ],
  ] as Array<[string, () => Promise<unknown>, string, string[]]>)(
    "%s bị thông báo khác che: chữ và nút không nhận chạm; thông báo kia đi hoặc chồng xoè ra thì nhận lại",
    async (_ten, dung, cau, cacNut) => {
      await dung();
      const doc = () => [nhanCham(screen.getByText(cau)), ...cacNut.map(nutNhanCham)];
      const tatCa = (giaTri: boolean) => [giaTri, ...cacNut.map(() => giaTri)];
      expect(doc()).toEqual(tatCa(true));

      const maKhac = await hienThem();
      expect(doc()).toEqual(tatCa(false));

      const khungThongBao = document.querySelector("[data-sonner-toaster]")!;
      fireEvent.mouseMove(khungThongBao);
      await troi(50);
      expect(doc()).toEqual(tatCa(true));
      fireEvent.mouseLeave(khungThongBao);
      await troi(50);
      expect(doc()).toEqual(tatCa(false));

      act(() => void toast.dismiss(maKhac));
      await troi(600);
      expect(doc()).toEqual(tatCa(true));
    }
  );

  it("thông báo đang mờ dần: nút không nhận chạm, nền vẫn nhận để cú chạm đúp không xuyên xuống nền khung", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    const nutChep = screen.getByRole("button", { name: "Sao chép ghi chú" });
    const thongBao = nutChep.closest("[data-sonner-toast]")!;
    expect(nhanCham(nutChep)).toBe(true);

    act(() => void toast.dismiss());
    await troi(40);
    expect(thongBao).toBeInTheDocument();
    expect(thongBao).toHaveAttribute("data-removed", "true");
    expect(nhanCham(nutChep)).toBe(false);
    expect(nhanCham(thongBao)).toBe(true);
  });

  it("thông báo bị đẩy ra ngoài số được hiện: nút vẫn tắt dù chồng đang xoè", async () => {
    await luuHongSauKhiRoi(loiBiTuChoi());
    for (const chu of ["Một", "Hai", "Ba"]) await hienThem(chu);
    fireEvent.mouseMove(document.querySelector("[data-sonner-toaster]")!);
    await troi(50);

    const thongBao = screen.getByText(CAU_HONG).closest("[data-sonner-toast]")!;
    expect(thongBao).toHaveAttribute("data-visible", "false");
    expect(thongBao).toHaveAttribute("data-expanded", "true");
    expect(nutNhanCham("Bỏ nội dung")).toBe(false);
  });

  it("khung trượt tắt chuột cả trang: thông báo ở trước vẫn nhận chạm cả phần chữ", async () => {
    document.body.style.pointerEvents = "none";
    await luuHongSauKhiRoi(loiBiTuChoi());
    const chu = screen.getByText(CAU_HONG);
    expect(getComputedStyle(chu.closest("[data-sonner-toast]")!).pointerEvents).toBe("auto");
    expect(nhanCham(chu)).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Đúng người đang đăng nhập
// ---------------------------------------------------------------------------

describe("lưới nút kết quả", () => {
  it("chia cột theo khung chứa, chữ xuống dòng chứ không cắt", async () => {
    await mo(1);
    const nutChon = nutKetQua("Hẹn gọi lại");
    const luoi = nutChon.parentElement!;
    expect(luoi).toHaveClass("outcome-grid");
    expect(luoi.parentElement).toHaveClass("outcome-grid-frame");
    expect(nutChon).toHaveTextContent(/^Hẹn gọi lại$/);
    expect(nutChon.querySelector(".truncate")).toBeNull();

    // jsdom không dựng bố cục: bề rộng thật đo trên trình duyệt, ở đây chỉ giữ chỗ nối tới tệp luật.
    const thuMuc = path.resolve(__dirname, "../../styles");
    expect(fs.readFileSync(path.join(thuMuc, "globals.css"), "utf8")).toMatch(
      /^@import "\.\/outcome-grid\.css";$/m
    );
    const luat = fs
      .readFileSync(path.join(thuMuc, "outcome-grid.css"), "utf8")
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\s+/g, " ")
      .trim();
    expect(luat).toBe(
      ".outcome-grid-frame { container-type: inline-size; } " +
        ".outcome-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.5rem; } " +
        "@container (min-width: 30rem) { " +
        ".outcome-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }"
    );
    // Một từ dài hơn cả nút vẫn phải xuống dòng.
    expect(within(nutChon).getByText("Hẹn gọi lại")).toHaveClass("[overflow-wrap:anywhere]");
  });
});

describe("chỉ của người đang đăng nhập", () => {
  it("đổi người dùng: người sau không thấy nội dung của người trước", async () => {
    await mo(1);
    ghi("ghi chú của người 7");
    act(() => useAuthStore.setState({ user: nguoi(8) }));
    await troi(50);
    expect(oGhiChu().value).toBe("");

    ghi("ghi chú của người 8");
    expect(o(1, 7)?.notes).toBe("ghi chú của người 7");
    expect(o(1, 8)?.notes).toBe("ghi chú của người 8");
  });

  it("kho còn ô đang đếm của người khác: không đường nào gửi", async () => {
    const man = await mo(1);
    ghi("của người 7");
    chon("Hẹn gọi lại");
    await man.sang(2);
    act(() => useAuthStore.setState({ user: nguoi(8) }));
    await troi(500);
    expect(screen.queryByText(/^Sẽ lưu «/)).toBeNull();
    act(() => requestSaveNow(consultationDraftKey(7, 1)));
    await troi(10_000);

    expect(mayChu.lenh).toHaveLength(0);
    expect(o(1, 7)?.phase).toBe("counting");
  });

  it("người vừa đổi mà cây chưa vẽ lại: phép so người dùng tại lúc gửi vẫn chặn", async () => {
    await mo(1);
    chon("Hẹn gọi lại");
    await act(async () => {
      queryClient.setQueryData(AUTH_ME_QUERY_KEY, nguoi(8));
      vi.setSystemTime(Date.now() + 6000);
      requestSaveNow(consultationDraftKey(7, 1));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await troi(6000);

    expect(mayChu.lenh).toHaveLength(0);
  });

  it.each([
    ["đồng hồ tới giờ", () => troi(5000)],
    ["bấm Lưu ngay", async () => bamLuuNgay()],
  ])("tab khác vừa đăng nhập người khác, %s: không gửi, ghi chú còn, có câu báo", async (_ten, lam) => {
    await mo(1);
    ghi("của người 7");
    chon("Hẹn gọi lại");
    localStorage.setItem(LOGIN_EPOCH_KEY, JSON.stringify({ e: "moi", u: 8 }));
    await lam();
    await troi(50);

    expect(mayChu.lenh).toHaveLength(0);
    // Không gửi được nữa thì không hứa: ô về "đang ghi", kết quả đã chọn còn nguyên.
    expect(o(1)).toMatchObject({ phase: "editing", saveAt: null, outcome: { id: "sts05" } });
    expect(screen.queryByText(/^Sẽ lưu/)).toBeNull();
    expect(screen.getByText(/^Chưa lưu:$/)).toBeInTheDocument();
    expect(o(1)?.notes).toBe("của người 7");
    expect(
      screen.getByText("Chưa lưu: trình duyệt này đã đăng nhập tài khoản khác")
    ).toBeInTheDocument();
  });

  it.each([
    ["đúng người này", JSON.stringify({ e: "a", u: 7 })],
    ["không ghi là ai", JSON.stringify({ e: "a", u: null })],
    ["đọc ra rác", "{hỏng"],
    ["chưa có dữ liệu", null],
  ])("dấu đăng nhập của trình duyệt %s: vẫn gửi như thường", async (_ten, dau) => {
    if (dau !== null) localStorage.setItem(LOGIN_EPOCH_KEY, dau);
    await mo(1);
    chon("Hẹn gọi lại");
    await troi(5000);

    expect(lenh()).toEqual([[1, "sts05"]]);
  });

  it("tab khác vừa đổi phiên mà trình duyệt chưa công bố: lệnh mang theo người đã ghi, máy chủ từ chối thì là chắc chưa lưu", async () => {
    // Mọi dấu ở phía trình duyệt vẫn nói là người 7: chỉ máy chủ thấy cookie của ai.
    localStorage.setItem(LOGIN_EPOCH_KEY, JSON.stringify({ e: "cu", u: 7 }));
    await mo(1);
    ghi("của người 7");
    chon("Hẹn gọi lại");
    await troi(5000);
    expect(mayChu.lenh.map((l) => l.nguoiGui)).toEqual([7]);

    const cau = "Trình duyệt này đã đăng nhập tài khoản khác nên lệnh không được thực hiện.";
    mayChu.lenh[0].hong(loiMayChu(409, cau));
    await troi(50);
    expect(o(1)).toMatchObject({ phase: "failed", notes: "của người 7", uncertainSince: null });
    expect(screen.getByText("Chưa lưu được tư vấn cho Học viên A")).toBeInTheDocument();
    expect(screen.getByText(cau)).toBeInTheDocument();
  });

  it("chưa biết ai đăng nhập: nút kết quả và ô ghi chú bị khoá", async () => {
    useAuthStore.setState({ user: null, isAuthenticated: false });
    await mo(1);
    chon("Hẹn gọi lại");
    await troi(10_000);

    expect(nutKetQua("Hẹn gọi lại")).toBeDisabled();
    expect(oGhiChu()).toBeDisabled();
    expect(useConsultationDraftStore.getState().drafts).toEqual({});
    expect(mayChu.lenh).toHaveLength(0);
  });

  it("thoát phiên khi đang đếm: kho rỗng, không gửi, thông báo đóng", async () => {
    const man = await mo(1);
    ghi("riêng tư");
    chon("Hẹn gọi lại");
    await man.sang(2);
    act(() => clearClientAuthState());
    await troi(10_000);

    expect(useConsultationDraftStore.getState().drafts).toEqual({});
    expect(mayChu.lenh).toHaveLength(0);
    expect(screen.queryByText(/^Sẽ lưu «/)).toBeNull();
  });

  it("cờ chặn của phiên đã bật mà kho còn ô: không gửi và trình duyệt không hỏi", async () => {
    await mo(1);
    ghi("còn trong kho");
    chon("Hẹn gọi lại");
    await troi(20);
    expect(hoiKhiRoiTrang()).toBe(true);

    setApiLoggedOut(true);
    await troi(10_000);
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(0);
    expect(hoiKhiRoiTrang()).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Cảnh báo rời trang
// ---------------------------------------------------------------------------

describe("cảnh báo rời trang", () => {
  it("chỉ hỏi khi còn nội dung chưa lưu, kể cả khi đang mở lead khác", async () => {
    const man = await mo(1);
    expect(hoiKhiRoiTrang()).toBe(false);
    ghi("chưa lưu");
    await man.sang(2);
    expect(hoiKhiRoiTrang()).toBe(true);

    await man.sang(1);
    ghi("");
    await troi(20);
    expect(o(1)).toBeUndefined();
    expect(hoiKhiRoiTrang()).toBe(false);
  });

  it("máy chủ buộc đổi mật khẩu nên trang bị chuyển đi: không hỏi", async () => {
    await mo(1);
    ghi("đang ghi dở");
    expect(hoiKhiRoiTrang()).toBe(true);
    markLeavingByForce();
    expect(hoiKhiRoiTrang()).toBe(false);

    // Một màn khác vẫn hỏi và người dùng chọn ở lại: trang còn nguyên, nên cảnh báo phải trở lại.
    await troi(1);
    expect(hoiKhiRoiTrang()).toBe(true);
  });

  it("bấm nút Gọi (liên kết tel:) thì không hỏi, và chỉ bỏ qua cho đúng cú bấm đó", async () => {
    await mo(1);
    ghi("đang gọi");
    const lienKet = document.createElement("a");
    lienKet.href = "tel:0900000000";
    const chu = lienKet.appendChild(document.createElement("span"));
    document.body.appendChild(lienKet);
    try {
      // Trình duyệt phát `beforeunload` ngay trong lúc xử lý cú bấm.
      let trongLucBam: boolean | undefined;
      lienKet.addEventListener("click", (e) => {
        e.preventDefault();
        trongLucBam = hoiKhiRoiTrang();
      });
      fireEvent.click(chu);
      expect(trongLucBam).toBe(false);
      await troi(1);
      expect(hoiKhiRoiTrang()).toBe(true);
    } finally {
      lienKet.remove();
    }
  });
});
