/**
 * Lệnh ghi tư vấn đi qua `api` THẬT (bộ chặn, gửi lại sau làm mới phiên), chỉ giả lớp truyền và lượt làm mới phiên.
 *
 * Hai điều phải đúng ở tầng này, giả `leadsApi` thì không thấy:
 *  - hạn chờ tính cho CẢ lệnh: hết hạn lúc đang chờ làm mới phiên thì lần gửi lại sau đó không được đi nữa, nếu không máy chủ ghi
 *    một lượt mà màn hình đã thôi chờ;
 *  - người đã ghi lượt này đi kèm lệnh, để máy chủ so với phiên của chính lệnh ấy.
 */
import { act, renderHook } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const phien = vi.hoisted(() => ({ soLanLamMoi: 0, lamMoiXong: () => undefined as void }));
vi.mock("@/lib/api/refresh", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/api/refresh")>()),
  refreshAccessToken: () => {
    phien.soLanLamMoi += 1;
    return new Promise<void>((giai) => void (phien.lamMoiXong = () => giai()));
  },
}));

import { api } from "@/lib/api/client";
import { createTestQueryClient } from "@/test/utils/test-utils";

import { describeAddConsultationError, useAddConsultation } from "./useLeads";

const DA_LUU = { consultation: { id: 1 }, status_updated: false, terminal_guard_reason: null };
const phanHoi = (config: InternalAxiosRequestConfig, status: number, data: unknown) =>
  ({ status, data, statusText: "", headers: {}, config }) as AxiosResponse;

let daGui: InternalAxiosRequestConfig[] = [];
let traLoi: (config: InternalAxiosRequestConfig) => Promise<AxiosResponse>;
const adapterThat = api.defaults.adapter;

function luu(senderId?: number) {
  const client = createTestQueryClient();
  const { result } = renderHook(() => useAddConsultation({ silentError: true }), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  act(() => result.current.mutate({ leadId: 1, senderId, data: { notes: "x", status_id: "sts05" } }));
  return result;
}
const troi = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  vi.useFakeTimers();
  daGui = [];
  phien.soLanLamMoi = 0;
  api.defaults.adapter = (config) => {
    daGui.push(config);
    return traLoi(config);
  };
});
afterEach(() => {
  api.defaults.adapter = adapterThat;
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "onLine");
});

describe("useAddConsultation — lệnh thật sự rời trình duyệt", () => {
  it("hết hạn lúc đang chờ làm mới phiên: thành chưa rõ, làm mới xong cũng không gửi lại", async () => {
    traLoi = (config) =>
      Promise.reject(
        new AxiosError("401", "ERR_BAD_REQUEST", config, undefined, phanHoi(config, 401, {}))
      );
    const result = luu(7);
    await troi(100);
    expect([daGui.length, phien.soLanLamMoi]).toEqual([1, 1]);

    await troi(30_000);
    expect(result.current.isError).toBe(true);
    expect(describeAddConsultationError(result.current.error).uncertain).toBe(true);

    traLoi = async (config) => phanHoi(config, 201, DA_LUU);
    phien.lamMoiXong();
    await troi(5000);
    expect(daGui).toHaveLength(1);
  });

  it("đối chứng: làm mới phiên xong trong hạn thì gửi lại và lưu được", async () => {
    let lan = 0;
    traLoi = (config) => {
      lan += 1;
      return lan === 1
        ? Promise.reject(
            new AxiosError("401", "ERR_BAD_REQUEST", config, undefined, phanHoi(config, 401, {}))
          )
        : Promise.resolve(phanHoi(config, 201, DA_LUU));
    };
    const result = luu(7);
    await troi(10_000);
    phien.lamMoiXong();
    await troi(5000);

    expect(result.current.isSuccess).toBe(true);
    // Lần gửi lại vẫn phải mang theo người đã ghi.
    expect(daGui.map((c) => c.headers.get("X-Expected-User-Id"))).toEqual(["7", "7"]);
  });

  it("trình duyệt báo mất mạng ở cả hai đầu mà lệnh hết hạn: vẫn là chưa rõ", async () => {
    Object.defineProperty(navigator, "onLine", { configurable: true, value: false });
    traLoi = () => new Promise(() => undefined);
    const client = createTestQueryClient();
    const { result } = renderHook(
      () => useAddConsultation({ silentError: true, failFastOffline: true }),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      }
    );
    act(() => result.current.mutate({ leadId: 1, data: { notes: "x", status_id: "sts05" } }));
    await troi(30_100);

    expect(result.current.isError).toBe(true);
    expect(describeAddConsultationError(result.current.error)).toMatchObject({
      uncertain: true,
      reason: expect.stringContaining("Quá lâu"),
    });
  });

  it("không nói người gửi thì không gửi tiêu đề đối chiếu", async () => {
    traLoi = async (config) => phanHoi(config, 201, DA_LUU);
    const result = luu();
    await troi(100);
    expect(result.current.isSuccess).toBe(true);
    expect(daGui[0].headers.has("X-Expected-User-Id")).toBe(false);
  });
});
