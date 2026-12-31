import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ConsultationDialog } from "./ConsultationDialog";
import type { Consultation } from "@/types/lead.types";

const updateMutate = vi.fn();
const rejected = { id: "sts_tu_choi", name: "Từ chối", outcome_type: "negative", is_final: false };
const stopped = { id: "sts_ngung", name: "Ngừng tư vấn", outcome_type: "negative", is_final: true };
const scheduled = { id: "sts_hen", name: "Hẹn", outcome_type: "neutral", is_final: false };
const statuses = { data: [rejected, stopped, scheduled] };

vi.mock("@/hooks/useLeads", () => ({
  useLead: () => ({ data: undefined }),
  useAddConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: false }),
}));
vi.mock("@/hooks/usePipeline", () => ({
  useAllowedNextStatuses: () => ({ data: undefined, isLoading: false }),
  useConsultationStatuses: () => statuses,
  useLossReasons: () => ({ data: undefined }),
}));
vi.mock("@/hooks/useWorkflowContext", () => ({
  useWorkflowContext: () => ({ data: undefined }),
  getAllowedStatusIds: () => new Set<string>(),
}));
vi.mock("@/components/common/selectors", () => ({
  SmartConsultationStatusSelector: ({ onChange }: { onChange: (id: string) => void }) => (
    <>
      <button type="button" onClick={() => onChange(stopped.id)}>
        đổi trạng thái
      </button>
      <button type="button" onClick={() => onChange(rejected.id)}>
        đổi sang từ chối
      </button>
      <button type="button" onClick={() => onChange(scheduled.id)}>
        đổi sang hẹn
      </button>
    </>
  ),
}));
vi.mock("@/components/common/form", () => ({ DateTimePicker: () => null }));

const openEditForm = async (
  code: string | null,
  note: string | null,
  statusId: string = rejected.id,
) => {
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
          loss_reason_code: code,
          loss_reason_note: note,
        } as unknown as Consultation
      }
    />,
  );
  if (code) {
    await waitFor(() =>
      expect(screen.getAllByRole("button", { pressed: true }).length).toBeGreaterThan(0),
    );
  }
};
const save = () => fireEvent.click(screen.getByRole("button", { name: "Cập Nhật" }));
const sent = async () => {
  await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1));
  return updateMutate.mock.calls[0][0].data;
};

describe("Form sửa lượt tư vấn — kết quả từ chối phải có lý do", () => {
  beforeEach(() => updateMutate.mockReset());
  const missing = "Vui lòng chọn lý do từ chối trước khi lưu";

  it.each(["đổi sang từ chối", "đổi trạng thái"])(
    "«%s» mà chưa chọn lý do thì không lưu; chọn rồi thì lưu",
    async (button) => {
      await openEditForm(null, null, scheduled.id);
      fireEvent.click(screen.getByRole("button", { name: button }));
      await screen.findByRole("button", { name: /^Học phí/ });
      save();
      expect(await screen.findByText(missing)).toBeInTheDocument();
      expect(updateMutate).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole("button", { name: /^Học phí/ }));
      save();
      expect(await sent()).toMatchObject({ loss_reason_code: "PRICE_HIGH" });
    },
  );

  it("bỏ lý do đang có thì không lưu", async () => {
    await openEditForm("PRICE_HIGH", null);
    fireEvent.click(screen.getByRole("button", { name: /^Học phí/ }));
    save();
    expect(await screen.findByText(missing)).toBeInTheDocument();
    expect(updateMutate).not.toHaveBeenCalled();
  });

  // Gửi kèm lý do không đổi là xoá mất lý do người khác vừa ghi lúc khung đang mở, hoặc bị máy chủ từ chối.
  it.each([
    ["lượt từ chối cũ vốn không có lý do", null, null, rejected.id],
    ["lượt đang có lý do", "PRICE_HIGH", "Ghi từ trước", rejected.id],
    ["lượt không phải từ chối", null, null, scheduled.id],
  ])("%s: sửa phần khác thì vẫn lưu được, không gửi lý do", async (_name, code, note, statusId) => {
    await openEditForm(code, note, statusId);
    fireEvent.change(screen.getByDisplayValue("Đã gọi"), { target: { value: "Đã gọi lại" } });
    save();
    const data = await sent();
    expect(data.notes).toBe("Đã gọi lại");
    expect(data).not.toHaveProperty("loss_reason_code");
    expect(data).not.toHaveProperty("loss_reason_note");
  });

  it("đổi từ chối sang kết quả khác thì bỏ luôn lý do", async () => {
    await openEditForm("PRICE_HIGH", "Ghi từ trước");
    fireEvent.click(screen.getByRole("button", { name: "đổi sang hẹn" }));
    save();
    expect(await sent()).toMatchObject({
      status_id: scheduled.id,
      loss_reason_code: null,
      loss_reason_note: "",
    });
  });
});

describe('Form sửa lượt tư vấn — chữ của lý do "Khác"', () => {
  beforeEach(() => updateMutate.mockReset());

  it("đổi sang lý do cụ thể thì không gửi kèm chữ cũ", async () => {
    await openEditForm("OTHER", "Chuyển nhà");
    fireEvent.click(screen.getByRole("button", { name: /^Học phí/ }));
    save();
    const data = await sent();
    expect(data.loss_reason_code).not.toBe("OTHER");
    expect(data.loss_reason_note).toBe("");
  });

  it('xoá trắng chữ của "Khác" thì không lưu, báo phải ghi rõ', async () => {
    await openEditForm("OTHER", "Chuyển nhà");
    fireEvent.change(screen.getByPlaceholderText("Mô tả ngắn gọn lý do..."), {
      target: { value: "  " },
    });
    save();
    expect(await screen.findByText("Vui lòng ghi rõ lý do khác")).toBeInTheDocument();
    expect(updateMutate).not.toHaveBeenCalled();
  });

  it('lượt cũ vốn chọn "Khác" mà không ghi gì thì vẫn sửa được phần khác', async () => {
    await openEditForm("OTHER", null);
    save();
    expect(await sent()).not.toHaveProperty("loss_reason_code");
  });

  it('đổi trạng thái rồi chọn lại "Khác" mà để trống: lý do như cũ nhưng là của trạng thái mới, phải ghi rõ', async () => {
    await openEditForm("OTHER", null);
    fireEvent.click(screen.getByRole("button", { name: "đổi trạng thái" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Khác/ }));
    save();
    expect(await screen.findByText("Vui lòng ghi rõ lý do khác")).toBeInTheDocument();
    expect(updateMutate).not.toHaveBeenCalled();
  });

  it("quay về lý do cũ thì giữ nguyên chữ đã lưu", async () => {
    await openEditForm("PRICE_HIGH", "Ghi từ trước");
    // Thử "Khác", gõ chữ rồi quay về lý do cũ: chữ vừa gõ không còn thấy nên không được thế chỗ chữ đã lưu.
    fireEvent.click(screen.getByRole("button", { name: /^Khác/ }));
    fireEvent.change(screen.getByPlaceholderText("Mô tả ngắn gọn lý do..."), {
      target: { value: "Gõ thử" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Học phí/ }));
    save();
    expect(await sent()).toMatchObject({ loss_reason_note: "Ghi từ trước" });
  });
});
