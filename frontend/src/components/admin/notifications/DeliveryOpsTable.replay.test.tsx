// @vitest-environment jsdom
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { expect, it, vi } from "vitest";

import { server } from "@/test/mocks/server";
import { chanRequestRo } from "@/test/review-sessions-msw";
import { createTestQueryClient } from "@/test/utils/test-utils";
import type { NotificationDelivery } from "@/types/api.types";

import DeliveryOpsTable from "./DeliveryOpsTable";

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));
chanRequestRo();

const LY_DO =
  "Người nhận đã có tin khác thay cho tin này. Gửi lại nữa thì họ nhận hai tin.";

it.each([
  ["có câu giải thích thì hiện nguyên câu ấy", LY_DO, LY_DO],
  ["lỗi dạng danh sách thì chỉ hiện tiêu đề", [{ msg: "x", type: "y" }], undefined],
])("máy chủ không cho gửi lại, %s", async (_ten, detail, description) => {
  const goi = vi.fn();
  server.use(
    http.get("*/api/notification-deliveries/stats", () => HttpResponse.json(null)),
    http.post("*/api/notification-deliveries/:id/replay", ({ params }) => {
      goi(params.id);
      return HttpResponse.json({ detail }, { status: 400 });
    }),
  );
  const tinHong = {
    id: 7,
    event: "consultation_reminder",
    channel: "zalo",
    recipient_kind: "external",
    destination: "84900000001",
    status: "dead_lettered",
    created_at: "2030-01-10T07:30:00Z",
  } as NotificationDelivery;
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <DeliveryOpsTable initialData={{ total_count: 1, deliveries: [tinHong] }} />
    </QueryClientProvider>,
  );

  fireEvent.click(screen.getByRole("button", { name: "Gửi lại" }));

  await waitFor(() =>
    expect(toast.error).toHaveBeenLastCalledWith("Không gửi lại được", { description }),
  );
  expect(goi.mock.calls).toEqual([["7"]]);
});
