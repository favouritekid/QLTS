// src/hooks/useLeads.test.ts
import { describe, it, expect, beforeEach, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { server } from "@/test/mocks/server";
import { createTestQueryClient } from "@/test/utils/test-utils";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  useLeads,
  useLead,
  useLeadTimeline,
  useLeadInsights,
  useCreateLead,
  useUpdateLead,
  useDeleteLead,
  useAssignLead,
  useBulkAssignLeads,
  usePerformLeadAction,
  useAddConsultation,
  describeAddConsultationError,
  leadsKeys,
  useDeleteConsultation,
  useUpdateConsultation,
  useImportLeads,
  useExportLeads,
} from "./useLeads";
import type {
  Lead,
  Consultation,
  LeadCreate,
  LeadUpdate,
} from "@/types/lead.types";
import { leadsApi } from "@/lib/api/leads";
import { auditLogKeys } from "./useAuditLogs";
import { toast } from "sonner";
import { AxiosError, CanceledError, type AxiosResponse } from "axios";
import { RefreshFailure } from "@/lib/api/refresh";

// Toast la thu DUY NHAT nguoi dung thay sau khi import — phai kiem duoc no bao
// dung loai (xanh/vang/do) chu khong chi kiem du lieu tra ve.
vi.mock("sonner", () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  },
}));

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

beforeEach(() => {
  vi.clearAllMocks();
});

// Test wrapper
function createWrapper(queryClient: QueryClient = createTestQueryClient()) {
  const Wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  Wrapper.displayName = "TestQueryClientWrapper";
  return Wrapper;
}

describe("useLeads Hook", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("Queries", () => {
    describe("useLeads", () => {
      it("should fetch leads list successfully", async () => {
        const { result } = renderHook(() => useLeads({ page: 1, page_size: 20 }), {
          wrapper: createWrapper(),
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.leads).toHaveLength(3);
        expect(result.current.data?.total_count).toBe(3);
      });

      it("should fetch leads with filters", async () => {
        const { result } = renderHook(
          () =>
            useLeads({
              page: 1,
              page_size: 20,
              status: "new",
              source: "website",
            }),
          { wrapper: createWrapper() }
        );

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
      });
    });

    describe("useLead", () => {
      it("should fetch a single lead by ID", async () => {
        const { result } = renderHook(() => useLead(1), {
          wrapper: createWrapper(),
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.id).toBe(1);
        expect(result.current.data?.full_name).toBe("Nguyen Van A");
      });

      it("should not fetch when enabled is false", async () => {
        const { result } = renderHook(() => useLead(1, false), {
          wrapper: createWrapper(),
        });

        expect(result.current.isFetching).toBe(false);
        expect(result.current.data).toBeUndefined();
      });
    });

    describe("useLeadTimeline", () => {
      it("should fetch lead timeline events", async () => {
        const { result } = renderHook(() => useLeadTimeline(1), {
          wrapper: createWrapper(),
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(Array.isArray(result.current.data)).toBe(true);
        if (result.current.data) {
          expect(result.current.data.length).toBeGreaterThan(0);
        }
      });
    });

    describe("useLeadInsights", () => {
      it("should fetch lead insights", async () => {
        const { result } = renderHook(() => useLeadInsights(1), {
          wrapper: createWrapper(),
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.overall_score).toBeDefined();
      });
    });
  });

  describe("Mutations", () => {
    describe("useCreateLead", () => {
      it("should create a new lead", async () => {
        const newLeadData: LeadCreate = {
          full_name: "Test Lead",
          email: "test@example.com",
          phone: "0909999999",
          source: "website",
          unit_id: 1,
        };

        server.use(
          http.post(`${API_BASE_URL}/api/leads`, async () => {
            return HttpResponse.json({
              id: 999,
              ...newLeadData,
              status: "new",
              lead_score: 50,
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            } as Lead);
          })
        );

        const { result } = renderHook(() => useCreateLead(), {
          wrapper: createWrapper(),
        });

        result.current.mutate(newLeadData);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.full_name).toBe(newLeadData.full_name);
        expect(result.current.data?.email).toBe(newLeadData.email);
      });
    });

    describe("useUpdateLead", () => {
      it("should update a lead", async () => {
        const updateData: LeadUpdate = {
          full_name: "Updated Name",
        };

        server.use(
          http.put(`${API_BASE_URL}/api/leads/:id`, async ({ params }) => {
            const id = Number(params.id);
            return HttpResponse.json({
              id,
              full_name: updateData.full_name,
              email: "test@example.com",
              phone: "0909999999",
              source: "website",
              status: "new",
              lead_score: 50,
              unit_id: 1,
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            } as Lead);
          })
        );

        const { result } = renderHook(() => useUpdateLead(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({ id: 1, data: updateData });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.full_name).toBe(updateData.full_name);
      });
    });

    describe("useDeleteLead", () => {
      it("should delete a lead", async () => {
        server.use(
          http.delete(`${API_BASE_URL}/api/leads/:id`, () => {
            return new HttpResponse(null, { status: 204 });
          })
        );

        const { result } = renderHook(() => useDeleteLead(), {
          wrapper: createWrapper(),
        });

        result.current.mutate(1);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
      });
    });

    describe("useAssignLead", () => {
      it("should assign a lead to an officer", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/:id/assign`, async () => {
            return HttpResponse.json({
              id: 1,
              full_name: "Test Lead",
              email: "test@example.com",
              phone: "0909999999",
              source: "website",
              status: "assigned",
              lead_score: 50,
              unit_id: 1,
              assigned_officer_id: 5,
              assigned_at: new Date().toISOString(),
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            } as Lead);
          })
        );

        const { result } = renderHook(() => useAssignLead(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({
          leadId: 1,
          data: {
            officer_id: 5,
            reason: "Has expertise",
          },
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.assigned_officer_id).toBe(5);
        expect(result.current.data?.status).toBe("assigned");
      });
    });

    describe("useBulkAssignLeads", () => {
      it("should bulk assign multiple leads", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/bulk-assign`, async () => {
            return HttpResponse.json({
              total: 3,
              successful: 3,
              failed: 0,
              assigned_lead_ids: [1, 2, 3],
              errors: [],
            });
          })
        );

        const { result } = renderHook(() => useBulkAssignLeads(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({
          lead_ids: [1, 2, 3],
          officer_id: 5,
          reason: "Batch assignment",
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.successful).toBe(3);
      });
    });

    describe("usePerformLeadAction", () => {
      it("should perform reject action on a lead", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/:id/action`, async () => {
            return HttpResponse.json({
              id: 1,
              full_name: "Test Lead",
              email: "test@example.com",
              phone: "0909999999",
              source: "website",
              status: "rejected",
              lead_score: 0,
              unit_id: 1,
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            } as Lead);
          })
        );

        const { result } = renderHook(() => usePerformLeadAction(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({
          leadId: 1,
          data: {
            action: "reject",
            reason: "Not qualified",
          },
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.status).toBe("rejected");
      });
    });

    describe("useAddConsultation", () => {
      it("should add a consultation to a lead", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/:id/consultations`, async () => {
            return HttpResponse.json({
              consultation: {
                id: 1,
                lead_id: 1,
                consultation_date: "2025-01-15T10:00:00",
                scheduled_at: "2025-01-15T10:00:00",
                method: "in_person",
                officer_id: 1,
                notes: "Initial consultation",
                consultation_status_id: "scheduled",
                created_at: new Date().toISOString(),
              },
              status_updated: true,
              terminal_guard_reason: null,
            });
          })
        );

        const { result } = renderHook(() => useAddConsultation(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({
          leadId: 1,
          data: {
            scheduled_at: "2025-01-15T10:00:00",
            notes: "Initial consultation",
            status_id: "scheduled",
          },
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.consultation.lead_id).toBe(1);
      });

      const traLoi = (than: Record<string, unknown> | null, status = 200) =>
        server.use(
          http.post(`${API_BASE_URL}/api/leads/:id/consultations`, () =>
            than === null ? HttpResponse.error() : HttpResponse.json(than, { status })
          )
        );
      const luu = async (leadName?: string) => {
        const { result } = renderHook(() => useAddConsultation(), { wrapper: createWrapper() });
        result.current.mutate({ leadId: 1, leadName, data: { notes: "x", status_id: "sts05" } });
        await waitFor(() => expect(result.current.isIdle || result.current.isPending).toBe(false));
      };
      const GIU_TRANG_THAI = {
        consultation: { id: 1, lead_id: 1 },
        status_updated: false,
        terminal_guard_reason: "Lead đã ngừng tư vấn",
      };

      it("không truyền tên lead: câu báo giữ như cũ", async () => {
        traLoi(GIU_TRANG_THAI);
        await luu();
        expect(toast.success).toHaveBeenCalledWith("Ghi nhận tư vấn thành công!");
        expect(toast.warning).toHaveBeenCalledWith("Lead đã ngừng tư vấn", { duration: 6000 });

        traLoi({ detail: "Không có quyền" }, 403);
        await luu();
        expect(toast.error).toHaveBeenLastCalledWith("Lỗi tư vấn", { description: "Không có quyền" });

      });

      it("không có tên lead mà chưa rõ: vẫn phải nói là chưa rõ, không mời bấm lại", async () => {
        traLoi(null);
        await luu();
        expect(toast.error).toHaveBeenLastCalledWith("Chưa rõ đã lưu tư vấn hay chưa", {
          description: expect.stringContaining("Xem dòng thời gian"),
        });
      });

      it("có tên lead: cả ba câu đều nói rõ là lead nào", async () => {
        traLoi(GIU_TRANG_THAI);
        await luu("Học viên A");
        expect(toast.success).toHaveBeenCalledWith("Ghi nhận tư vấn thành công cho Học viên A!");
        expect(toast.warning).toHaveBeenCalledWith("Học viên A: Lead đã ngừng tư vấn", {
          duration: 6000,
        });

        traLoi({ detail: [{ msg: "Thiếu ghi chú" }, { msg: "Sai giờ hẹn" }] }, 422);
        await luu("Học viên A");
        expect(toast.error).toHaveBeenLastCalledWith("Chưa lưu được tư vấn cho Học viên A", {
          description: "Thiếu ghi chú, Sai giờ hẹn",
        });
      });

      it.each([
        ["mất kết nối", null, 200],
        ["lớp proxy báo hết giờ", {}, 504],
      ] as const)("có tên lead, %s: nói chưa rõ đã lưu, phải xem dòng thời gian", async (_ten, than, ma) => {
        traLoi(than, ma);
        await luu("Học viên A");
        expect(toast.error).toHaveBeenLastCalledWith(
          "Chưa rõ đã lưu tư vấn cho Học viên A hay chưa",
          { description: expect.stringContaining("Xem dòng thời gian") }
        );
      });

      const phanHoi = (status: number) =>
        new AxiosError("loi", undefined, undefined, undefined, {
          status,
          data: { detail: "Câu của máy chủ" },
        } as AxiosResponse);

      // Máy chủ có thể ghi xong rồi mới lỗi: nói "chưa lưu được" là mời người dùng lưu thêm một lượt trùng.
      it.each([500, 502, 503, 504, 520])("lỗi %i: chưa rõ, vẫn đưa câu của máy chủ", (ma) => {
        const loi = describeAddConsultationError(phanHoi(ma));
        expect(loi.uncertain).toBe(true);
        expect(loi.reason).toContain("Câu của máy chủ");
        expect(loi.reason).toContain("Xem dòng thời gian");
      });

      it.each([400, 401, 403, 404, 409, 422, 429])("lỗi %i: chắc chắn chưa lưu", (ma) => {
        expect(describeAddConsultationError(phanHoi(ma))).toEqual({
          uncertain: false,
          reason: "Câu của máy chủ",
        });
      });

      it("lệnh bị ứng dụng chặn trước khi gửi, hoặc hỏng ở bước làm mới phiên: chắc chắn chưa lưu", () => {
        const chan = describeAddConsultationError(new CanceledError());
        const phien = describeAddConsultationError(
          new RefreshFailure({ kind: "terminal" } as ConstructorParameters<typeof RefreshFailure>[0])
        );
        expect([chan.uncertain, phien.uncertain]).toEqual([false, false]);
      });

      it.each([
        ["chưa rõ", 500, {}, true],
        ["bị từ chối", 409, {}, false],
        // Phải thấy hẹn hiện tại thì mới chọn lại được.
        ["hẹn định giữ vừa đổi", 409, { keep_appointment: true }, true],
      ] as const)("%s (%i): dòng thời gian và chi tiết của đúng lead ấy cần tải lại", async (_ten, ma, them, taiLai) => {
        traLoi({ detail: "x" }, ma);
        // Không dùng client chung của bộ test: nó bỏ ngay dữ liệu không ai đang đọc.
        const client = new QueryClient();
        for (const id of [1, 2]) {
          client.setQueryData(leadsKeys.detail(id), { id });
          client.setQueryData(leadsKeys.timeline(id), []);
        }
        const { result } = renderHook(() => useAddConsultation({ silentError: true }), {
          wrapper: ({ children }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
          ),
        });
        result.current.mutate({ leadId: 1, data: { notes: "x", status_id: "sts05", ...them } });
        await waitFor(() => expect(result.current.isError).toBe(true));

        const cu = (khoa: readonly unknown[]) => client.getQueryState(khoa)?.isInvalidated;
        expect([cu(leadsKeys.detail(1)), cu(leadsKeys.timeline(1))]).toEqual([taiLai, taiLai]);
        expect([cu(leadsKeys.detail(2)), cu(leadsKeys.timeline(2))]).toEqual([false, false]);
        // Người gọi nhận tự báo thì hook không in thêm câu nào.
        expect(toast.error).not.toHaveBeenCalled();
      });
    });

    describe("useUpdateConsultation", () => {
      it("dời / huỷ hẹn xong thì nhật ký của đúng lead ấy phải tải lại", async () => {
        vi.spyOn(leadsApi, "updateConsultation").mockResolvedValueOnce({ id: 9 } as Consultation);
        const queryClient = new QueryClient(); // bản dùng cho ca kiểm xoá ngay dữ liệu không ai đang xem
        const nhatKy = (leadId: number) => auditLogKeys.entity("Lead", leadId, { page: 1, page_size: 50 });
        [1, 2].forEach((leadId) => queryClient.setQueryData(nhatKy(leadId), []));
        const { result } = renderHook(() => useUpdateConsultation(), { wrapper: createWrapper(queryClient) });

        result.current.mutate({ leadId: 1, consultationId: 9, data: { scheduled_at: null } });
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect([1, 2].map((leadId) => queryClient.getQueryState(nhatKy(leadId))?.isInvalidated)).toEqual([true, false]);
      });

      it("bị từ chối vì màn hình đã cũ: báo đúng câu của máy chủ và tải lại đúng lead ấy", async () => {
        vi.spyOn(leadsApi, "updateConsultation").mockRejectedValueOnce(
          new AxiosError("loi", undefined, undefined, undefined, {
            status: 409,
            data: { detail: "Chưa lưu vì lịch hẹn trên màn hình đã cũ" },
          } as AxiosResponse)
        );
        const queryClient = new QueryClient();
        const khoa = [1, 2].flatMap((id) => [leadsKeys.detail(id), leadsKeys.timeline(id)]);
        khoa.forEach((mot) => queryClient.setQueryData(mot, []));
        const { result } = renderHook(() => useUpdateConsultation(), { wrapper: createWrapper(queryClient) });

        result.current.mutate({ leadId: 1, consultationId: 9, data: { scheduled_at: null } });
        await waitFor(() => expect(result.current.isError).toBe(true));

        expect(toast.error).toHaveBeenCalledWith("Lỗi cập nhật", {
          description: "Chưa lưu vì lịch hẹn trên màn hình đã cũ",
        });
        expect(khoa.map((mot) => queryClient.getQueryState(mot)?.isInvalidated)).toEqual([true, true, false, false]);
      });
    });

    describe("useDeleteConsultation", () => {
      it("should delete a consultation", async () => {
        server.use(
          http.delete(`${API_BASE_URL}/api/leads/:leadId/consultations/:consultationId`, () => {
            return new HttpResponse(null, { status: 204 });
          })
        );

        const { result } = renderHook(() => useDeleteConsultation(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({
          leadId: 1,
          consultationId: 1,
        });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
      });
    });

    describe("useImportLeads", () => {
      it("should import leads from file", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () => {
            // Tên trường phải khớp `LeadImportError` của backend
            // (`row_number`/`error_message`). Bản cũ dùng `row`/`error` nên hook
            // đọc ra `undefined` và in thẳng chuỗi "undefined" vào thông báo —
            // fixture sai làm test mất khả năng phát hiện chính lỗi đó.
            return HttpResponse.json({
              total_rows_processed: 12,
              successful_imports: 10,
              failed_imports: 2,
              created_lead_ids: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
              errors: [
                {
                  row_number: 5,
                  error_message: "Invalid email format",
                },
                {
                  row_number: 6,
                  error_message: "Invalid email format",
                },
              ],
            });
          })
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });

        const file = new File(["test"], "leads.csv", { type: "text/csv" });
        result.current.mutate(file);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data?.successful_imports).toBe(10);
        expect(result.current.data?.failed_imports).toBe(2);
      });

      it("bao CANH BAO khi co dong hong, khong bao thanh cong", async () => {
        // HTTP 200 kem errors[] la ca THUONG GAP: backend nhan cac dong hop le va
        // tra ve loi cua tung dong hong. Bao xanh "thanh cong" luc do la noi sai
        // voi nguoi vua tai tep len — va ho khong con cach nao khac de biet.
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () =>
            HttpResponse.json({
              total_rows_processed: 10,
              successful_imports: 2,
              failed_imports: 8,
              created_lead_ids: [1, 2],
              errors: [
                { row_number: 3, error_message: "email khong hop le" },
                { row_number: 4, error_message: "thieu ho ten" },
                { row_number: 5, error_message: "trung so dien thoai" },
                { row_number: 6, error_message: "thieu nguon" },
              ],
            }),
          ),
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });
        result.current.mutate(new File(["x"], "leads.csv", { type: "text/csv" }));
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.warning).toHaveBeenCalledTimes(1);

        const [tieuDe, tuyChon] = (toast.warning as ReturnType<typeof vi.fn>).mock
          .calls[0] as [string, { description?: string }];
        expect(tieuDe).toContain("2");
        expect(tieuDe).toContain("8");
        // Phai neu RO dong nao hong de nguoi dung biet sua gi
        expect(tuyChon.description).toContain("Dòng 3");
        expect(tuyChon.description).toContain("email khong hop le");
        expect(tuyChon.description).toContain("và 1 dòng khác");
      });

      it("khong nhap duoc dong nao thi bao LOI", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () =>
            HttpResponse.json({
              total_rows_processed: 2,
              successful_imports: 0,
              failed_imports: 2,
              created_lead_ids: [],
              errors: [
                { row_number: 2, error_message: "thieu ho ten" },
                { row_number: 3, error_message: "thieu nguon" },
              ],
            }),
          ),
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });
        result.current.mutate(new File(["x"], "leads.csv", { type: "text/csv" }));
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
      });

      it("moi dong deu vao duoc thi moi bao thanh cong", async () => {
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () =>
            HttpResponse.json({
              total_rows_processed: 3,
              successful_imports: 3,
              failed_imports: 0,
              created_lead_ids: [1, 2, 3],
              errors: [],
            }),
          ),
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });
        result.current.mutate(new File(["x"], "leads.csv", { type: "text/csv" }));
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(toast.success).toHaveBeenCalledTimes(1);
        expect(toast.warning).not.toHaveBeenCalled();
        expect(toast.error).not.toHaveBeenCalled();
      });

      it("tep khong co dong du lieu nao thi KHONG duoc bao xanh", async () => {
        // 🔴 Ca lot luoi cua ban truoc: nhanh `hong === 0` dung TRUOC nhanh
        // `ok === 0`, nen tep chi con hang tieu de (0 nhap / 0 hong) roi vao
        // nhanh xanh va bao "thanh cong: 0 lead da nhap" — dung cai bao xanh sai
        // ma commit nay sinh ra de go. Nguoi dung tai template ve, xoa dong vi du
        // roi tai len la ra ca nay.
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () =>
            HttpResponse.json({
              total_rows_processed: 0,
              successful_imports: 0,
              failed_imports: 0,
              created_lead_ids: [],
              errors: [],
            }),
          ),
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });
        result.current.mutate(new File(["x"], "leads.csv", { type: "text/csv" }));
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
        const [tieuDe] = (toast.error as ReturnType<typeof vi.fn>).mock
          .calls[0] as [string, { description?: string }];
        expect(tieuDe).toContain("không có dòng dữ liệu");
      });

      it("moi dong vao duoc nhung con canh bao thi van khong bao xanh", async () => {
        // `failed_imports === 0` khong con dong nghia voi "khong co gi de noi":
        // backend co the kem canh bao muc file (row_number = -1). Bao xanh luc do
        // la nuot mat canh bao duy nhat nguoi dung nhan duoc.
        server.use(
          http.post(`${API_BASE_URL}/api/leads/import`, async () =>
            HttpResponse.json({
              total_rows_processed: 2,
              successful_imports: 2,
              failed_imports: 0,
              created_lead_ids: [1, 2],
              errors: [
                { row_number: -1, error_message: "canh bao muc tep" },
              ],
            }),
          ),
        );

        const { result } = renderHook(() => useImportLeads(), {
          wrapper: createWrapper(),
        });
        result.current.mutate(new File(["x"], "leads.csv", { type: "text/csv" }));
        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.warning).toHaveBeenCalledTimes(1);
        const [, tuyChon] = (toast.warning as ReturnType<typeof vi.fn>).mock
          .calls[0] as [string, { description?: string }];
        expect(tuyChon.description).toContain("canh bao muc tep");
      });
    });

    describe("useExportLeads", () => {
      it("should export leads to CSV", async () => {
        // Mock URL.createObjectURL and URL.revokeObjectURL for JSDOM
        const createObjectURLMock = vi.fn(() => "blob:http://localhost/mock");
        const revokeObjectURLMock = vi.fn();
        window.URL.createObjectURL = createObjectURLMock;
        window.URL.revokeObjectURL = revokeObjectURLMock;

        const csvContent = "test,data";
        const encoder = new TextEncoder();
        const csvBuffer = encoder.encode(csvContent).buffer;

        server.use(
          http.get(`${API_BASE_URL}/api/leads/export`, () => {
            return HttpResponse.arrayBuffer(csvBuffer, {
              headers: {
                "Content-Type": "text/csv",
              },
            });
          })
        );

        const { result } = renderHook(() => useExportLeads(), {
          wrapper: createWrapper(),
        });

        result.current.mutate({ format: "csv" });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));

        expect(result.current.data).toBeDefined();
        expect(result.current.data).toBeInstanceOf(Blob);
      });
    });
  });
});
