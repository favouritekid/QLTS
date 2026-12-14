/**
 * Trang Nhật ký thao tác — gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-1 = A, 10-12-2026; kế hoạch 10-12 §6.3 +
 * bản 2 11-12 S5). Máy chủ chỉ cho Quản trị viên đọc ba route `/api/admin/audit-logs*`; trang gọi HAI query (danh sách +
 * thống kê) ở CẤP TRANG và lỗi của BẤT KỲ query nào chặn cả trang:
 *   F-NK-1 — cả hai 403 `PERMISSION_DENIED` ⇒ câu "chỉ dành cho Quản trị viên", không câu "Không có dữ liệu", không câu lỗi tải.
 *   F-NK-2 — lần đầu 200 (có hàng mốc + thẻ thống kê) ⇒ lần tải lại cả hai 403 mà `data` cũ VẪN còn (React Query v5 giữ
 *            `data` khi tải lại lỗi) ⇒ câu 403, không mốc, không thẻ thống kê, không bảng.
 *   F-NK-3 — cả hai 5xx ⇒ câu "Không tải được nhật ký", KHÔNG câu 403, không câu "Không có dữ liệu".
 *   F-NK-4 ×2 (tham số hoá hai chiều, bản 2 S5) — MỘT query 403 (còn `data` cũ), query kia 200 ⇒ câu 403, không thẻ thống
 *            kê, không bảng, không mốc. Chiều "thống kê 403, danh sách 200" bắt trang chỉ xét lỗi của danh sách (V-NK-13).
 * Hook giả bằng `vi.fn` trả TRẠNG THÁI React Query theo từng ca (khuôn `admin/system-config/page.test.tsx`); lỗi dựng bằng
 * `new AxiosError(...)` THẬT (không bịa `{ isAxiosError: true }`). Chuỗi mốc là giá trị giả.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { AxiosError, AxiosHeaders } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuditLogsManager } from "./AuditLogsManager";

const mockUseAuditLogs = vi.fn();
const mockUseAuditLogSummary = vi.fn();

vi.mock("@/hooks/useAuditLogs", () => ({
  useAuditLogs: (...a: unknown[]) => mockUseAuditLogs(...a),
  useAuditLogSummary: (...a: unknown[]) => mockUseAuditLogSummary(...a),
  auditLogKeys: { all: ["audit-logs"] },
}));

/** Tiền tố chung của mọi chuỗi mốc — thấy tiền tố này trong trang ⇒ một giá trị của sổ đã được vẽ. */
const TIEN_TO_MOC = "NK-MOC-777";
const MOC_LOAI = "NK-MOC-777006";
const MOC_THAY_DOI_MOI = "NK-MOC-777004";

const DANH_SACH = {
  items: [
    {
      id: 1,
      entity_type: MOC_LOAI,
      entity_id: 777001,
      action: "updated",
      actor: null,
      field_name: "ghi_chu",
      old_value: { ghi_chu: "NK-MOC-777001" },
      new_value: { ghi_chu: "NK-MOC-777002" },
      changes: { ghi_chu: { old: "NK-MOC-777003", new: MOC_THAY_DOI_MOI } },
      reason: "NK-MOC-777005",
      source: "api",
      created_at: "2026-12-01T03:00:00Z",
    },
  ],
  total: 1,
  page: 1,
  page_size: 20,
  has_more: false,
};
const THONG_KE = { total: 1, by_entity_type: { [MOC_LOAI]: 1 }, by_action: { updated: 1 } };

const CAU_403 = "Trang này chỉ dành cho Quản trị viên.";
const CAU_LOI_TAI = "Không tải được nhật ký. Thử lại sau.";
const CAU_RONG = "Không có dữ liệu audit log";
const NHAN_THE_THONG_KE = "Tổng số thay đổi";

/** Lỗi Axios mang phản hồi máy chủ `status` + thân `data` (cùng khuôn `system-config/page.test.tsx`). */
function loiAxios(status: number, data: unknown): AxiosError {
  return new AxiosError("x", "ERR_BAD_RESPONSE", undefined, undefined, {
    status,
    statusText: "",
    headers: {},
    config: { headers: new AxiosHeaders() },
    data,
  });
}

/** Thân 403 THẬT của `require_admin` (`deps.py` → `PermissionDeniedError`). */
const LOI_403_CHI_ADMIN = () =>
  loiAxios(403, { detail: "Admin access required for this operation.", error_code: "PERMISSION_DENIED" });
const LOI_500 = () => loiAxios(500, { detail: "Internal Server Error", error_code: "INTERNAL_ERROR" });

function dsOk() {
  return { data: DANH_SACH, isLoading: false, isFetching: false, isError: false, error: null, refetch: vi.fn() };
}
function dsLoi(error: AxiosError, data: unknown = undefined) {
  return { data, isLoading: false, isFetching: false, isError: true, error, refetch: vi.fn() };
}
function tkOk() {
  return { data: THONG_KE, isLoading: false, isError: false, error: null };
}
function tkLoi(error: AxiosError, data: unknown = undefined) {
  return { data, isLoading: false, isError: true, error };
}

/** F-NK-4 — hai chiều: query nào 403 (còn `data` cũ), query nào 200. */
const TRANG_THAI_F_NK_4: Record<string, { ds: () => unknown; tk: () => unknown }> = {
  danh_sach_403: { ds: () => dsLoi(LOI_403_CHI_ADMIN(), DANH_SACH), tk: () => tkOk() },
  thong_ke_403: { ds: () => dsOk(), tk: () => tkLoi(LOI_403_CHI_ADMIN(), THONG_KE) },
};
const CA_F_NK_4 = Object.keys(TRANG_THAI_F_NK_4);

function veTrang() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = () => (
    <QueryClientProvider client={qc}>
      <AuditLogsManager />
    </QueryClientProvider>
  );
  const kq = render(ui());
  return { ...kq, veLai: () => kq.rerender(ui()) };
}

function khongCoMoc() {
  expect(document.body.textContent ?? "").not.toContain(TIEN_TO_MOC);
}

beforeEach(() => {
  mockUseAuditLogs.mockReset();
  mockUseAuditLogSummary.mockReset();
  mockUseAuditLogs.mockReturnValue(dsOk());
  mockUseAuditLogSummary.mockReturnValue(tkOk());
});

describe("AuditLogsManager — trang chỉ Quản trị viên (gói Nhật ký thao tác)", () => {
  it("F-NK-1: cả hai query 403 PERMISSION_DENIED ⇒ câu 403, không câu rỗng, không câu lỗi tải", () => {
    mockUseAuditLogs.mockReturnValue(dsLoi(LOI_403_CHI_ADMIN()));
    mockUseAuditLogSummary.mockReturnValue(tkLoi(LOI_403_CHI_ADMIN()));
    veTrang();

    expect(screen.getByTestId("audit-logs-admin-only").textContent).toBe(CAU_403);
    expect(screen.queryByText(CAU_RONG)).toBeNull();
    expect(screen.queryByText(CAU_LOI_TAI)).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
  });

  // Cùng MỘT QueryClient + cùng cây phần tử cho hai lần vẽ ⇒ trang KHÔNG gắn lại (khuôn F-SC-3 của trang Tham số hệ thống).
  it("F-NK-2: đã có dữ liệu, tải lại cả hai 403 mà data cũ còn ⇒ câu 403, không mốc, không thẻ thống kê, không bảng", () => {
    const { veLai } = veTrang();

    // Tiền đề (lần đầu 200): mốc và thẻ thống kê ĐÃ hiện — không thì phép "không còn" phía dưới xanh rỗng.
    expect(screen.getAllByText(MOC_THAY_DOI_MOI).length).toBeGreaterThan(0);
    expect(screen.getByText(NHAN_THE_THONG_KE)).toBeTruthy();
    expect(screen.getByRole("table")).toBeTruthy();

    mockUseAuditLogs.mockReturnValue(dsLoi(LOI_403_CHI_ADMIN(), DANH_SACH));
    mockUseAuditLogSummary.mockReturnValue(tkLoi(LOI_403_CHI_ADMIN(), THONG_KE));
    veLai();

    expect(screen.getByTestId("audit-logs-admin-only").textContent).toBe(CAU_403);
    khongCoMoc();
    expect(screen.queryByText(NHAN_THE_THONG_KE)).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("F-NK-3: cả hai query 5xx ⇒ câu lỗi tải, KHÔNG câu 403, không câu rỗng", () => {
    mockUseAuditLogs.mockReturnValue(dsLoi(LOI_500()));
    mockUseAuditLogSummary.mockReturnValue(tkLoi(LOI_500()));
    veTrang();

    expect(screen.getByTestId("audit-logs-load-error").textContent).toBe(CAU_LOI_TAI);
    expect(screen.queryByText(CAU_403)).toBeNull();
    expect(screen.queryByText(CAU_RONG)).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it.each(CA_F_NK_4)(
    "F-NK-4 [%s]: MỘT query 403 (còn data cũ), query kia 200 ⇒ câu 403, không thẻ thống kê, không bảng, không mốc",
    (ten) => {
      const { ds, tk } = TRANG_THAI_F_NK_4[ten];
      mockUseAuditLogs.mockReturnValue(ds());
      mockUseAuditLogSummary.mockReturnValue(tk());
      veTrang();

      expect(screen.getByTestId("audit-logs-admin-only").textContent).toBe(CAU_403);
      expect(screen.queryByText(NHAN_THE_THONG_KE)).toBeNull();
      expect(screen.queryByRole("table")).toBeNull();
      khongCoMoc();
    },
  );
});
