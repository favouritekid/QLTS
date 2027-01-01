import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ConsultationDialog } from "./ConsultationDialog";
import type { Consultation } from "@/types/lead.types";

// Hộp thoại + ô chọn trạng thái THẬT; chỉ giả dữ liệu. Trạng thái đang có của lượt không nằm trong danh sách được chuyển tới.
const updateMutate = vi.fn();
const data = vi.hoisted(() => {
  const status = (id: string, name: string, selectable_mode = "user") => ({
    id,
    name,
    color_code: "#4CAF50",
    stage_id: "gd1",
    outcome_type: "neutral",
    is_final: false,
    selectable_mode,
  });
  const current = status("sts_dang_co", "Đã liên hệ");
  const system = status("sts_he_thong", "Đã nộp hồ sơ", "system");
  const next = status("sts_ke_tiep", "Hẹn gặp");
  return {
    all: { data: [current, system, next], isLoading: false },
    allowed: { data: [next], isLoading: false },
    stages: { data: [{ id: "gd1", name: "Tư vấn", order: 1 }], isLoading: false },
    lead: { data: { consultation_status_id: "sts_dang_co" } },
  };
});

vi.mock("@/hooks/useLeads", () => ({
  useLead: () => data.lead,
  useAddConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: false }),
}));
vi.mock("@/hooks/usePipeline", () => ({
  useAllowedNextStatuses: () => data.allowed,
  useConsultationStatuses: () => data.all,
  usePipelineStages: () => data.stages,
  useLossReasons: () => ({ data: undefined }),
}));
vi.mock("@/hooks/useWorkflowContext", () => ({
  useWorkflowContext: () => ({ data: undefined }),
  getAllowedStatusIds: () => new Set<string>(),
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { role: "officer" } }) }));
vi.mock("@/components/common/form", () => ({ DateTimePicker: () => null }));

const renderEdit = (statusId: string, saved: Partial<Consultation> = {}) =>
  render(
    <ConsultationDialog
      open
      onOpenChange={vi.fn()}
      leadId={1}
      mode="edit"
      consultation={
        {
          id: 9,
          method: "phone",
          notes: "Đã gọi",
          consultation_status_id: statusId,
          scheduled_at: null,
          ...saved,
        } as unknown as Consultation
      }
    />,
  );

// Ô chọn trạng thái đứng sau ô phương thức; Radix dựng kèm một <select> ẩn liệt kê đủ lựa chọn.
const statusOptions = () =>
  Array.from(document.querySelectorAll("select option"))
    .map((option) => (option as HTMLOptionElement).value)
    .filter((value) => value.startsWith("sts_"));

const statusSelect = () =>
  document.querySelector('option[value^="sts_"]')?.closest("select") as HTMLSelectElement;

describe("Hộp sửa lượt tư vấn — ô Trạng thái", () => {
  beforeEach(() => updateMutate.mockReset());

  it.each([
    ["không nằm trong danh sách được chuyển tới", "sts_dang_co", "Đã liên hệ"],
    ["do hệ thống đặt, không được tự chọn", "sts_he_thong", "Đã nộp hồ sơ"],
  ])("trạng thái %s vẫn hiện tên, các lựa chọn khác giữ nguyên", async (_case, id, name) => {
    renderEdit(id);
    await waitFor(() => expect(screen.getAllByRole("combobox")[1]).toHaveTextContent(name));
    expect(statusOptions()).toEqual([id, "sts_ke_tiep"]);
  });

  it("không đổi trạng thái thì lệnh gửi lên không kèm status_id", async () => {
    renderEdit("sts_dang_co");
    fireEvent.click(screen.getByRole("button", { name: "Cập Nhật" }));
    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1));
    expect(updateMutate.mock.calls[0][0].data).toEqual({ notes: "Đã gọi", method: "phone" });
  });

  it.each([
    [
      "đổi sang trạng thái khác thì kèm status_id mới và bỏ lý do cũ",
      { loss_reason_code: "ly_do_cu", loss_reason_note: "Học phí cao" },
      ["sts_ke_tiep"],
      { status_id: "sts_ke_tiep", loss_reason_code: null, loss_reason_note: "" },
    ],
    ["đổi rồi chọn lại trạng thái đang có thì không kèm status_id", {}, ["sts_ke_tiep", "sts_dang_co"], {}],
  ])("%s", async (_case, saved, picks, extra) => {
    renderEdit("sts_dang_co", saved);
    for (const id of picks) {
      fireEvent.change(statusSelect(), { target: { value: id } });
      await waitFor(() => expect(statusSelect()).toHaveValue(id));
    }
    fireEvent.click(screen.getByRole("button", { name: "Cập Nhật" }));
    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1));
    expect(updateMutate.mock.calls[0][0].data).toEqual({ notes: "Đã gọi", method: "phone", ...extra });
  });

  it("lúc tạo lượt mới, danh sách không thêm trạng thái đang có của khách", async () => {
    render(<ConsultationDialog open onOpenChange={vi.fn()} leadId={1} mode="create" />);
    await waitFor(() => expect(statusOptions()).toEqual(["sts_ke_tiep"]));
  });
});
