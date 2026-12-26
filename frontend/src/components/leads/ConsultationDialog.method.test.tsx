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
vi.mock("@/components/common/form", () => ({ DateTimePicker: () => null }));

const consultation = {
  id: 9,
  method: "zalo",
  notes: "Đã nhắn tin",
  consultation_status_id: "sts03",
  scheduled_at: null,
} as unknown as Consultation;

const openEditForm = () =>
  render(
    <ConsultationDialog open onOpenChange={vi.fn()} leadId={1} mode="edit" consultation={consultation} />,
  );

describe("Form sửa lượt tư vấn — phương thức Zalo", () => {
  beforeEach(() => updateMutate.mockReset());

  it('hiện "Zalo" đang được chọn, đủ các lựa chọn đúng thứ tự', async () => {
    openEditForm();
    await waitFor(() => expect(screen.getByRole("combobox")).toHaveTextContent("Zalo"));
    const options = Array.from(document.querySelectorAll("select option"))
      .map((o) => o.textContent)
      .filter(Boolean);
    expect(options).toEqual(["Gọi điện", "Zalo", "SMS", "Video", "Email", "Gặp mặt"]);
  });

  it("lưu được một lượt Zalo, giữ nguyên phương thức", async () => {
    openEditForm();
    fireEvent.click(screen.getByRole("button", { name: "Cập Nhật" }));
    await waitFor(() => expect(updateMutate).toHaveBeenCalledTimes(1));
    expect(updateMutate.mock.calls[0][0]).toMatchObject({ consultationId: 9, data: { method: "zalo" } });
  });
});
