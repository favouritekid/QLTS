// @vitest-environment jsdom
/** Trang Cấu hình: định mức thôi, không có chỉ tiêu nhập học; sửa hay ngừng đều phải có lý do. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LOCAL_FALLBACK } from "@/lib/hooks/use-kpi-catalog";
import {
  callsTo,
  COVERAGE,
  coverage,
  giveReason,
  pick,
  REASON,
  refuse,
  retype,
  serve,
} from "@/test/kpi-test-helpers";
import { renderWithAppCache as render } from "@/test/utils/test-utils";
import type { KpiConfigItem } from "@/types/kpi-setup.types";
import KpiConfigPage from "./page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
// Danh sách người và đơn vị: hai hook dùng chung, đã có ca riêng.
vi.mock("@/hooks/useAdminUsers", () => ({
  useAdminUsersList: () => ({
    data: {
      users: [
        { id: 11, full_name: "Cán bộ An", email: "an@example.test", unit_id: 2 },
        { id: 12, full_name: "Cán bộ Bình", email: "binh@example.test", unit_id: null },
      ],
    },
  }),
}));
vi.mock("@/hooks/useOrganization", () => ({
  useOrganizationUnits: () => ({
    data: [
      {
        id: 1,
        name: "Trường",
        children: [
          { id: 2, name: "Đơn vị Một" },
          { id: 3, name: "Đơn vị Cũ" },
        ],
      },
    ],
  }),
}));

const LIST = "GET /api/admin/kpi-config/configs";
const CREATE = "POST /api/admin/kpi-config/configs";
const UPDATE = "PUT /api/admin/kpi-config/configs/:id";
const DELETE = "DELETE /api/admin/kpi-config/configs/:id";

const WIN_RATE: KpiConfigItem = {
  id: 5,
  kpi_code: "win_rate",
  target_value: 40,
  period_type: "monthly",
  unit_id: 2,
  officer_id: null,
  is_active: true,
  created_at: "2026-01-02T01:00:00Z",
  updated_at: "2026-01-02T01:00:00Z",
};
const WIN_RATE_LABEL = LOCAL_FALLBACK.find((m) => m.code === "win_rate")!.display_aliases.config;
const ROW = `${WIN_RATE_LABEL}, Đơn vị: Đơn vị Một`;

async function open(routes: Parameters<typeof serve>[0] = {}) {
  const calls = serve({
    "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
    [COVERAGE]: coverage(),
    [LIST]: ({ query }) =>
      query.get("is_active") === "true" ? [WIN_RATE] : [{ ...WIN_RATE, id: 6, is_active: false }],
    ...routes,
  });
  render(<KpiConfigPage />);
  await screen.findByRole("button", { name: `Sửa định mức ${ROW}` });
  return calls;
}

const save = (name: string) => screen.getByRole("button", { name });

describe("Cấu hình KPI", () => {
  beforeEach(() => vi.clearAllMocks());

  it("Quản lý chỉ xem: thấy định mức, không có nút thêm, sửa, ngừng, dùng lại", async () => {
    const user = userEvent.setup();
    serve({
      "GET /api/meta/kpi-catalog": LOCAL_FALLBACK,
      [COVERAGE]: coverage({ can_allocate: false }),
      [LIST]: ({ query }) => [{ ...WIN_RATE, is_active: query.get("is_active") === "true" }],
    });
    render(<KpiConfigPage />);
    const noWriteButton = () =>
      expect(screen.queryByRole("button", { name: /định mức/ })).not.toBeInTheDocument();
    expect(await screen.findByRole("cell", { name: WIN_RATE_LABEL })).toBeInTheDocument();
    noWriteButton();
    await user.click(screen.getByRole("switch", { name: "Xem định mức đã ngừng" }));
    expect(await screen.findByText("Đã ngừng")).toBeInTheDocument();
    noWriteButton();
  });

  it("không chọn được chỉ tiêu nhập học, và chỉ rõ nơi giao", async () => {
    const user = userEvent.setup();
    await open();
    expect(screen.getByText(/Chỉ tiêu nhập học không đặt ở đây/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await user.click(screen.getByRole("combobox", { name: "Chỉ số" }));
    const offered = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(offered).toContain(WIN_RATE_LABEL);
    expect(offered).toHaveLength(LOCAL_FALLBACK.length - 2);
    expect(offered.filter((text) => /nhập học/i.test(text ?? ""))).toEqual([]);
  });

  it("thêm cho một cán bộ: gửi cả đơn vị của người ấy, không đòi lý do", async () => {
    const user = userEvent.setup();
    const calls = await open({ [CREATE]: { ...WIN_RATE, id: 7 } });
    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await pick(user, "Chỉ số", WIN_RATE_LABEL);
    await user.type(screen.getByLabelText("Định mức"), "45.5");
    await pick(user, "Phạm vi áp dụng", "Một cán bộ");
    expect(save("Thêm")).toBeDisabled();
    await pick(user, "Cán bộ", "Cán bộ An");
    expect(screen.queryByLabelText("Lý do")).not.toBeInTheDocument();
    await user.click(save("Thêm"));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(callsTo(calls, CREATE).map((call) => call.body)).toEqual([
      {
        kpi_code: "win_rate",
        target_value: 45.5,
        period_type: "monthly",
        unit_id: 2,
        officer_id: 11,
      },
    ]);
  });

  it("người chưa thuộc đơn vị nào thì nói rõ và chưa thêm được", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await pick(user, "Chỉ số", WIN_RATE_LABEL);
    await user.type(screen.getByLabelText("Định mức"), "45");
    await pick(user, "Phạm vi áp dụng", "Một cán bộ");
    await pick(user, "Cán bộ", "Cán bộ Bình");
    expect(screen.getByText(/chưa thuộc đơn vị nào/)).toBeInTheDocument();
    expect(save("Thêm")).toBeDisabled();
  });

  it("tỷ lệ quá 100 thì báo ngay; số tư vấn thì tới 10.000", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await pick(user, "Chỉ số", WIN_RATE_LABEL);
    await user.type(screen.getByLabelText("Định mức"), "101");
    expect(screen.getByText("Nhập từ 0 tới 100.")).toBeInTheDocument();
    expect(save("Thêm")).toBeDisabled();
    await pick(user, "Chỉ số", "Tư vấn (Ngày)");
    expect(screen.queryByText("Nhập từ 0 tới 100.")).not.toBeInTheDocument();
    expect(save("Thêm")).toBeEnabled();
  });

  it("phạm vi đã có định mức thì nhắc trước khi thêm", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await pick(user, "Chỉ số", WIN_RATE_LABEL);
    await pick(user, "Phạm vi áp dụng", "Một đơn vị");
    await pick(user, "Đơn vị", "Đơn vị Một");
    expect(await screen.findByText(/Phạm vi này đã có định mức/)).toBeInTheDocument();
    await pick(user, "Đơn vị", "Trường");
    expect(screen.queryByText(/Phạm vi này đã có định mức/)).not.toBeInTheDocument();
  });

  it.each([
    ["Đơn vị Một", "nhắc trùng", 2],
    ["Đơn vị Cũ", "không nhắc", 3],
  ])("An đang ở Đơn vị Một, định mức riêng đặt ở %s: ghi rõ đơn vị, thêm nữa thì %s", async (unitName, outcome, unitId) => {
    const user = userEvent.setup();
    const own = { ...WIN_RATE, id: 8, unit_id: unitId, officer_id: 11 };
    await open({ [LIST]: [WIN_RATE, own] });
    expect(screen.getByText(`Cán bộ: Cán bộ An (${unitName})`)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Thêm định mức" }));
    await pick(user, "Chỉ số", WIN_RATE_LABEL);
    await pick(user, "Phạm vi áp dụng", "Một cán bộ");
    // Chưa chọn ai thì chưa có gì để so.
    expect(screen.queryByText(/Phạm vi này đã có định mức/)).not.toBeInTheDocument();
    await pick(user, "Cán bộ", "Cán bộ An");
    expect(screen.queryAllByText(/Phạm vi này đã có định mức/)).toHaveLength(
      outcome === "nhắc trùng" ? 1 : 0,
    );
  });

  it("sửa: phải có lý do, gửi số mới kèm lý do", async () => {
    const user = userEvent.setup();
    const calls = await open({ [UPDATE]: { ...WIN_RATE, target_value: 50 } });
    await user.click(screen.getByRole("button", { name: `Sửa định mức ${ROW}` }));
    await retype(user, "Định mức", "50");
    expect(save("Lưu")).toBeDisabled();
    await giveReason(user);
    await user.click(save("Lưu"));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(callsTo(calls, UPDATE).map((call) => [call.path, call.body])).toEqual([
      ["/api/admin/kpi-config/configs/5", { target_value: 50, reason: REASON }],
    ]);
  });

  it("ngừng dùng: phải có lý do", async () => {
    const user = userEvent.setup();
    const calls = await open({ [DELETE]: () => new Response(null, { status: 204 }) });
    await user.click(screen.getByRole("button", { name: `Ngừng dùng định mức ${ROW}` }));
    const confirm = within(screen.getByRole("dialog")).getByRole("button", { name: "Ngừng dùng" });
    expect(confirm).toBeDisabled();
    await giveReason(user);
    await user.click(confirm);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(callsTo(calls, DELETE).map((call) => [call.path, call.body])).toEqual([
      ["/api/admin/kpi-config/configs/5", { reason: REASON }],
    ]);
  });

  it("dùng lại định mức đã ngừng: phải có lý do; bị từ chối thì hiện câu của máy chủ", async () => {
    const user = userEvent.setup();
    const refusal = "Phạm vi này đang có định mức khác.";
    const calls = await open({ [UPDATE]: () => refuse(409, "KPI_CONFIG_EXISTS", refusal) });
    await user.click(screen.getByRole("switch", { name: "Xem định mức đã ngừng" }));
    await user.click(await screen.findByRole("button", { name: `Dùng lại định mức ${ROW}` }));
    await giveReason(user);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Dùng lại" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(refusal));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(callsTo(calls, UPDATE).map((call) => [call.path, call.body])).toEqual([
      ["/api/admin/kpi-config/configs/6", { is_active: true, reason: REASON }],
    ]);
  });
});
