// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { AxiosError, AxiosHeaders } from "axios";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useKpiMutation } from "./useKpiMutation";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const refusal = (data: unknown) => {
  const config = { headers: new AxiosHeaders() };
  return new AxiosError("x", "ERR_BAD_REQUEST", config, null, {
    status: 400,
    statusText: "",
    headers: {},
    config,
    data,
  });
};

/** Bốn màn hình đang mở: ba màn hình có số chỉ tiêu và một màn hình không liên quan. */
function setup(mutationFn: () => Promise<number>) {
  const client = new QueryClient();
  const keys = {
    planning: ["kpi-planning", "plan", 1],
    setup: ["kpi-setup", "coverage", 2026],
    officer: ["officer", "dashboard", "stats"],
    other: ["leads", "list"],
  };
  Object.values(keys).forEach((key) => client.setQueryData(key, 1));
  const { result } = renderHook(
    () =>
      useKpiMutation<number>({
        mutationFn,
        success: (n) => `Đã giao ${n} em`,
        failure: "Không giao được",
      }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  const stale = () =>
    Object.fromEntries(
      Object.entries(keys).map(([name, key]) => [
        name,
        client.getQueryState(key)?.isInvalidated,
      ]),
    );
  return { result, stale };
}

const KPI_SCREENS_RELOADED = {
  planning: true,
  setup: true,
  officer: true,
  other: false,
};

describe("useKpiMutation", () => {
  beforeEach(() => vi.clearAllMocks());

  it("ghi được: báo kết quả, làm mới bảng chỉ tiêu, kế hoạch và trang cán bộ", async () => {
    const { result, stale } = setup(async () => 30);
    result.current.mutate();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(toast.success).toHaveBeenCalledWith("Đã giao 30 em");
    expect(stale()).toEqual(KPI_SCREENS_RELOADED);
  });

  it("bị từ chối: hiện nguyên lý do của máy chủ và vẫn làm mới", async () => {
    const { result, stale } = setup(async () => {
      throw refusal({
        detail: "Đơn vị chỉ còn 12 em chưa giao.",
        error_code: "KPI_ALLOCATION_EXCEEDS_UNIT",
      });
    });
    result.current.mutate();
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(toast.error).toHaveBeenCalledWith("Đơn vị chỉ còn 12 em chưa giao.");
    expect(stale()).toEqual(KPI_SCREENS_RELOADED);
  });

  it("máy chủ không nói lý do thì dùng câu dự phòng", async () => {
    const { result } = setup(async () => {
      throw refusal(undefined);
    });
    result.current.mutate();
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(toast.error).toHaveBeenCalledWith("Không giao được");
  });
});
