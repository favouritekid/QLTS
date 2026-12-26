import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ConsultationDialog } from "./ConsultationDialog";
import type { Consultation } from "@/types/lead.types";

const updateMutate = vi.fn();
const toastError = vi.fn();
let isSaving = false;

vi.mock("sonner", () => ({ toast: { error: (...args: unknown[]) => toastError(...args) } }));
vi.mock("@/hooks/useLeads", () => ({
  useLead: () => ({ data: undefined }),
  useAddConsultation: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateConsultation: () => ({ mutate: updateMutate, isPending: isSaving }),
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
  DateTimePicker: ({
    value,
    onChange,
  }: {
    value?: Date | null;
    onChange: (value: Date | undefined) => void;
  }) => (
    <>
      <span data-testid="o-gio">{value?.toISOString() ?? "trống"}</span>
      <button type="button" onClick={() => onChange(new Date("2030-01-12T02:00:00Z"))}>
        Chọn giờ khác
      </button>
      <button type="button" onClick={() => onChange(undefined)}>
        Bỏ giờ
      </button>
    </>
  ),
}));

/** Mở khung với giờ `scheduled_at`; trả hàm báo giờ hẹn hiện tại vừa đổi, và hàm đóng mở khung. */
const openEditForm = (scheduled_at: string | null) => {
  // Giữ nguyên một đối tượng như dòng thời gian làm: đổi nó là form nạp lại từ đầu.
  const consultation = {
    id: 9,
    method: "phone",
    notes: "Hẹn gọi lại",
    consultation_status_id: "sts03",
    scheduled_at,
  } as unknown as Consultation;
  let current: string | null | undefined = scheduled_at;
  let open = true;
  const view = () => (
    <ConsultationDialog
      open={open}
      onOpenChange={vi.fn()}
      leadId={1}
      mode="edit"
      consultation={consultation}
      currentScheduledAt={current}
    />
  );
  const { rerender } = render(view());
  return {
    setCurrent: (next: string | null | undefined) => {
      current = next;
      rerender(view());
    },
    setOpen: (next: boolean) => {
      open = next;
      rerender(view());
    },
  };
};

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
    // Giờ lưu lẻ giây, chọn phút kế tiếp: chỉ lệch chưa tới một giây mà vẫn phải gửi giờ mới.
    ["2030-01-12T01:59:59.750Z", "Chọn giờ khác", "2030-01-12T02:00:00.000Z"],
    ["2030-01-10T07:30:00Z", "Bỏ giờ", null],
    [null, "Chọn giờ khác", "2030-01-12T02:00:00.000Z"],
  ])("đang thấy giờ %s, bấm “%s” thì ô giờ đổi theo và gửi %s kèm giờ đang thấy", async (seen, button, sent) => {
    openEditForm(seen);
    fireEvent.click(screen.getByRole("button", { name: button }));
    expect(screen.getByTestId("o-gio")).toHaveTextContent(sent ?? "trống");

    const payload = await saveAndReadPayload();

    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, seen]);
  });

  it.each([
    ["2030-01-12T02:00:00Z", ["Bỏ giờ", "Chọn giờ khác"], "2030-01-12T02:00:00.000Z"],
    [null, ["Chọn giờ khác", "Bỏ giờ"], null],
  ])(
    "đang thấy giờ %s, bấm %s để trả ô giờ về như cũ: vẫn gửi, máy chủ mới biết hẹn còn đúng giờ ấy không",
    async (seen, buttons, sent) => {
      openEditForm(seen);
      buttons.forEach((name) => fireEvent.click(screen.getByRole("button", { name })));

      const payload = await saveAndReadPayload();

      expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, seen]);
    }
  );
});

describe("Form sửa lượt tư vấn: người khác đổi hẹn lúc khung đang mở", () => {
  beforeEach(() => {
    updateMutate.mockReset();
    toastError.mockReset();
    isSaving = false;
  });

  const SEEN = "2030-01-10T07:30:00Z";
  const MOVED = "2030-01-11T09:00:00Z";
  const CHOSEN = "2030-01-12T02:00:00.000Z";
  const typeNotes = () =>
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Đã dặn mang học bạ" } });
  const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
  const expectSaveBlocked = async () => {
    press("Cập Nhật");
    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(updateMutate).not.toHaveBeenCalled();
    toastError.mockReset();
  };

  it.each([
    [MOVED, /vừa đổi thành \d\d:\d\d 11\/01\. Chọn trước khi lưu: Giữ giờ mới hoặc Đặt \d\d:\d\d 12\/01\.$/],
    [null, /vừa bị bỏ\. Chọn trước khi lưu: Để trống hoặc Đặt \d\d:\d\d 12\/01\.$/],
  ])(
    "đã chọn giờ khác mà hẹn hiện tại thành %s: chưa nói theo giờ nào thì không gửi, nói rồi mới gửi",
    async (current, notice) => {
      const { setCurrent } = openEditForm(SEEN);
      typeNotes();
      press("Chọn giờ khác");
      expect(screen.queryByRole("status")).toBeNull();

      setCurrent(current);
      expect(screen.getByRole("status")).toHaveTextContent(notice);
      await expectSaveBlocked();

      press(/^Đặt \d\d:\d\d 12\/01$/);
      expect(screen.getByRole("status")).toHaveTextContent(/Bấm Cập Nhật là đặt \d\d:\d\d 12\/01\./);
      expect(await saveAndReadPayload()).toMatchObject({
        notes: "Đã dặn mang học bạ",
        scheduled_at: CHOSEN,
        expected_scheduled_at: current,
      });
    }
  );

  it("bỏ giờ mà hẹn vừa dời: nói rõ là bỏ hẹn rồi mới gửi", async () => {
    const { setCurrent } = openEditForm(SEEN);
    press("Bỏ giờ");
    setCurrent(MOVED);
    await expectSaveBlocked();

    press("Bỏ hẹn");
    expect(screen.getByRole("status")).toHaveTextContent("Bấm Cập Nhật là bỏ hẹn.");
    expect(await saveAndReadPayload()).toMatchObject({
      scheduled_at: null,
      expected_scheduled_at: MOVED,
    });
  });

  it("bị máy chủ từ chối rồi mới thấy giờ mới: chọn xong thì lưu lại được", async () => {
    const { setCurrent } = openEditForm(SEEN);
    press("Chọn giờ khác");
    expect((await saveAndReadPayload()).expected_scheduled_at).toBe(SEEN);
    updateMutate.mockReset();

    setCurrent(MOVED);
    await expectSaveBlocked();

    press(/^Đặt/);
    expect((await saveAndReadPayload()).expected_scheduled_at).toBe(MOVED);
  });

  it.each([
    ["đã chọn giờ khác", () => press("Chọn giờ khác")],
    ["đặt lại đúng giờ lúc mở khung", () => {}],
  ])("%s, nói xong mà hẹn lại đổi lần nữa thì phải nói lại", async (_case, choose) => {
    const { setCurrent } = openEditForm(SEEN);
    choose();
    setCurrent(MOVED);
    press(/^Đặt/);

    setCurrent(null);
    expect(screen.getByRole("status")).toHaveTextContent("vừa bị bỏ. Chọn trước khi lưu:");
    await expectSaveBlocked();

    press(/^Đặt/);
    expect((await saveAndReadPayload()).expected_scheduled_at).toBeNull();
  });

  it("nói xong rồi đóng khung: mở lại phải nói lại từ đầu", async () => {
    const { setCurrent, setOpen } = openEditForm(SEEN);
    press("Chọn giờ khác");
    setCurrent(MOVED);
    press(/^Đặt/);

    setOpen(false);
    setOpen(true);
    press("Chọn giờ khác");

    await expectSaveBlocked();
  });

  it.each([
    [MOVED, "Giữ giờ mới", "2030-01-11T09:00:00.000Z"],
    [null, "Để trống", null],
  ])(
    "hẹn hiện tại thành %s, bấm “%s”: ô giờ đổi theo, lưu thì gửi đúng giờ ấy để máy chủ xác nhận",
    async (current, button, sent) => {
      const { setCurrent } = openEditForm(SEEN);
      typeNotes();
      press("Chọn giờ khác");
      setCurrent(current);

      press(button);
      expect(screen.getByTestId("o-gio")).toHaveTextContent(sent ?? "trống");
      expect(screen.queryByRole("status")).toBeNull();

      const payload = await saveAndReadPayload();
      expect(payload.notes).toBe("Đã dặn mang học bạ");
      expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, current]);
    }
  );

  it("đã bấm “Giữ giờ mới” rồi lại chọn giờ khác: biết hẹn vừa đổi rồi nên không bị hỏi nữa", async () => {
    const { setCurrent } = openEditForm(SEEN);
    press("Chọn giờ khác");
    setCurrent(MOVED);
    press("Giữ giờ mới");

    press("Chọn giờ khác");
    expect(screen.getByRole("status")).toHaveTextContent(/Bấm Cập Nhật là đặt \d\d:\d\d 12\/01\./);

    const payload = await saveAndReadPayload();
    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([CHOSEN, MOVED]);
  });

  it.each([
    [MOVED, "Giữ giờ mới", SEEN, "Giữ giờ mới", "2030-01-10T07:30:00.000Z"],
    [null, "Để trống", SEEN, "Giữ giờ mới", "2030-01-10T07:30:00.000Z"],
    [MOVED, "Giữ giờ mới", null, "Để trống", null],
  ])(
    "hẹn thành %s, đã bấm “%s” mà hẹn lại thành %s: phải chọn lại rồi mới lưu được",
    async (first, button, second, secondButton, sent) => {
      const { setCurrent } = openEditForm(SEEN);
      press("Chọn giờ khác");
      setCurrent(first);
      press(button);

      setCurrent(second);
      expect(screen.getByRole("status")).toHaveTextContent("Chọn trước khi lưu:");
      await expectSaveBlocked();

      press(secondButton);
      const payload = await saveAndReadPayload();
      expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, second]);
    }
  );

  it("đã đụng tới giờ rồi trả về như cũ mà hẹn vừa đổi: vẫn phải chọn rồi mới lưu được", async () => {
    const { setCurrent } = openEditForm(CHOSEN);
    press("Bỏ giờ");
    press("Chọn giờ khác");
    setCurrent(MOVED);
    await expectSaveBlocked();

    press(/^Đặt \d\d:\d\d 12\/01$/);
    const payload = await saveAndReadPayload();
    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([CHOSEN, MOVED]);
  });

  it("chỉ sửa ghi chú: nói hẹn vừa đổi, lưu được ngay và không đụng tới hẹn", async () => {
    const { setCurrent } = openEditForm(SEEN);
    typeNotes();

    setCurrent(MOVED);
    expect(screen.getByRole("status")).toHaveTextContent("Bấm Cập Nhật không đổi lịch hẹn.");

    const payload = await saveAndReadPayload();
    expect(payload.notes).toBe("Đã dặn mang học bạ");
    expect(payload).not.toHaveProperty("scheduled_at");
    expect(payload).not.toHaveProperty("expected_scheduled_at");
  });

  it.each([
    [SEEN, /^Đặt \d\d:\d\d 10\/01$/, "2030-01-10T07:30:00.000Z"],
    [null, "Bỏ hẹn", null],
  ])("chưa đụng ô giờ (%s) mà muốn đúng như thế: bấm nút rồi lưu được", async (seen, button, sent) => {
    const { setCurrent } = openEditForm(seen);
    setCurrent(MOVED);

    press(button);

    const payload = await saveAndReadPayload();
    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([sent, MOVED]);
  });

  it.each([
    ["đúng giờ mình chọn", "2030-01-12T02:00:00Z"],
    ["giờ hiện ra y hệt giờ mình chọn", "2030-01-12T02:00:42.500Z"],
    ["giờ hiện ra y hệt giờ lúc mở khung", "2030-01-10T07:30:42.500Z"],
  ])("người khác đổi sang %s: không báo, nhưng vẫn gửi vì họ có thể vừa đổi thêm lần nữa", async (_case, current) => {
    const { setCurrent } = openEditForm(SEEN);
    press("Chọn giờ khác");

    setCurrent(current);

    expect(screen.queryByRole("status")).toBeNull();
    const payload = await saveAndReadPayload();
    expect([payload.scheduled_at, payload.expected_scheduled_at]).toEqual([CHOSEN, current]);
  });

  it("người khác dời sang phút kế tiếp, cách nhau chưa tới một giây: vẫn báo", () => {
    const { setCurrent } = openEditForm("2030-01-10T07:29:59.750Z");

    setCurrent(SEEN);

    expect(screen.getByRole("status")).toHaveTextContent(/vừa đổi thành \d\d:30 10\/01/);
  });

  it("dòng thời gian vừa tải không còn lượt này: không báo nhầm là hẹn vừa bị bỏ", () => {
    const { setCurrent } = openEditForm(SEEN);

    setCurrent(undefined);

    expect(screen.queryByRole("status")).toBeNull();
  });

  it("đã chọn theo giờ nào mà chưa lưu: đóng khung thì hỏi lại", () => {
    const { setCurrent } = openEditForm(SEEN);
    setCurrent(MOVED);
    press(/^Đặt/);

    press("Hủy");

    expect(screen.getByRole("alertdialog")).toHaveTextContent("Bạn có những thay đổi chưa được lưu.");
  });

  it.each([
    ["đã chọn giờ khác", SEEN, ["Chọn giờ khác"], MOVED, "Giữ giờ mới"],
    ["đã chọn giờ khác", SEEN, ["Chọn giờ khác"], null, "Để trống"],
    ["đã bỏ giờ rồi chọn lại đúng giờ cũ", CHOSEN, ["Bỏ giờ", "Chọn giờ khác"], MOVED, "Giữ giờ mới"],
  ])("%s (%s, %j), hẹn thành %s, đã bấm “%s” mà chưa lưu: đóng khung thì cũng hỏi lại", (_case, seen, picks, current, button) => {
    const { setCurrent } = openEditForm(seen);
    picks.forEach(press);
    setCurrent(current);
    press(button);

    press("Hủy");

    expect(screen.getByRole("alertdialog")).toHaveTextContent("Bạn có những thay đổi chưa được lưu.");
  });

  it("đang lưu thì không đổi ý được nữa", () => {
    const { setCurrent } = openEditForm(SEEN);
    press("Chọn giờ khác");
    isSaving = true;
    setCurrent(MOVED);

    expect(screen.getByRole("button", { name: "Giữ giờ mới" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^Đặt/ })).toBeDisabled();
  });
});
