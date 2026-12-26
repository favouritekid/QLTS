import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ConsultationDialog } from "./ConsultationDialog";
import type { Consultation } from "@/types/lead.types";

const updateMutate = vi.fn();

vi.mock("@/hooks/useLeads", () => ({
  useLead: () => ({ data: undefined }),
  useAddConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: false }),
}));
vi.mock("@/hooks/usePipeline", () => ({
  useAllowedNextStatuses: () => ({ data: undefined, isLoading: false }),
  useConsultationStatuses: () => ({ data: undefined }),
}));
vi.mock("@/hooks/useWorkflowContext", () => ({
  useWorkflowContext: () => ({ data: undefined }),
  getAllowedStatusIds: () => new Set<string>(),
}));
vi.mock("@/components/common/selectors", () => ({ SmartConsultationStatusSelector: () => null }));
vi.mock("@/components/common/form", () => ({
  DateTimePicker: ({ onChange }: { onChange: (value: Date | undefined) => void }) => (
    <>
      <button type="button" onClick={() => onChange(new Date("2030-01-12T02:00:00Z"))}>
        Chọn giờ khác
      </button>
      <button type="button" onClick={() => onChange(undefined)}>
        Bỏ giờ
      </button>
    </>
  ),
}));

const openEditForm = (scheduled_at: string | null) =>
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
          notes: "Hẹn gọi lại",
          consultation_status_id: "sts03",
          scheduled_at,
        } as unknown as Consultation
      }
    />
  );

const saveAndReadPayload = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Cập Nhật" }));
  await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1));
  return updateMutate.mock.calls[0][0].data;
};

describe("Form sửa lượt tư vấn: giờ hẹn", () => {
  beforeEach(() => updateMutate.mockReset());

  it.each(["2030-01-10T07:30:00.654321Z", null])(
    "không đụng giờ (%s) thì không gửi giờ",
    async (scheduledAt) => {
      openEditForm(scheduledAt);
      fireEvent.change(screen.getByRole("textbox"), { target: { value: "Đã dặn mang học bạ" } });

      const payload = await saveAndReadPayload();

      expect(payload.notes).toBe("Đã dặn mang học bạ");
      expect(payload).not.toHaveProperty("scheduled_at");
      expect(payload).not.toHaveProperty("expected_scheduled_at");
    }
  );

  it.each([
    ["2030-01-10T07:30:00Z", "Chọn giờ khác", "2030-01-12T02:00:00.000Z"],
    ["2030-01-10T07:30:00Z", "Bỏ giờ", null],
    [null, "Chọn giờ khác", "2030-01-12T02:00:00.000Z"],
  ])("đang thấy giờ %s, bấm “%s” thì gửi %s kèm giờ đang thấy", async (seen, button, sent) => {
    openEditForm(seen);
    fireEvent.click(screen.getByRole("button", { name: button }));

    const payload = await saveAndReadPayload();

    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, seen]);
  });
});
