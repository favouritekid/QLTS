// src/hooks/useLeads.ts
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AxiosError, isCancel } from "axios";
import { toast } from "sonner";
import { leadsApi } from "@/lib/api/leads";
import { api } from "@/lib/api/client";
import { isRefreshFailure } from "@/lib/api/refresh";
import { workflowContextKeys } from "@/hooks/useWorkflowContext";
import { myAppointmentsKey } from "@/hooks/useMyAppointments";
import type { SaveFailure } from "@/lib/stores/consultation-draft.store";
import type { ApiErrorResponse } from "@/types/api.types";
import type { ReopenRequestItem } from "@/lib/api/leads";
import type {
  Lead,
  LeadDetail,
  LeadCreate,
  LeadUpdate,
  LeadsPage,
  LeadListParams,
  AssignLead,
  BulkAssignLeads,
  BulkAssignResult,
  BulkUpdateStageResult,
  LeadAction,
  LeadImportResult,
  TimelineItem,
  LeadInsights,
  Consultation,
  ConsultationCreate,
  ConsultationCreateResult,
  ConsultationUpdate,
} from "@/types/lead.types";

// =====================================================================
// QUERY KEYS
// =====================================================================

export const leadsKeys = {
  all: ["leads"] as const,
  lists: () => [...leadsKeys.all, "list"] as const,
  list: (params?: LeadListParams) => [...leadsKeys.lists(), params] as const,
  details: () => [...leadsKeys.all, "detail"] as const,
  detail: (id: number) => [...leadsKeys.details(), id] as const,
  timeline: (id: number) => [...leadsKeys.all, "timeline", id] as const,
  insights: (id: number) => [...leadsKeys.all, "insights", id] as const,
  consultationStatusCounts: () =>
    [...leadsKeys.all, "consultationStatusCounts"] as const,
};

// =====================================================================
// QUERY INVALIDATION HELPERS
// =====================================================================

/**
 * Invalidate lead-related queries with optimized batching.
 * Only invalidates pipeline when a status-changing operation is performed.
 *
 * @param queryClient - React Query client
 * @param leadId - ID of the lead to invalidate
 * @param options - Control which queries to invalidate
 */
type InvalidationOptions = {
  detail?: boolean;
  timeline?: boolean;
  insights?: boolean;
  lists?: boolean;
  pipeline?: boolean;
};

const invalidateLeadQueries = (
  queryClient: ReturnType<typeof useQueryClient>,
  leadId: number,
  options: InvalidationOptions = {}
) => {
  const { detail = true, timeline = false, insights = false, lists = false, pipeline = false } = options;

  // Batch invalidations for better performance
  const invalidations: Promise<void>[] = [];

  if (detail) {
    invalidations.push(queryClient.invalidateQueries({ queryKey: leadsKeys.detail(leadId) }));
  }
  if (timeline) {
    invalidations.push(queryClient.invalidateQueries({ queryKey: leadsKeys.timeline(leadId) }));
  }
  if (insights) {
    invalidations.push(queryClient.invalidateQueries({ queryKey: leadsKeys.insights(leadId) }));
  }
  if (lists) {
    // Use refetchType: 'active' to only refetch visible queries
    invalidations.push(queryClient.invalidateQueries({
      queryKey: leadsKeys.lists(),
      refetchType: 'active'
    }));
  }
  if (pipeline) {
    invalidations.push(queryClient.invalidateQueries({
      queryKey: ["pipeline"],
      refetchType: 'active'
    }));
  }

  return Promise.all(invalidations);
};

/**
 * Invalidate + AWAIT mọi query mà một mutation consultation có thể ảnh hưởng.
 *
 * FE6/FE7 (consultation-hardening): các hook consultation trước đây (a) BỎ SÓT
 * `myAppointmentsKey` → widget "Nhịp hẹn" của officer stale tới 60s sau khi
 * thêm/sửa/dời lịch hẹn, và (b) chỉ `await` mỗi lần invalidate detail, phần còn
 * lại fire-and-forget → dễ đọc snapshot cũ ngay sau mutation
 * ([[react-stale-snapshot-and-await-invalidate]]). Gom về một chỗ để await-all
 * mang tính cấu trúc.
 *
 * @param statusChanged - mutation có làm lead ĐỔI giai đoạn tư vấn không. false
 *   (sửa ghi chú / chỉ dời lịch) → vẫn refresh lists + Nhịp hẹn (thẻ lead + lịch
 *   hẹn đổi) nhưng BỎ QUA pipeline board + workflow-context (nặng, không đổi).
 */
async function invalidateAfterConsultationMutation(
  queryClient: ReturnType<typeof useQueryClient>,
  leadId: number,
  { statusChanged }: { statusChanged: boolean }
) {
  const invalidations: Promise<void>[] = [
    queryClient.invalidateQueries({
      queryKey: leadsKeys.detail(leadId),
      exact: true,
      refetchType: "active",
    }),
    queryClient.invalidateQueries({
      queryKey: leadsKeys.timeline(leadId),
      exact: true,
      refetchType: "active",
    }),
    // Thẻ lead trong list mang last_consultation_at / consultation_count / chip
    // trạng thái; widget "Nhịp hẹn" re-bucket khi có/đổi lịch hẹn. myAppointmentsKey
    // KHÔNG nằm dưới leadsKeys.lists() nên phải invalidate riêng.
    queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: "active" }),
    queryClient.invalidateQueries({ queryKey: myAppointmentsKey, refetchType: "active" }),
  ];

  if (statusChanged) {
    // ["pipeline"] trần phủ CẢ board LẪN ["pipeline","allowedNextStatuses"].
    invalidations.push(
      queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: "active" }),
      queryClient.invalidateQueries({
        queryKey: workflowContextKeys.byLead(leadId),
        exact: true,
        refetchType: "active",
      })
    );
  }

  await Promise.all(invalidations);
}

// =====================================================================
// QUERIES (READ) - LEADS
// =====================================================================

/**
 * Get paginated leads list with optional filters
 *
 * ✅ PHASE 1 - WEEK 1: Support initialData from Server Components
 *
 * @param params - Filter parameters
 * @param options - Query options including initialData
 *
 * @example
 * ```tsx
 * // Client-side only
 * const { data, isLoading } = useLeads({ page: 1 });
 *
 * // With initialData from Server Component
 * const { data } = useLeads({ page: 1 }, { initialData });
 * ```
 */
export function useLeads(
  params?: LeadListParams,
  options?: { initialData?: LeadsPage }
) {
  return useQuery<LeadsPage, AxiosError<ApiErrorResponse>>({
    queryKey: leadsKeys.list(params),
    queryFn: async () => {
      const data = await leadsApi.getLeads(params);
      if (!data) throw new Error("Failed to fetch leads");
      return data;
    },
    staleTime: 1000 * 5, // 5 seconds - shorter for real-time updates
    gcTime: 1000 * 60 * 5, // 5 minutes in cache
    initialData: options?.initialData,
    // Keep the previous page visible while a new query is fetching so the
    // table does not flash back to a skeleton when filters switch (e.g.
    // post-hydration localStorage restore, pagination, sort, etc.).
    placeholderData: (previousData) => previousData,
  });
}

/**
 * Scope-only lead counts per consultation_status_id for the "Giai đoạn" filter
 * tree. Honours the caller's RBAC scope (BE get_lead_list_filter) but ignores
 * secondary filters → a stable navigation map. Fetched once (page_size=1) and
 * cached; the tree reads parent (Σ leaves) + leaf counts. Key "__null__" =
 * leads with no consultation_status. See LEAD_STAGE_TREE_FILTER_PLAN.
 */
export function useConsultationStatusCounts(enabled: boolean = true) {
  return useQuery<Record<string, number> | null, AxiosError<ApiErrorResponse>>({
    queryKey: leadsKeys.consultationStatusCounts(),
    queryFn: async () => {
      const res = await api.get<LeadsPage>("/api/leads", {
        params: { page: 1, page_size: 1, with_status_counts: true },
      });
      return res.data.consultation_status_counts ?? null;
    },
    enabled,
    // staleTime 0 → refetch on each drawer open (the Sheet remounts the Panel),
    // so branch counts are fresh after a status change without wiring every
    // mutation. No window-focus refetch to avoid churn while the drawer is open.
    staleTime: 0,
    gcTime: 1000 * 60 * 5,
    refetchOnWindowFocus: false,
  });
}

/**
 * Get a single lead by ID
 *
 * @example
 * ```tsx
 * const { data: lead, isLoading } = useLead(123);
 * ```
 */
export function useLead(
  id: number,
  enabled: boolean = true,
  options?: { initialData?: LeadDetail }
) {
  // GET /leads/{id} returns LeadDetail (Lead + permissions/available_actions/action_blockers).
  // Other endpoints (update/create/assign) return plain Lead — see useUpdateLead for cache merge strategy.
  return useQuery<LeadDetail, AxiosError<ApiErrorResponse>>({
    queryKey: leadsKeys.detail(id),
    queryFn: async () => {
      const data = (await leadsApi.getLead(id)) as LeadDetail | null;
      if (!data) throw new Error("Failed to fetch lead");
      return data;
    },
    enabled: enabled && !!id,
    initialData: options?.initialData,
    // ✅ FIX: Increased staleTime to reduce unnecessary re-fetches
    // Invalidation will still trigger refetch when needed (e.g., after mutations)
    staleTime: 1000 * 30, // 30 seconds - allows caching while mutations still trigger updates
    gcTime: 1000 * 60 * 5, // 5 minutes in cache
  });
}

/**
 * Máy chủ nói lead này không được xem nữa (không có quyền, không còn). Chỉ những mã này mới đáng thay cả màn đang mở — form có thể
 * đang ghi dở; hết phiên, quá giờ, bị giới hạn lượt hay máy chủ lỗi đều không nói gì về lead.
 */
export function isLeadInaccessible(error: AxiosError<ApiErrorResponse> | null): boolean {
  return [403, 404, 410].includes(error?.response?.status ?? 0);
}

/**
 * Get lead reassign quota for current user
 */
import { type ReassignQuota } from "@/lib/api/leads";

export function useReassignQuota(enabled: boolean = true) {
  return useQuery<ReassignQuota>({
    queryKey: ["leads", "reassign-quota"],
    queryFn: async () => {
      const data = await leadsApi.getReassignQuota();
      if (!data) throw new Error("Failed to fetch reassign quota");
      return data;
    },
    staleTime: 1000 * 60, // 1 minute
    enabled,
  });
}

/**
 * Get timeline events for a lead
 *
 * @example
 * ```tsx
 * const { data: timeline } = useLeadTimeline(123);
 * ```
 */
export function useLeadTimeline(
  leadId: number,
  options?: { initialData?: TimelineItem[] }
) {
  return useQuery<TimelineItem[], AxiosError<ApiErrorResponse>>({
    queryKey: leadsKeys.timeline(leadId),
    queryFn: async () => {
      const data = await leadsApi.getLeadTimeline(leadId);
      if (!data) throw new Error("Failed to fetch lead timeline");
      return data;
    },
    enabled: !!leadId,
    staleTime: 1000 * 30, // 30 seconds
    initialData: options?.initialData,
  });
}

/**
 * Get AI-powered insights for a lead
 *
 * @example
 * ```tsx
 * const { data: insights } = useLeadInsights(123);
 * ```
 */
export function useLeadInsights(
  leadId: number,
  options?: { initialData?: LeadInsights }
) {
  return useQuery<LeadInsights, AxiosError<ApiErrorResponse>>({
    queryKey: leadsKeys.insights(leadId),
    queryFn: async () => {
      const data = await leadsApi.getLeadInsights(leadId);
      if (!data) throw new Error("Failed to fetch lead insights");
      return data;
    },
    enabled: !!leadId,
    staleTime: 1000 * 30, // 30 seconds - reduced for better responsiveness after lead updates
    gcTime: 1000 * 60 * 10, // 10 minutes in cache
    initialData: options?.initialData,
  });
}

// =====================================================================
// MUTATIONS (CREATE, UPDATE, DELETE) - LEADS
// =====================================================================

/**
 * Create a new lead
 *
 * @example
 * ```tsx
 * const createLead = useCreateLead();
 *
 * createLead.mutate({
 *   full_name: 'John Doe',
 *   email: 'john@example.com',
 *   phone: '0909123456',
 *   source: 'website',
 *   unit_id: 1,
 * });
 * ```
 */
export function useCreateLead() {
  const queryClient = useQueryClient();

  return useMutation<Lead, AxiosError<ApiErrorResponse>, LeadCreate>({
    mutationFn: async (data) => {
      return await leadsApi.createLead(data);
    },
    onSuccess: async (newLead) => {
      toast.success("Tạo lead thành công!", {
        description: newLead.full_name,
      });

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },
    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : error.response?.data?.message || error.message || "Không thể tạo lead mới";
      toast.error("Tạo lead thất bại", { description: message });
    },
  });
}

/**
 * Update an existing lead
 *
 * @example
 * ```tsx
 * const updateLead = useUpdateLead();
 *
 * updateLead.mutate({
 *   id: 123,
 *   data: { full_name: 'Jane Doe' }
 * });
 * ```
 */
export function useUpdateLead() {
  const queryClient = useQueryClient();

  return useMutation<
    Lead,
    AxiosError<ApiErrorResponse>,
    { id: number; data: LeadUpdate },
    { previousLead: LeadDetail | undefined }
  >({
    mutationFn: async ({ id, data }) => {
      return await leadsApi.updateLead(id, data);
    },

    // Optimistic update
    onMutate: async ({ id, data }) => {
      // Cancel any outgoing refetches
      await queryClient.cancelQueries({ queryKey: leadsKeys.detail(id) });

      // Snapshot the previous value (cached as LeadDetail from GET /leads/{id})
      const previousLead = queryClient.getQueryData<LeadDetail>(leadsKeys.detail(id));

      // Optimistically update the cache (only merge scalar fields to avoid corrupting nested objects)
      // Preserve LeadDetail gate fields (permissions/available_actions/action_blockers) via spread.
      if (previousLead) {
        const scalarUpdates: Partial<Lead> = {};
        for (const [key, value] of Object.entries(data)) {
          // Allow null (clears nullable fields like email, phone2, offering_id).
          // typeof null === "object" in JS, so must check for null explicitly.
          if (value !== undefined && (value === null || typeof value !== "object")) {
            (scalarUpdates as Record<string, unknown>)[key] = value;
          }
        }
        queryClient.setQueryData<LeadDetail>(leadsKeys.detail(id), {
          ...previousLead,
          ...scalarUpdates,
        });
      }

      return { previousLead };
    },

    // Rollback on error
    onError: (err, variables, context) => {
      if (context?.previousLead) {
        queryClient.setQueryData(leadsKeys.detail(variables.id), context.previousLead);
      }

      const detail = err.response?.data?.detail;
      const errorMessage =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : err.response?.data?.message || err.message || "Không thể cập nhật lead";

      // ✅ Phase 2: Actionable toast with retry button
      toast.error("Cập nhật lead thất bại", {
        description: errorMessage,
        duration: 10000,
      });
    },

    onSuccess: async (updatedLead) => {
      toast.success("Cập nhật lead thành công!", {
        description: updatedLead.full_name,
      });

      // Merge update response (plain Lead) into cached LeadDetail ONLY when a
      // prior detail entry exists — else skip seeding. Reason: the update
      // endpoint returns plain `Lead` without gate fields
      // (permissions/available_actions/action_blockers). If no detail cache
      // exists yet (e.g. update triggered from list/dialog without visiting
      // detail page), casting plain Lead to LeadDetail would pollute the cache
      // with missing gate fields. A later create-page visit could render the
      // stale cache first and fall back to permissive UI before refetch lands.
      // Instead: leave cache empty, let useLead fetch a fresh LeadDetail.
      const existingDetail = queryClient.getQueryData<LeadDetail>(
        leadsKeys.detail(updatedLead.id),
      );
      if (existingDetail) {
        queryClient.setQueryData<LeadDetail>(leadsKeys.detail(updatedLead.id), {
          ...existingDetail,
          ...updatedLead,
        });
      }

      // Invalidate detail WITHOUT refetchType filter so the stale mark persists
      // even if no observer is active right now — next useLead() mount refetches.
      // Other queries stay on active-only to avoid background work.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.detail(updatedLead.id) }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.timeline(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.insights(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },
  });
}

/**
 * Delete a lead
 *
 * @example
 * ```tsx
 * const deleteLead = useDeleteLead();
 * deleteLead.mutate(123);
 * ```
 */
export function useDeleteLead() {
  const queryClient = useQueryClient();

  return useMutation<void, AxiosError<ApiErrorResponse>, number, { deletedLeadId: number }>({
    mutationFn: async (id) => {
      await leadsApi.deleteLead(id);
    },

    // Store lead ID in context for onSuccess
    onMutate: async (id) => {
      // Cancel any outgoing refetches to avoid race conditions
      await queryClient.cancelQueries({ queryKey: leadsKeys.detail(id) });
      return { deletedLeadId: id };
    },

    onSuccess: async (_, __, context) => {
      toast.success("Xóa lead thành công!");

      // Invalidate the specific lead's queries
      if (context?.deletedLeadId) {
        queryClient.invalidateQueries({ queryKey: leadsKeys.detail(context.deletedLeadId) });
        queryClient.invalidateQueries({ queryKey: leadsKeys.timeline(context.deletedLeadId) });
        queryClient.invalidateQueries({ queryKey: leadsKeys.insights(context.deletedLeadId) });
      }
      await queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' });
      queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Không thể xóa lead";
      
      // ✅ Phase 2: Actionable toast with longer duration
      toast.error("Xóa lead thất bại", {
        description: message,
        duration: 10000,
      });
    },
  });
}

// =====================================================================
// MUTATIONS - LEAD ASSIGNMENT
// =====================================================================

/**
 * Assign a lead to an officer
 *
 * @example
 * ```tsx
 * const assignLead = useAssignLead();
 *
 * assignLead.mutate({
 *   leadId: 123,
 *   data: {
 *     officer_id: 5,
 *     reason: 'Has expertise in this field',
 *   }
 * });
 * ```
 */
export function useAssignLead() {
  const queryClient = useQueryClient();

  return useMutation<
    Lead,
    AxiosError<ApiErrorResponse>,
    { leadId: number; data: AssignLead }
  >({
    mutationFn: async ({ leadId, data }) => {
      return await leadsApi.assignLead(leadId, data);
    },

    onSuccess: async (updatedLead) => {
      toast.success("Phân công lead thành công!", {
        description: `Đã phân công cho tư vấn viên #${updatedLead.assigned_officer_id}`,
      });

      // Invalidate queries
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.detail(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.timeline(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : error.response?.data?.message || error.message || "Không thể phân công lead";
      toast.error("Phân công thất bại", { description: message });
    },
  });
}

/**
 * Bulk assign multiple leads to officers
 *
 * @example
 * ```tsx
 * const bulkAssign = useBulkAssignLeads();
 *
 * bulkAssign.mutate({
 *   lead_ids: [1, 2, 3],
 *   officer_id: 5,
 *   reason: 'Batch assignment',
 * });
 * ```
 */
export function useBulkAssignLeads() {
  const queryClient = useQueryClient();

  return useMutation<
    BulkAssignResult,
    AxiosError<ApiErrorResponse>,
    BulkAssignLeads
  >({
    mutationFn: async (data) => {
      return await leadsApi.bulkAssignLeads(data);
    },

    onSuccess: async (result) => {
      toast.success(`Phân công thành công ${result.successful}/${result.total} lead`);
      if (result.failed > 0) {
        toast.warning(`${result.failed} lead không thể phân công`);
      }

      // Invalidate lead lists and pipeline — don't wipe individual lead details
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Phân công hàng loạt thất bại";
      toast.error("Lỗi phân công", { description: message });
    },
  });
}

/**
 * Bulk update leads pipeline stage
 * ✅ Option B: Bulk Stage Change
 *
 * @example
 * ```tsx
 * const bulkUpdateStage = useBulkUpdateLeadsStage();
 *
 * bulkUpdateStage.mutate({
 *   lead_ids: [1, 2, 3],
 *   pipeline_stage_id: 'stage_2',
 * });
 * ```
 */
export function useBulkUpdateLeadsStage() {
  const queryClient = useQueryClient();

  return useMutation<
    BulkUpdateStageResult,
    AxiosError<ApiErrorResponse>,
    { lead_ids: number[]; pipeline_stage_id: string }
  >({
    mutationFn: async (data) => {
      return await leadsApi.bulkUpdateLeadsStage(data);
    },

    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Cập nhật giai đoạn thất bại";
      toast.error("Lỗi cập nhật", { description: message });
    },
  });
}

/**
 * Bulk delete leads
 * ✅ Option B: Bulk Delete
 *
 * @example
 * ```tsx
 * const bulkDelete = useBulkDeleteLeads();
 *
 * bulkDelete.mutate({
 *   lead_ids: [1, 2, 3],
 * });
 * ```
 */
export function useBulkDeleteLeads() {
  const queryClient = useQueryClient();

  return useMutation<
    { message: string; deleted_count: number; skipped?: Array<{ lead_id: number; reason: string }> },
    AxiosError<ApiErrorResponse>,
    { lead_ids: number[] }
  >({
    mutationFn: async (data) => {
      return await leadsApi.bulkDeleteLeads(data);
    },

    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
      ]);
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Xóa hàng loạt thất bại";
      toast.error("Lỗi xóa", { description: message });
    },
  });
}

// =====================================================================
// MUTATIONS - LEAD ACTIONS
// =====================================================================

/**
 * Perform an action on a lead (reject, convert, mark_lost, etc.)
 *
 * @example
 * ```tsx
 * const performAction = usePerformLeadAction();
 *
 * performAction.mutate({
 *   leadId: 123,
 *   action: 'reject',
 *   reason: 'Not qualified',
 * });
 * ```
 */
export function usePerformLeadAction() {
  const queryClient = useQueryClient();

  return useMutation<
    Lead,
    AxiosError<ApiErrorResponse>,
    { leadId: number; data: LeadAction }
  >({
    mutationFn: async ({ leadId, data }) => {
      return await leadsApi.performLeadAction(leadId, data);
    },

    onSuccess: async (updatedLead, variables) => {
      const actionMessages: Record<string, string> = {
        reject: "Đã từ chối lead",
        convert: "Chuyển đổi lead thành công!",
        reassign: "Phân công lại thành công!",
        mark_lost: "Đã đánh dấu thất bại",
        reopen: "Đã mở lại lead",
      };

      toast.success(actionMessages[variables.data.action] || "Thao tác thành công", {
        description: updatedLead.full_name,
      });

      // Invalidate queries
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.detail(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: leadsKeys.timeline(updatedLead.id), refetchType: 'active' }),
        queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' }),
        // ✅ FIX BUG-17: Invalidate workflow context so current_phase/allowed_statuses refresh
        queryClient.invalidateQueries({
          queryKey: workflowContextKeys.byLead(updatedLead.id),
          exact: true,
          refetchType: 'active',
        }),
      ]);
    },

    onError: (error, variables) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : `Thao tác ${variables.data.action} thất bại`;
      toast.error("Lỗi thao tác", { description: message });
    },
  });
}



// =====================================================================
// MUTATIONS - CONSULTATIONS
// =====================================================================

export interface AddConsultationVariables {
  leadId: number;
  data: ConsultationCreate;
  /**
   * Có tên thì câu báo nói rõ là lead nào — cần khi lượt lưu có thể xong lúc người dùng đã sang lead khác.
   * Không truyền thì câu báo giữ như cũ.
   */
  leadName?: string;
  /** Người đã ghi lượt này; máy chủ từ chối nếu phiên lúc nhận lệnh là của người khác. */
  senderId?: number;
}

export interface UseAddConsultationOptions {
  /**
   * Người gọi TỰ báo lỗi cho người dùng, bằng `describeAddConsultationError` — để mỗi lượt hỏng chỉ có một câu báo. Câu đã lưu
   * và câu "không đổi trạng thái" vẫn do hook in.
   */
  silentError?: boolean;
  /**
   * Hỏi lúc lệnh THÀNH CÔNG, với đúng đối tượng đã đưa cho `mutate`: `false` ⇒ không in câu nào, vì người gửi không còn là người
   * đang nhìn màn hình mà các câu ấy có tên lead.
   */
  canAnnounceSuccess?: (variables: AddConsultationVariables) => boolean;
  /**
   * Gọi ngay khi máy chủ xác nhận đã ghi, TRƯỚC khi tải lại dữ liệu liên quan: lượt tải lại có thể treo, mà lượt ghi thì đã xong.
   */
  onRecorded?: (variables: AddConsultationVariables) => void;
  /**
   * Mặc định của React Query là treo lệnh khi trình duyệt báo mất mạng rồi tự gửi lúc có mạng lại. `true` ⇒ gửi ngay và hỏng
   * ngay: người dùng được báo, và không có lệnh nào nằm chờ để rồi đi bằng phiên khác.
   */
  failFastOffline?: boolean;
}

/**
 * Quá chừng này không có câu trả lời thì thôi chờ: ô ghi dở khoá trong lúc lưu, chờ mãi là khoá mãi. Ngắn hơn hạn chờ của lớp
 * proxy (60 giây). Tính cho CẢ lệnh, gồm lúc chờ làm mới phiên rồi gửi lại.
 */
const SAVE_TIMEOUT_MS = 30_000;

class SaveTimeoutError extends Error {
  constructor() {
    super("Quá lâu không thấy máy chủ trả lời");
    this.name = "SaveTimeoutError";
  }
}

async function withSaveDeadline<T>(send: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const expired = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      // Báo hết hạn TRƯỚC khi huỷ: lỗi "đã huỷ" của lệnh nghĩa là chắc chắn chưa gửi, còn ở đây máy chủ có thể đã nhận.
      reject(new SaveTimeoutError());
      controller.abort();
    }, SAVE_TIMEOUT_MS);
  });
  try {
    return await Promise.race([send(controller.signal), expired]);
  } finally {
    clearTimeout(timer);
  }
}

/** Lệnh hỏng mà trình duyệt mất mạng từ trước lúc gửi tới tận lúc hỏng ⇒ chưa hề rời máy. */
const neverLeftBrowser = new WeakSet<object>();

/** Trình duyệt chỉ nói `false` khi chắc chắn không có mạng; `true` thì không bảo đảm gì. */
function isBrowserOffline(): boolean {
  return typeof navigator !== "undefined" && navigator.onLine === false;
}

/**
 * Lỗi mà không biết máy chủ đã ghi hay chưa: không có phản hồi (gồm cả hết hạn chờ), hoặc 5xx (máy chủ có thể ghi xong rồi mới
 * lỗi; lớp proxy có thể trả lời thay). Chắc chắn CHƯA ghi: máy chủ từ chối (4xx, kể cả khi lỗi về tới đây là của lượt làm mới
 * phiên theo sau), ứng dụng tự chặn trước khi gửi, hoặc trình duyệt mất mạng từ trước khi gửi.
 */
function isSaveOutcomeUnknown(error: AxiosError<ApiErrorResponse>): boolean {
  if (isCancel(error) || isRefreshFailure(error) || neverLeftBrowser.has(error)) return false;
  const status = error.response?.status;
  return status === undefined || status >= 500;
}

function readErrorDetail(error: AxiosError<ApiErrorResponse>): string | undefined {
  const detail = error.response?.data?.detail;
  if (typeof detail === "string") return detail;
  return Array.isArray(detail) ? detail.map((e) => e.msg).join(", ") : undefined;
}

/** Lượt lưu hỏng nói bằng lời — MỘT nguồn cho câu báo của hook, thông báo của bộ lưu và form. */
export function describeAddConsultationError(thrown: unknown): SaveFailure {
  const error = thrown as AxiosError<ApiErrorResponse>;
  const detail = readErrorDetail(error);
  if (!isSaveOutcomeUnknown(error)) {
    const fallback = neverLeftBrowser.has(error)
      ? "Trình duyệt đang mất mạng nên lệnh lưu chưa được gửi đi."
      : "Thêm tư vấn thất bại";
    return { uncertain: false, reason: detail || fallback };
  }
  const cause = error.response
    ? "Máy chủ báo lỗi giữa chừng nên có thể đã ghi rồi."
    : thrown instanceof SaveTimeoutError
      ? "Quá lâu không thấy máy chủ trả lời nên có thể đã ghi rồi."
      : "Mất kết nối khi đang gửi nên máy chủ có thể đã nhận.";
  return {
    uncertain: true,
    reason: `${detail ? `${detail}\n` : ""}${cause} Xem dòng thời gian của lead trước khi lưu lại.`,
  };
}

export function addConsultationErrorTitle(
  leadName: string | undefined,
  { uncertain }: Pick<SaveFailure, "uncertain">
): string {
  const target = leadName ? ` cho ${leadName}` : "";
  return uncertain
    ? `Chưa rõ đã lưu tư vấn${target} hay chưa`
    : `Chưa lưu được tư vấn${target}`;
}

/**
 * Add a consultation to a lead
 *
 * @example
 * ```tsx
 * const addConsultation = useAddConsultation();
 *
 * addConsultation.mutate({
 *   leadId: 123,
 *   data: {
 *     scheduled_at: '2025-01-15T10:00:00',
 *     notes: 'Initial consultation',
 *     consultation_status_id: 1,
 *   }
 * });
 * ```
 */
export function useAddConsultation(options?: UseAddConsultationOptions) {
  const queryClient = useQueryClient();

  return useMutation<
    ConsultationCreateResult,
    AxiosError<ApiErrorResponse>,
    AddConsultationVariables
  >({
    networkMode: options?.failFastOffline ? "always" : undefined,
    mutationFn: async ({ leadId, data, senderId }) => {
      const offlineAtSend = isBrowserOffline();
      try {
        return await withSaveDeadline((signal) =>
          leadsApi.addConsultation(leadId, data, { senderId, signal })
        );
      } catch (error) {
        // Ba mươi giây đủ để mạng về rồi mất lại: hết hạn thì không bao giờ còn chắc là chưa gửi.
        if (error instanceof SaveTimeoutError) throw error;
        // Vẫn thử gửi khi trình duyệt báo mất mạng (có máy báo sai). Mạng về giữa chừng thì không còn chắc là chưa gửi; máy chủ
        // đã trả lời thì lệnh đã tới nơi, dù trình duyệt nói gì.
        const isAnswered = Boolean((error as AxiosError | undefined)?.response);
        if (offlineAtSend && isBrowserOffline() && !isAnswered && error instanceof Error) {
          neverLeftBrowser.add(error);
        }
        throw error;
      }
    },

    onSuccess: async (result, variables) => {
      const { leadId, leadName } = variables;
      const canAnnounce = options?.canAnnounceSuccess?.(variables) ?? true;
      if (canAnnounce) {
        toast.success(
          leadName
            ? `Ghi nhận tư vấn thành công cho ${leadName}!`
            : "Ghi nhận tư vấn thành công!"
        );
      }

      // ✅ PR4: Warn when soft-terminal guard blocked status update
      if (canAnnounce && !result.status_updated && result.terminal_guard_reason) {
        toast.warning(
          leadName
            ? `${leadName}: ${result.terminal_guard_reason}`
            : result.terminal_guard_reason,
          { duration: 6000 }
        );
      }

      options?.onRecorded?.(variables);

      // FE6/FE7: refresh + await tất cả query bị ảnh hưởng (gồm widget "Nhịp
      // hẹn"). Chỉ đụng pipeline/workflow khi lead THỰC SỰ đổi giai đoạn
      // (result.status_updated = nguồn sự thật từ BE — thin-client).
      await invalidateAfterConsultationMutation(queryClient, leadId, {
        statusChanged: result.status_updated,
      });
    },

    onError: (error, { leadId, leadName }) => {
      const failure = describeAddConsultationError(error);
      if (failure.uncertain) {
        // Người dùng được dặn xem dòng thời gian: nó phải là bản mới, không phải bản tải từ trước lượt gửi. Lượt đọc phát ra từ
        // trước mà chưa về thì bỏ, nếu không nó về sau và trông như bản mới.
        void queryClient.cancelQueries({ queryKey: leadsKeys.timeline(leadId) });
        void invalidateLeadQueries(queryClient, leadId, { timeline: true });
      }
      if (options?.silentError) return;

      // Chưa rõ thì luôn phải nói là chưa rõ, có tên lead hay không: bấm lại lúc này có thể ghi trùng.
      const isNamedOrUncertain = Boolean(leadName) || failure.uncertain;
      toast.error(isNamedOrUncertain ? addConsultationErrorTitle(leadName, failure) : "Lỗi tư vấn", {
        description: failure.reason,
      });
    },
  });
}

/**
 * Reopen a consultation-terminal lead (sts20 → sts04). Manager/admin only —
 * the button visibility is gated by ``lead.permissions.can_reopen`` from the API.
 *
 * @example
 * ```tsx
 * const reopen = useReopenLead();
 * reopen.mutate({ leadId: 123, reason: "Khách đổi ý, muốn tư vấn lại" });
 * ```
 */
export function useReopenLead() {
  const queryClient = useQueryClient();

  return useMutation<
    Lead,
    AxiosError<ApiErrorResponse>,
    { leadId: number; reason: string }
  >({
    mutationFn: async ({ leadId, reason }) => {
      return await leadsApi.reopenLead(leadId, { reason });
    },

    onSuccess: async (_updatedLead, { leadId }) => {
      toast.success("Đã mở lại tư vấn", {
        description: "Lead trở về trạng thái tư vấn — bạn có thể tiếp tục.",
      });

      // Detail (cờ permissions + status đổi) + timeline + lists + workflow context.
      await queryClient.invalidateQueries({
        queryKey: leadsKeys.detail(leadId),
        exact: true,
        refetchType: "active",
      });
      queryClient.invalidateQueries({
        queryKey: leadsKeys.timeline(leadId),
        exact: true,
        refetchType: "active",
      });
      queryClient.invalidateQueries({
        queryKey: leadsKeys.lists(),
        refetchType: "active",
      });
      queryClient.invalidateQueries({
        queryKey: workflowContextKeys.byLead(leadId),
        exact: true,
        refetchType: "active",
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Không thể mở lại tư vấn";
      toast.error("Lỗi mở lại tư vấn", { description: message });
    },
  });
}

// =====================================================================
// REOPEN REQUESTS (Phase B) — officer xin → manager/admin duyệt
// =====================================================================

export const reopenRequestKeys = {
  all: ["reopen-requests"] as const,
  list: (status?: string) =>
    [...reopenRequestKeys.all, "list", status ?? "all"] as const,
};

function _reopenErr(fallback: string) {
  return (error: AxiosError<ApiErrorResponse>) => {
    const detail = error.response?.data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((e) => e.msg).join(", ")
          : fallback;
    toast.error(fallback, { description: message });
  };
}

/** Inbox duyệt (manager/admin) — IDOR-scoped ở backend. */
export function useReopenRequests(status?: string) {
  return useQuery<ReopenRequestItem[], AxiosError<ApiErrorResponse>>({
    queryKey: reopenRequestKeys.list(status),
    queryFn: () => leadsApi.listReopenRequests(status),
  });
}

/** Officer XIN mở lại lead. */
export function useCreateReopenRequest() {
  const queryClient = useQueryClient();
  return useMutation<
    ReopenRequestItem,
    AxiosError<ApiErrorResponse>,
    { leadId: number; reason: string }
  >({
    mutationFn: ({ leadId, reason }) =>
      leadsApi.createReopenRequest(leadId, { reason }),
    onSuccess: async (_d, { leadId }) => {
      toast.success("Đã gửi yêu cầu mở lại", {
        description: "Yêu cầu đang chờ quản lý duyệt.",
      });
      await queryClient.invalidateQueries({
        queryKey: leadsKeys.detail(leadId),
        exact: true,
        refetchType: "active",
      });
      queryClient.invalidateQueries({ queryKey: reopenRequestKeys.all });
    },
    onError: _reopenErr("Không gửi được yêu cầu mở lại"),
  });
}

/** Manager/admin DUYỆT yêu cầu → lead mở lại. */
export function useApproveReopenRequest() {
  const queryClient = useQueryClient();
  return useMutation<
    ReopenRequestItem,
    AxiosError<ApiErrorResponse>,
    { requestId: number; note?: string }
  >({
    mutationFn: ({ requestId, note }) =>
      leadsApi.approveReopenRequest(requestId, { note }),
    onSuccess: (r) => {
      toast.success("Đã duyệt — lead được mở lại");
      queryClient.invalidateQueries({ queryKey: reopenRequestKeys.all });
      queryClient.invalidateQueries({
        queryKey: leadsKeys.detail(r.lead_id),
        exact: true,
        refetchType: "active",
      });
      queryClient.invalidateQueries({ queryKey: leadsKeys.lists() });
    },
    onError: _reopenErr("Không duyệt được yêu cầu"),
  });
}

/** Manager/admin TỪ CHỐI yêu cầu (note bắt buộc). */
export function useRejectReopenRequest() {
  const queryClient = useQueryClient();
  return useMutation<
    ReopenRequestItem,
    AxiosError<ApiErrorResponse>,
    { requestId: number; note: string }
  >({
    mutationFn: ({ requestId, note }) =>
      leadsApi.rejectReopenRequest(requestId, { note }),
    onSuccess: () => {
      toast.success("Đã từ chối yêu cầu");
      queryClient.invalidateQueries({ queryKey: reopenRequestKeys.all });
    },
    onError: _reopenErr("Không từ chối được yêu cầu"),
  });
}

/** Officer HỦY yêu cầu pending của chính mình. */
export function useCancelReopenRequest() {
  const queryClient = useQueryClient();
  return useMutation<
    ReopenRequestItem,
    AxiosError<ApiErrorResponse>,
    { requestId: number; leadId?: number }
  >({
    mutationFn: ({ requestId }) => leadsApi.cancelReopenRequest(requestId),
    onSuccess: (_d, { leadId }) => {
      toast.success("Đã hủy yêu cầu mở lại");
      queryClient.invalidateQueries({ queryKey: reopenRequestKeys.all });
      if (leadId) {
        queryClient.invalidateQueries({
          queryKey: leadsKeys.detail(leadId),
          exact: true,
          refetchType: "active",
        });
      }
    },
    onError: _reopenErr("Không hủy được yêu cầu"),
  });
}

/**
 * Update a consultation (admin: all, officer: most recent only)
 *
 * @example
 * ```tsx
 * const updateConsultation = useUpdateConsultation();
 * updateConsultation.mutate({
 *   leadId: 123,
 *   consultationId: 456,
 *   data: { notes: "Updated notes", status_id: "sts02" }
 * });
 * ```
 */
export function useUpdateConsultation() {
  const queryClient = useQueryClient();

  return useMutation<
    Consultation,
    AxiosError<ApiErrorResponse>,
    { leadId: number; consultationId: number; data: ConsultationUpdate }
  >({
    mutationFn: async ({ leadId, consultationId, data }) => {
      return await leadsApi.updateConsultation(leadId, consultationId, data);
    },

    onSuccess: async (_consultation, { leadId, data }) => {
      toast.success("Cập nhật tư vấn thành công!");

      // FE6/FE7: luôn refresh detail+timeline+lists+Nhịp hẹn (dời lịch / sửa ghi
      // chú vẫn đổi thẻ lead + lịch hẹn); chỉ đụng pipeline/workflow khi ĐỔI
      // trạng thái. data.status_id chỉ có mặt khi khác trạng thái hiện tại (FE5).
      await invalidateAfterConsultationMutation(queryClient, leadId, {
        statusChanged: !!data.status_id,
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e: { msg: string }) => e.msg).join(", ")
            : "Cập nhật tư vấn thất bại";
      toast.error("Lỗi cập nhật", { description: message });
    },
  });
}

/**
 * Delete a consultation (admin: all, officer: most recent only)
 *
 * Shows an undo toast that allows restoring the consultation within 10 seconds.
 *
 * @example
 * ```tsx
 * const deleteConsultation = useDeleteConsultation();
 * deleteConsultation.mutate({ leadId: 123, consultationId: 456 });
 * ```
 */
export function useDeleteConsultation() {
  const queryClient = useQueryClient();

  return useMutation<
    void,
    AxiosError<ApiErrorResponse>,
    { leadId: number; consultationId: number }
  >({
    mutationFn: async ({ leadId, consultationId }) => {
      await leadsApi.deleteConsultation(leadId, consultationId);
    },

    onSuccess: async (_, { leadId, consultationId }) => {
      // FE6/FE7: xóa cuộc mới nhất có thể revert giai đoạn lead (B1/B2 BE) →
      // statusChanged=true để refresh cả pipeline/workflow.
      await invalidateAfterConsultationMutation(queryClient, leadId, {
        statusChanged: true,
      });

      // ✅ UNDO TOAST: Show toast with undo button for 10 seconds
      toast.success("Đã xóa ghi nhận tư vấn", {
        description: "Bấm Hoàn tác để khôi phục",
        duration: 10000, // 10 seconds
        // #7 (review-2): pointer-events:auto cho nút "Hoàn tác" giờ đặt GLOBAL ở
        // providers.tsx (toastOptions.classNames.actionButton) — nhất quán với
        // mọi action toast khác, không còn className lẻ trên cả toast.
        action: {
          label: "Hoàn tác",
          onClick: async () => {
            try {
              await leadsApi.restoreConsultation(leadId, consultationId);
              toast.success("Đã khôi phục ghi nhận tư vấn");
              // Refresh data after restore
              await invalidateAfterConsultationMutation(queryClient, leadId, {
                statusChanged: true,
              });
            } catch {
              toast.error("Không thể khôi phục", {
                description: "Vui lòng thử lại hoặc liên hệ admin",
              });
            }
          },
        },
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Xóa tư vấn thất bại";
      toast.error("Lỗi xóa", { description: message });
    },
  });
}

/**
 * Restore a soft-deleted consultation
 *
 * @example
 * ```tsx
 * const restoreConsultation = useRestoreConsultation();
 * restoreConsultation.mutate({ leadId: 123, consultationId: 456 });
 * ```
 */
export function useRestoreConsultation() {
  const queryClient = useQueryClient();

  return useMutation<
    Consultation,
    AxiosError<ApiErrorResponse>,
    { leadId: number; consultationId: number }
  >({
    mutationFn: async ({ leadId, consultationId }) => {
      return await leadsApi.restoreConsultation(leadId, consultationId);
    },

    onSuccess: async (_, { leadId }) => {
      toast.success("Đã khôi phục ghi nhận tư vấn");

      // FE6/FE7: khôi phục cuộc có thể đổi lại giai đoạn lead (B2 BE) →
      // statusChanged=true.
      await invalidateAfterConsultationMutation(queryClient, leadId, {
        statusChanged: true,
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Không thể khôi phục ghi nhận tư vấn";
      toast.error("Lỗi khôi phục", { description: message });
    },
  });
}

// =====================================================================
// MUTATIONS - IMPORT/EXPORT
// =====================================================================

/**
 * Import leads from CSV/Excel file
 *
 * @example
 * ```tsx
 * const importLeads = useImportLeads();
 *
 * importLeads.mutate(file);
 * ```
 */
export function useImportLeads() {
  const queryClient = useQueryClient();

  return useMutation<LeadImportResult, AxiosError<ApiErrorResponse>, File>({
    mutationFn: async (file) => {
      return await leadsApi.importLeads(file);
    },

    onSuccess: (result) => {
      // HTTP 200 KHÔNG có nghĩa là mọi dòng đều vào được: backend trả 200 kèm
      // `errors[]` cho từng dòng hỏng. Báo xanh "thành công" trong khi 8/10 dòng
      // rơi là nói sai với người vừa tải tệp lên — và họ không có cách nào khác
      // để biết, vì `errors[]` trước đây không được đọc ở đâu cả.
      const {
        successful_imports: ok,
        failed_imports: hong,
        errors,
        total_rows_processed: tong,
      } = result;
      const soLoi = errors?.length ?? 0;

      // Vài dòng đầu để người dùng biết PHẢI SỬA GÌ, không chỉ biết là có hỏng.
      const chiTiet = (errors ?? [])
        .slice(0, 3)
        .map((e) =>
          e.row_number > 0
            ? `Dòng ${e.row_number}: ${e.error_message}`
            : e.error_message,
        )
        .join("\n");
      const conLai = Math.max(0, soLoi - 3);
      const duoi = conLai > 0 ? `\n…và ${conLai} dòng khác` : "";

      // Thứ tự nhánh có ý nghĩa. Bản trước xét `hong === 0` TRƯỚC nên tệp không
      // có dòng dữ liệu nào (0 nhập / 0 hỏng — chỉ còn hàng tiêu đề) rơi vào
      // nhánh xanh và báo "thành công: 0 lead đã nhập"; nhánh `ok === 0` nằm sau
      // nên không bao giờ với tới. Đi từ ca xấu nhất trở xuống thì nhánh xanh chỉ
      // còn đúng một lối vào: mọi dòng đều vào được và không có cảnh báo nào.
      if (tong === 0) {
        toast.error("Tệp không có dòng dữ liệu nào", {
          description:
            "Chỉ đọc được hàng tiêu đề. Kiểm tra lại tệp rồi tải lên lần nữa.",
          duration: 12000,
        });
      } else if (ok === 0) {
        toast.error("Không nhập được dòng nào", {
          description: `${hong} dòng lỗi.\n${chiTiet}${duoi}`,
          duration: 12000,
        });
      } else if (hong > 0) {
        toast.warning(`Nhập được ${ok}, bỏ qua ${hong} dòng`, {
          description: `${chiTiet}${duoi}`,
          duration: 12000,
        });
      } else if (soLoi > 0) {
        // Mọi dòng đều vào được nhưng backend vẫn gửi kèm cảnh báo — vẫn không
        // được báo xanh, kẻo cảnh báo duy nhất người dùng nhận được lại bị nuốt.
        toast.warning(`Nhập được ${ok} lead, có cảnh báo`, {
          description: `${chiTiet}${duoi}`,
          duration: 12000,
        });
      } else {
        toast.success("Nhập dữ liệu thành công", {
          description: `${ok} lead đã nhập`,
        });
      }

      // Invalidate all lead lists
      queryClient.invalidateQueries({ queryKey: leadsKeys.lists(), refetchType: 'active' });
      queryClient.invalidateQueries({ queryKey: ["pipeline"], refetchType: 'active' });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((e) => e.msg).join(", ")
            : "Nhập dữ liệu thất bại";
      toast.error("Lỗi nhập dữ liệu", { description: message });
    },
  });
}

/**
 * Download import template (CSV/Excel)
 *
 * @example
 * ```tsx
 * const downloadTemplate = useDownloadImportTemplate();
 * downloadTemplate.mutate({ format: 'csv' });
 * ```
 */
export function useDownloadImportTemplate() {
  return useMutation<
    Blob,
    AxiosError<ApiErrorResponse>,
    { format: 'csv' | 'xlsx' }
  >({
    mutationFn: async ({ format }) => {
      return await leadsApi.downloadImportTemplate(format);
    },

    onSuccess: (blob, { format }) => {
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `lead_import_template.${format}`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);

      toast.success("Tải mẫu thành công!", {
        description: `File lead_import_template.${format} đã được tải về`,
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : "Không thể tải mẫu import";
      toast.error("Lỗi tải mẫu", { description: message });
    },
  });
}

/**
 * Export leads to CSV/Excel
 *
 * @example
 * ```tsx
 * const exportLeads = useExportLeads();
 *
 * exportLeads.mutate({
 *   format: 'csv',
 *   status: 'new',
 * });
 * ```
 */
export function useExportLeads() {
  return useMutation<
    Blob,
    AxiosError<ApiErrorResponse>,
    { format?: "csv" | "xlsx"; filters?: LeadListParams }
  >({
    mutationFn: async ({ format = "csv", filters }) => {
      return await leadsApi.exportLeads(filters, format);
    },

    onSuccess: (blob, variables) => {
      // Create download link
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `leads_export_${new Date().toISOString().split("T")[0]}.${variables.format || "csv"}`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);

      toast.success("Xuất dữ liệu thành công!", {
        description: "File đã được tải về",
      });
    },

    onError: (error) => {
      const detail = error.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : "Xuất dữ liệu thất bại";
      toast.error("Lỗi xuất dữ liệu", { description: message });
    },
  });
}
