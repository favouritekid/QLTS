/**
 * Lượt "chưa rõ đã lưu hay chưa": máy chủ có thể ĐÃ ghi, nên gửi lại là ghi trùng. Hai lời hứa được giữ ở đây, đo bằng bộ lưu +
 * form + dòng thời gian thật, chỉ giả tầng gọi API và đồng hồ:
 *  - đã từng "chưa rõ" thì không gì tự gửi nữa, dù người dùng đổi kết quả, lý do hay ghi chú — chỉ cú bấm "Vẫn lưu lại";
 *  - đã dặn "xem dòng thời gian" thì dòng thời gian phải là bản đọc SAU lượt ấy, không thì nói rõ là chưa cập nhật được.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { onlineManager } from "@tanstack/react-query";
import { AxiosError, type AxiosResponse } from "axios";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface LenhLuu {
  data: Record<string, unknown>;
  tinHieu: AbortSignal | undefined;
  xong: () => void;
  hong: (loi: unknown) => void;
}
interface LuotDoc {
  xong: (dong: unknown[]) => void;
}

const mayChu = vi.hoisted(() => ({
  lenh: [] as LenhLuu[],
  /** Dòng thời gian: trả ngay, hỏng ngay, hay treo cho ca tự trả lời. */
  cheDoDoc: "duoc" as "duoc" | "hong" | "treo",
  dong: [] as unknown[],
  luotDoc: [] as LuotDoc[],
  soLanDoc: 0,
  trangThaiLead: "sts03",
  /** Danh sách kết quả của trạng thái này thì treo mãi. */
  danhSachTreo: null as string | null,
}));

vi.mock("@/lib/api/leads", async (importActual) => {
  const that = await importActual<typeof import("@/lib/api/leads")>();
  return {
    ...that,
    leadsApi: {
      ...that.leadsApi,
      getLead: async (id: number) => leadGia(id),
      getLeadTimeline: () => {
        mayChu.soLanDoc += 1;
        if (mayChu.cheDoDoc === "duoc") return Promise.resolve(mayChu.dong);
        if (mayChu.cheDoDoc === "hong") return Promise.reject(loiMayChu(503));
        return new Promise((giai) => void mayChu.luotDoc.push({ xong: giai }));
      },
      addConsultation: (
        _leadId: number,
        data: Record<string, unknown>,
        guiKem: { signal?: AbortSignal } = {}
      ) =>
        new Promise((giai, tuChoi) => {
          mayChu.lenh.push({
            data,
            tinHieu: guiKem.signal,
            xong: () =>
              giai({ consultation: { id: 1 }, status_updated: true, terminal_guard_reason: null }),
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
      getAllowedNextStatuses: (tu: string | null) =>
        tu === mayChu.danhSachTreo ? new Promise(() => undefined) : Promise.resolve(KET_QUA),
      getLossReasons: async () => LOSS_REASONS,
    },
  };
});
vi.mock("@/hooks/usePipeline", async (importActual) => ({
  ...(await importActual<typeof import("@/hooks/usePipeline")>()),
  useConsultationStatuses: () => ({ data: [] }),
}));
vi.mock("@/lib/socket/client", () => ({ socketService: { onReconnect: () => undefined } }));
vi.mock("./ConsultationDialog", () => ({ ConsultationDialog: () => null }));

import { Providers } from "@/app/providers";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useLeadTimeline } from "@/hooks/useLeads";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  consultationDraftKey,
  useConsultationDraftStore,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";
import type { TimelineItem } from "@/types/lead.types";

import { ConsultationSaveRunner } from "./ConsultationSaveRunner";
import { LeadTimelineTab } from "./LeadTimelineTab";
import { QuickConsultationSectionV2 } from "./QuickConsultationSectionV2";

const GIAI_DOAN = { id: "stg02", name: "Đang tư vấn", order: 2 };
const ketQua = (id: string, name: string, outcome_type: string) => ({
  id,
  name,
  outcome_type,
  is_final: false,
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
];
const leadGia = (id: number) => ({
  id,
  full_name: id === 1 ? "Học viên A" : "Học viên B",
  consultation_status_id: mayChu.trangThaiLead,
  consultation_status: ketQua(mayChu.trangThaiLead, "Có nhu cầu", "neutral"),
  pipeline_stage_id: GIAI_DOAN.id,
  pipeline_stage: GIAI_DOAN,
});
const luotTuVan = (id: number, ghiChu: string) => ({
  type: "consultation",
  timestamp: "2030-03-05T03:00:00Z",
  description: "Lượt tư vấn",
  data: { id, method: "phone", notes: ghiChu },
});

function loiMayChu(status: number) {
  return new AxiosError("loi", undefined, undefined, undefined, {
    status,
    data: { detail: `Lỗi ${status}` },
  } as AxiosResponse);
}

/** Trang chi tiết lead: máy chủ web gửi kèm dòng thời gian đọc sẵn, không nói đọc lúc nào. */
function DocSan({ dong }: { dong: TimelineItem[] }) {
  useLeadTimeline(1, { initialData: dong });
  return null;
}

interface TuyChonMan {
  leadId: number;
  docSan?: TimelineItem[];
  /** Hộp thoại sửa một lượt cũ đang mở, che form. */
  hopThoai?: boolean;
  /** Khung nổi nhỏ (như Trợ lý nhắc hẹn) đang mở: không che cả màn, nên không đánh dấu ẩn form. */
  khungNoi?: boolean;
}

function Man({ leadId, docSan, hopThoai = false, khungNoi = false }: TuyChonMan) {
  return (
    <Providers>
      <ConsultationSaveRunner />
      <button type="button">Nút khác của trang</button>
      <Dialog open={hopThoai}>
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>Sửa lượt tư vấn</DialogTitle>
          <textarea aria-label="Ghi chú của lượt cũ" />
        </DialogContent>
      </Dialog>
      <Popover open={khungNoi}>
        <PopoverTrigger>Trợ lý</PopoverTrigger>
        <PopoverContent>Hẹn sắp tới</PopoverContent>
      </Popover>
      {docSan && <DocSan dong={docSan} />}
      <section aria-label="form">
        <QuickConsultationSectionV2 key={leadId} leadId={leadId} />
      </section>
      <section aria-label="dòng thời gian">
        <LeadTimelineTab key={leadId} leadId={leadId} />
      </section>
    </Providers>
  );
}

/** Từng bước ngắn: React chỉ vẽ lại khi ra khỏi `act`, mà nhiều việc ở đây nối nhau qua lần vẽ. */
async function troi(ms: number) {
  for (let con = ms; con > 0; con -= 200) {
    await act(async () => void (await vi.advanceTimersByTimeAsync(Math.min(con, 200))));
  }
}

async function mo(tuyChon: Partial<TuyChonMan> = {}) {
  const man = render(<Man leadId={1} {...tuyChon} />);
  await troi(20);
  return {
    sang: async (leadId: number) => {
      man.rerender(<Man leadId={leadId} {...tuyChon} />);
      await troi(20);
    },
    hopThoai: async (hopThoai: boolean) => {
      man.rerender(<Man leadId={1} {...tuyChon} hopThoai={hopThoai} />);
      await troi(300);
    },
    khungNoi: async (khungNoi: boolean) => {
      man.rerender(<Man leadId={1} {...tuyChon} khungNoi={khungNoi} />);
      await troi(300);
    },
  };
}

const vung = (ten: "form" | "dòng thời gian") => within(screen.getByRole("region", { name: ten }));
const chon = (ten: string) =>
  fireEvent.click(screen.getByRole("button", { name: `Chuyển sang trạng thái: ${ten}` }));
const chonLyDo = (ten: string) =>
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${ten}: `) }));
const ghi = (chu: string) =>
  fireEvent.change(screen.getByLabelText("Nội dung tư vấn"), { target: { value: chu } });
const bam = (ten: string | RegExp) =>
  fireEvent.click(vung("form").getByRole("button", { name: ten }));
/** Phím tới phần tử đang có tiêu điểm; không có thì tới `body` — như trình duyệt. */
const ctrlEnter = (them: KeyboardEventInit = {}) =>
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Enter", ctrlKey: true, ...them });
const o = () => useConsultationDraftStore.getState().drafts[consultationDraftKey(7, 1)];

const CAU_CHUA_RO = /Chưa rõ đã lưu hay chưa, hãy xem dòng thời gian trước khi lưu lại/;

/** Ghi, chọn kết quả, để đồng hồ gửi, máy chủ trả 500. */
async function guiRoiGapLoi500(ghiChu = "đã hẹn chiều mai") {
  if (ghiChu) ghi(ghiChu);
  chon("Hẹn gọi lại");
  await troi(5000);
  expect(mayChu.lenh).toHaveLength(1);
  mayChu.lenh[0].hong(loiMayChu(500));
  await troi(50);
  expect(vung("form").getByText(CAU_CHUA_RO)).toBeInTheDocument();
}

beforeEach(() => {
  vi.useFakeTimers();
  mayChu.lenh.length = 0;
  mayChu.luotDoc.length = 0;
  Object.assign(mayChu, {
    cheDoDoc: "duoc",
    dong: [],
    soLanDoc: 0,
    trangThaiLead: "sts03",
    danhSachTreo: null,
  });
  useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
});

afterEach(() => {
  cleanup();
  toast.dismiss();
  act(() => void vi.runOnlyPendingTimers());
  vi.useRealTimers();
  onlineManager.setOnline(true);
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

// ---------------------------------------------------------------------------
// Không bao giờ tự gửi lại
// ---------------------------------------------------------------------------

describe("đã từng «chưa rõ» thì không gì tự gửi nữa", () => {
  it("hoàn tác, chọn lại đúng kết quả, đổi kết quả, đổi lý do, sửa ghi chú, sang lead khác: vẫn một lệnh; «Vẫn lưu lại» mới gửi", async () => {
    const man = await mo();
    await guiRoiGapLoi500();
    const buoc: Array<[string, () => unknown]> = [
      ["hoàn tác rồi chọn lại đúng kết quả", () => (bam("Hoàn tác"), chon("Hẹn gọi lại"))],
      ["chọn kết quả khác", () => chon("Đồng ý tư vấn")],
      ["chọn lý do", () => (chon("Chưa quan tâm"), chonLyDo("Học phí"))],
      ["đổi lý do", () => chonLyDo("Xa nhà")],
      ["sửa ghi chú", () => ghi("đã hẹn chiều mai, sửa chữ")],
      ["sang lead khác", () => man.sang(2)],
      ["quay lại", () => man.sang(1)],
    ];
    for (const [ten, lam] of buoc) {
      await lam();
      await troi(30_000);
      expect(mayChu.lenh, ten).toHaveLength(1);
      expect(screen.queryByText(/^Sẽ lưu/), ten).toBeNull();
    }

    expect(vung("form").getByText(CAU_CHUA_RO)).toBeInTheDocument();
    bam(/Vẫn lưu lại/);
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
    expect(mayChu.lenh[1].data).toMatchObject({
      status_id: "sts08",
      loss_reason_code: "LOCATION_FAR",
      notes: "đã hẹn chiều mai, sửa chữ",
    });
    mayChu.lenh[1].xong();
    await troi(50);
    expect(o()).toBeUndefined();
  });

  it("không có ghi chú: hoàn tác làm ô trống trơn mà vẫn nhớ là chưa rõ", async () => {
    await mo();
    await guiRoiGapLoi500("");
    bam("Hoàn tác");
    await troi(1000);
    chon("Hẹn gọi lại");
    await troi(30_000);

    expect(mayChu.lenh).toHaveLength(1);
    expect(vung("form").getByText(CAU_CHUA_RO)).toBeInTheDocument();
  });

  it("gửi lại bị từ chối (409): lần này chắc chưa lưu, nhưng lần trước vẫn chưa rõ", async () => {
    await mo();
    await guiRoiGapLoi500();
    bam(/Vẫn lưu lại/);
    await troi(50);
    mayChu.lenh[1].hong(loiMayChu(409));
    // Câu báo của lần trước cần một nhịp để đóng hẳn.
    await troi(1000);

    expect(vung("form").getByText(CAU_CHUA_RO)).toBeInTheDocument();
    // Câu báo và form nói cùng một điều, kèm lý do của lần vừa bị từ chối.
    expect(screen.getByText("Chưa rõ đã lưu tư vấn cho Học viên A hay chưa")).toBeInTheDocument();
    expect(screen.getByText(/Lỗi 409/)).toHaveTextContent(/dòng thời gian/);
    expect(screen.queryByText(/Chưa lưu được/)).toBeNull();
    chon("Đồng ý tư vấn");
    await troi(30_000);
    expect(mayChu.lenh).toHaveLength(2);
  });

  it("bỏ nội dung ngay trong form: hết cờ, lượt sau lại tự lưu như thường", async () => {
    await mo();
    await guiRoiGapLoi500();
    bam("Bỏ nội dung");
    await troi(1000);
    expect(o()).toBeDefined();
    bam("Bấm lần nữa để bỏ");
    expect(o()).toBeUndefined();

    chon("Đồng ý tư vấn");
    await troi(5000);
    expect(mayChu.lenh).toHaveLength(2);
  });

  it("giữ Ctrl+Enter: phím lặp không tự gửi lại lượt vừa chưa rõ; bấm lại thì gửi", async () => {
    await mo();
    ghi("đã hẹn");
    chon("Hẹn gọi lại");
    ctrlEnter();
    await troi(200);
    mayChu.lenh[0].hong(loiMayChu(500));
    // Nhịp lặp đầu của phím giữ có thể tới sau hơn nửa giây, trông như một cú bấm riêng.
    await troi(700);
    for (let lan = 0; lan < 20; lan += 1) {
      ctrlEnter({ repeat: true });
      await troi(50);
    }
    expect(mayChu.lenh).toHaveLength(1);

    await troi(600);
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
  });

  it("bấm đúp «Lưu ngay» mà máy chủ lỗi ngay: cú thứ hai không phải là «Vẫn lưu lại»", async () => {
    await mo();
    chon("Hẹn gọi lại");
    bam(/Lưu ngay/);
    await troi(100);
    mayChu.lenh[0].hong(loiMayChu(500));
    await troi(100);
    bam(/Vẫn lưu lại/);
    await troi(50);
    expect(mayChu.lenh).toHaveLength(1);

    await troi(1000);
    bam(/Vẫn lưu lại/);
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
  });

  it("form đang quay chờ danh sách kết quả, câu cảnh báo không hiện: Ctrl+Enter không gửi", async () => {
    await mo();
    // Máy chủ thật ra đã ghi: lead đổi trạng thái nên form phải tải danh sách kết quả mới.
    mayChu.trangThaiLead = "sts05";
    mayChu.danhSachTreo = "sts05";
    ghi("đã hẹn");
    chon("Hẹn gọi lại");
    await troi(5000);
    mayChu.lenh[0].hong(loiMayChu(500));
    await troi(1000);
    expect(screen.queryByText(CAU_CHUA_RO)).toBeNull();
    ctrlEnter();
    await troi(50);

    expect(mayChu.lenh).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// Phím tắt chỉ của form đang thao tác
// ---------------------------------------------------------------------------

describe("Ctrl+Enter chỉ có tác dụng khi người dùng đang ở form", () => {
  const oHopThoai = () => screen.getByLabelText("Ghi chú của lượt cũ");

  it.each([
    ["đang gõ trong hộp thoại", () => oHopThoai().focus()],
    ["tiêu điểm rơi về trang", () => (document.activeElement as HTMLElement | null)?.blur()],
  ])("hộp thoại che form, %s: lượt chưa rõ không bị gửi lại", async (_ten, datTieuDiem) => {
    const man = await mo();
    ghi("đã hẹn");
    chon("Hẹn gọi lại");
    await man.hopThoai(true);
    await troi(5000);
    expect(mayChu.lenh).toHaveLength(1);
    mayChu.lenh[0].hong(loiMayChu(500));
    await troi(1000);

    act(datTieuDiem);
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(1);

    // Đóng hộp thoại, đã thấy cảnh báo: lại là chủ ý.
    await man.hopThoai(false);
    act(() => screen.getByLabelText("Nội dung tư vấn").focus());
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
  });

  it("đang đếm mà bấm trong hộp thoại hay ở nút khác của trang: không lưu sớm, đồng hồ vẫn chạy", async () => {
    const man = await mo();
    chon("Hẹn gọi lại");
    await man.hopThoai(true);
    act(() => oHopThoai().focus());
    ctrlEnter();
    await man.hopThoai(false);
    act(() => screen.getByRole("button", { name: "Nút khác của trang" }).focus());
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(0);

    await troi(5000);
    expect(mayChu.lenh).toHaveLength(1);
  });

  const veTrang = () => {
    act(() => (document.activeElement as HTMLElement | null)?.blur());
    expect(document.activeElement).toBe(document.body);
  };

  it("khung nổi nhỏ đang mở, tiêu điểm rơi về trang: không lưu; đóng khung thì lưu được", async () => {
    const man = await mo();
    chon("Hẹn gọi lại");
    await man.khungNoi(true);
    expect(screen.getByText("Hẹn sắp tới")).toBeInTheDocument();
    // Khác hộp thoại: khung này không để lại dấu ẩn nào trên form.
    const form = screen.getByRole("region", { name: "form" });
    expect(form.closest('[aria-hidden="true"], [inert]')).toBeNull();
    veTrang();
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(0);

    await man.khungNoi(false);
    veTrang();
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(1);
  });

  it.each([
    ["hộp thoại tự viết, không có data-state (như khung nhắc gọi lại)", { role: "alertdialog" }, 0],
    ["hộp thoại đã đóng mà còn nằm trong trang", { role: "dialog", "data-state": "closed" }, 1],
    ["hộp xác nhận đã đóng mà còn nằm trong trang", { role: "alertdialog", "data-state": "closed" }, 1],
    ["danh sách nằm sẵn trong trang", { role: "listbox" }, 1],
  ])("tiêu điểm ở trang, có %s", async (_ten, thuocTinh, soLenh) => {
    await mo();
    chon("Hẹn gọi lại");
    const khung = document.createElement("div");
    Object.entries(thuocTinh).forEach(([ten, giaTri]) => khung.setAttribute(ten, giaTri));
    document.body.append(khung);
    try {
      veTrang();
      ctrlEnter();
      await troi(50);
      expect(mayChu.lenh).toHaveLength(soLenh);
    } finally {
      khung.remove();
    }
  });

  it.each(["inert", "aria-hidden"])("form bị đánh dấu %s: không lưu; bỏ dấu thì lưu được", async (dau) => {
    await mo();
    chon("Hẹn gọi lại");
    const form = screen.getByRole("region", { name: "form" });
    form.setAttribute(dau, dau === "inert" ? "" : "true");
    veTrang();
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(0);

    form.removeAttribute(dau);
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(1);
  });

  it("tiêu điểm trong form, hoặc không ở đâu cả: lưu ngay", async () => {
    await mo();
    chon("Hẹn gọi lại");
    act(() => screen.getByLabelText("Nội dung tư vấn").focus());
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(1);
    mayChu.lenh[0].xong();
    await troi(50);

    chon("Đồng ý tư vấn");
    act(() => (document.activeElement as HTMLElement | null)?.blur());
    expect(document.activeElement).toBe(document.body);
    ctrlEnter();
    await troi(50);
    expect(mayChu.lenh).toHaveLength(2);
  });
});

// ---------------------------------------------------------------------------
// Không khoá ô mãi
// ---------------------------------------------------------------------------

describe("lệnh lưu treo thì ô không bị khoá mãi", () => {
  it("quá 30 giây không có câu trả lời: thành «chưa rõ», ô mở lại, câu trả lời muộn bị bỏ qua", async () => {
    await mo();
    ghi("đã hẹn");
    chon("Hẹn gọi lại");
    await troi(5000);
    await troi(29_000);
    expect(o()?.phase).toBe("saving");
    expect(mayChu.lenh[0].tinHieu?.aborted).toBe(false);

    await troi(1200);
    expect(o()).toMatchObject({ phase: "failed", notes: "đã hẹn", failure: { uncertain: true } });
    expect(mayChu.lenh[0].tinHieu?.aborted).toBe(true);
    expect(vung("form").getByText(CAU_CHUA_RO)).toBeInTheDocument();
    expect(screen.getByText(/Quá lâu không thấy máy chủ trả lời/)).toBeInTheDocument();
    expect(screen.getByLabelText("Nội dung tư vấn")).toBeEnabled();

    mayChu.lenh[0].xong();
    await troi(60_000);
    expect(o()?.failure?.uncertain).toBe(true);
    expect(screen.queryByText(/Ghi nhận tư vấn thành công/)).toBeNull();
    expect(mayChu.lenh).toHaveLength(1);
  });

  it("đã ghi xong mà lượt tải lại dữ liệu treo: ô mở ngay, không báo hỏng", async () => {
    await mo();
    mayChu.cheDoDoc = "treo";
    ghi("đã hẹn");
    chon("Hẹn gọi lại");
    await troi(5000);
    expect(o()?.phase).toBe("saving");
    mayChu.lenh[0].xong();
    await troi(50);

    expect(mayChu.luotDoc.length).toBeGreaterThan(0);
    expect(o()).toBeUndefined();
    expect(screen.getByLabelText<HTMLTextAreaElement>("Nội dung tư vấn").value).toBe("");
    expect(screen.getByLabelText("Nội dung tư vấn")).toBeEnabled();
    expect(screen.getByText("Ghi nhận tư vấn thành công cho Học viên A!")).toBeInTheDocument();

    await troi(60_000);
    expect(o()).toBeUndefined();
    expect(screen.queryByText(/Chưa rõ|Chưa lưu được/)).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Dòng thời gian nói thật
// ---------------------------------------------------------------------------

const CAU_CHUA_CAP_NHAT = "Chưa cập nhật được dòng thời gian";
const CAU_DU_LIEU_CU = "Chưa cập nhật được dòng thời gian, đang hiện dữ liệu cũ";
const CAU_CHUA_TAI = "Chưa tải được dòng thời gian";

describe("đã dặn xem dòng thời gian thì dòng thời gian phải nói thật", () => {
  it("tải lại hỏng: form và dòng thời gian đều nói; bấm tải lại được thì hết", async () => {
    mayChu.dong = [luotTuVan(1, "lượt cũ")];
    await mo();
    mayChu.cheDoDoc = "hong";
    await guiRoiGapLoi500();
    // Còn đang thử lại: chưa hỏng hẳn nhưng cũng chưa phải bản mới.
    expect(vung("form").getByText(CAU_CHUA_CAP_NHAT)).toBeInTheDocument();
    await troi(10_000);
    expect(vung("form").getByText(CAU_CHUA_CAP_NHAT)).toBeInTheDocument();
    expect(vung("dòng thời gian").getByText(CAU_DU_LIEU_CU)).toBeInTheDocument();
    expect(vung("dòng thời gian").getByText("lượt cũ")).toBeInTheDocument();

    mayChu.cheDoDoc = "duoc";
    mayChu.dong = [luotTuVan(2, "lượt vừa ghi"), luotTuVan(1, "lượt cũ")];
    bam("Tải lại");
    await troi(50);
    expect(vung("dòng thời gian").getByText("lượt vừa ghi")).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(CAU_CHUA_CAP_NHAT))).toBeNull();
    expect(vung("form").getByRole("button", { name: /Vẫn lưu lại/ })).toBeInTheDocument();
  });

  it("dòng thời gian tạm dừng vì mất mạng: vẫn nói chưa cập nhật; có mạng lại thì hết", async () => {
    mayChu.dong = [luotTuVan(1, "lượt cũ")];
    await mo();
    act(() => onlineManager.setOnline(false));
    await guiRoiGapLoi500();
    await troi(10_000);
    expect(vung("form").getByText(CAU_CHUA_CAP_NHAT)).toBeInTheDocument();
    expect(vung("dòng thời gian").getByText(CAU_DU_LIEU_CU)).toBeInTheDocument();

    act(() => onlineManager.setOnline(true));
    await troi(50);
    expect(screen.queryByText(new RegExp(CAU_CHUA_CAP_NHAT))).toBeNull();
  });

  it("lượt đọc phát ra TRƯỚC khi lưu mà về sau: không được coi là bản mới", async () => {
    mayChu.cheDoDoc = "treo";
    await mo();
    expect(mayChu.luotDoc).toHaveLength(1);
    await guiRoiGapLoi500();
    mayChu.luotDoc[0].xong([luotTuVan(1, "đọc từ trước")]);
    await troi(50);
    expect(vung("form").getByText(CAU_CHUA_CAP_NHAT)).toBeInTheDocument();
    expect(screen.queryByText("đọc từ trước")).toBeNull();

    expect(mayChu.luotDoc).toHaveLength(2);
    mayChu.luotDoc[1].xong([luotTuVan(2, "đọc sau lượt lưu")]);
    await troi(50);
    expect(screen.getByText("đọc sau lượt lưu")).toBeInTheDocument();
    expect(vung("form").queryByText(CAU_CHUA_CAP_NHAT)).toBeNull();
  });

  it("dữ liệu trang gửi kèm không nói đọc lúc nào: mở lại lead thì đọc lại, chưa xong thì nói chưa cập nhật", async () => {
    act(() => {
      const { selectOutcome, claimForSave, failSave } = useConsultationDraftStore.getState();
      selectOutcome(
        { userId: 7, leadId: 1, leadName: "Học viên A" },
        { id: "sts05", name: "Hẹn gọi lại", isFinal: false, asksLossReason: false, requiresLossReason: false },
        Date.now()
      );
      const daGianh = claimForSave(consultationDraftKey(7, 1), {
        trigger: "manual",
        userId: 7,
        now: Date.now(),
      })!;
      failSave(daGianh.key, daGianh.attemptId, { uncertain: true, reason: "x" }, Date.now());
    });
    await troi(1000);
    mayChu.cheDoDoc = "treo";
    await mo({ docSan: [luotTuVan(1, "bản gửi kèm") as unknown as TimelineItem] });
    expect(vung("form").getByText(CAU_CHUA_CAP_NHAT)).toBeInTheDocument();
    expect(mayChu.soLanDoc).toBe(1);

    mayChu.luotDoc[0].xong([luotTuVan(2, "bản mới")]);
    await troi(50);
    expect(screen.getByText("bản mới")).toBeInTheDocument();
    expect(vung("form").queryByText(CAU_CHUA_CAP_NHAT)).toBeNull();
  });

  it.each([
    ["máy chủ lỗi", () => void (mayChu.cheDoDoc = "hong")],
    ["mất mạng", () => onlineManager.setOnline(false)],
  ])("chưa từng tải được vì %s: không quay khung chờ mãi, không nói là chưa có hoạt động", async (_ten, lam) => {
    act(lam);
    await mo();
    await troi(10_000);
    const khung = vung("dòng thời gian");
    expect(khung.getByText(CAU_CHUA_TAI)).toBeInTheDocument();
    expect(khung.queryByText("Chưa có hoạt động nào")).toBeNull();
    expect(document.querySelectorAll('[aria-label="dòng thời gian"] .animate-pulse')).toHaveLength(0);

    mayChu.cheDoDoc = "duoc";
    act(() => onlineManager.setOnline(true));
    fireEvent.click(khung.getByRole("button", { name: /ải lại/ }));
    await troi(50);
    expect(khung.getByText("Chưa có hoạt động nào")).toBeInTheDocument();
    expect(khung.queryByText(CAU_CHUA_TAI)).toBeNull();
  });
});
