// src/components/leads/ConsultationDialog.tsx
"use client";

import { useEffect, useMemo } from "react";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { format } from "date-fns";
import * as z from "zod";
import { Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FormDialog, useFormDialogClose } from "@/components/ui/form-dialog";
import {
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { FormActions } from "@/components/common/form/ResponsiveFormLayout";
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { DateTimePicker } from "@/components/common/form";

import { toast } from "sonner";
import { useAddConsultation, useUpdateConsultation, useLead } from "@/hooks/useLeads";
import { useAllowedNextStatuses, useConsultationStatuses } from "@/hooks/usePipeline";
import { useWorkflowContext, getAllowedStatusIds } from "@/hooks/useWorkflowContext";
import { SmartConsultationStatusSelector } from "@/components/common/selectors";
import { LossReasonQuickSelect, showsLossReason, requiresLossReason } from "@/components/leads/LossReasonQuickSelect";
import {
  SELECTABLE_CONSULTATION_METHODS,
  getConsultationMethodMeta,
} from "@/lib/constants/consultation-methods";
import { isSameAppointmentTime } from "@/lib/leads/appointment-clock";
import { showsLossReasonNote } from "@/lib/stores/consultation-draft.store";
import type { Consultation, ConsultationUpdate } from "@/types/lead.types";

// Unified validation schema with optional fields for flexibility
const consultationSchema = z.object({
  scheduled_at: z.date().optional().nullable(),
  /**
   * Giờ hẹn mà người dùng đã tính tới khi quyết định về giờ; `null` là đang không có hẹn. Trống là họ chưa đụng tới
   * giờ. Chọn ở ô giờ thì là giờ lúc mở khung; người khác vừa đổi hẹn mà họ bấm một nút ở dòng báo thì là giờ vừa đổi.
   * Không gửi lên máy chủ.
   */
  known_appointment: z.string().nullable().optional(),
  status_id: z.string().optional(),
  notes: z.string().max(1000, "Ghi chú không được quá 1000 ký tự").optional(),
  method: z.enum(SELECTABLE_CONSULTATION_METHODS).optional(),
  duration_minutes: z.number().min(0).max(480).optional(),
  // Loss Reason fields (required when status is final negative)
  loss_reason_code: z.string().optional().nullable(),
  loss_reason_note: z.string().max(200, "Ghi chú lý do không được quá 200 ký tự").optional(),
});

type ConsultationFormValues = z.infer<typeof consultationSchema>;

interface ConsultationDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  leadId: number;
  /** Existing consultation for edit mode (null/undefined = create mode) */
  consultation?: Consultation | null;
  /**
   * Giờ hẹn HIỆN TẠI của lượt đang sửa. `consultation` là ảnh chụp lúc mở khung, đổi nó là nạp lại form và mất chữ
   * đang gõ; người khác dời / huỷ hẹn trong lúc ấy thì chỉ giá trị này đổi.
   */
  currentScheduledAt?: string | null;
  /** Dialog mode: "create" for new consultation, "edit" for updating existing */
  mode: "create" | "edit";
}

const formatAppointment = (at: string | Date) => format(new Date(at), "HH:mm dd/MM");

/**
 * Bấm Cập Nhật thì giờ hẹn ra sao, khi người khác có thể vừa đổi nó lúc khung đang mở.
 * - "keep": người dùng chưa đụng tới giờ. Không gửi giờ, hẹn hiện tại giữ nguyên.
 * - "save": gửi ô giờ, kèm giờ đang thấy. Ô giờ trùng giờ đang thấy cũng gửi: màn hình có thể chưa biết hẹn vừa đổi
 *   thêm lần nữa, không gửi thì báo đã lưu trong khi hẹn thật là giờ khác. Hẹn đúng giờ ấy thì máy chủ không đổi gì.
 * - "ask": người dùng đã quyết định về giờ mà hẹn lại vừa đổi sang giờ họ chưa tính tới, nên chưa được lưu: gửi luôn
 *   là đè lên thứ họ có thể chưa kịp thấy, còn tự bỏ giờ trong ô thì họ tưởng hẹn đúng giờ ấy.
 */
type AppointmentOutcome = "keep" | "save" | "ask";

const getAppointmentOutcome = (
  current: string | null,
  {
    scheduled_at: chosen,
    known_appointment: known,
  }: Pick<ConsultationFormValues, "scheduled_at" | "known_appointment">
): AppointmentOutcome => {
  if (known === undefined) return "keep";
  return [chosen, known].some((at) => isSameAppointmentTime(at, current)) ? "save" : "ask";
};

interface ChangedAppointmentNoteProps {
  /** Giờ hẹn người khác vừa đặt; `null` là hẹn vừa bị bỏ. */
  current: string | null;
  /** Giờ đang nằm trong ô giờ. */
  chosen: Date | null | undefined;
  outcome: AppointmentOutcome;
  disabled: boolean;
  onTakeCurrent: () => void;
  onOverwrite: () => void;
}

/** Báo hẹn vừa bị người khác đổi, nói bấm Cập Nhật thì sao, và cho chọn theo giờ nào. */
function ChangedAppointmentNote({
  current,
  chosen,
  outcome,
  disabled,
  onTakeCurrent,
  onOverwrite,
}: ChangedAppointmentNoteProps) {
  const renderAction = (label: string, onClick: () => void) => (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="inline-flex min-h-11 items-center font-medium text-primary hover:underline sm:min-h-0"
    >
      {label}
    </button>
  );
  const takeCurrent = renderAction(current ? "Giữ giờ mới" : "Để trống", onTakeCurrent);
  const overwrite = renderAction(chosen ? `Đặt ${formatAppointment(chosen)}` : "Bỏ hẹn", onOverwrite);

  return (
    <p
      role="status"
      className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"
    >
      {current
        ? `Lịch hẹn của lượt này vừa đổi thành ${formatAppointment(current)}.`
        : "Lịch hẹn của lượt này vừa bị bỏ."}{" "}
      {outcome === "ask" && (
        <>
          Chọn trước khi lưu: {takeCurrent} hoặc {overwrite}.
        </>
      )}
      {outcome === "keep" && <>Bấm Cập Nhật không đổi lịch hẹn. Muốn đổi, bấm {overwrite}.</>}
      {outcome === "save" && (
        <>
          Bấm Cập Nhật là {chosen ? `đặt ${formatAppointment(chosen)}` : "bỏ hẹn"}. Đổi ý, bấm {takeCurrent}.
        </>
      )}
    </p>
  );
}

/**
 * Cancel button that uses FormDialog's close interceptor
 */
function CancelButton({ disabled }: { disabled?: boolean }) {
  const requestClose = useFormDialogClose();
  return (
    <Button
      type="button"
      variant="outline"
      onClick={requestClose}
      disabled={disabled}
    >
      Hủy
    </Button>
  );
}

/**
 * Unified Consultation Dialog for both create and edit modes
 *
 * Create mode: Lên lịch tư vấn mới (required: scheduled_at, status_id)
 * Edit mode: Cập nhật thông tin tư vấn (all fields optional, includes method/duration)
 *
 * Features:
 * - FormDialog wrapper prevents accidental data loss
 * - isDirty check shows confirmation when closing with unsaved changes
 * - Allowed next statuses for workflow compliance in edit mode
 * - ✅ Phase-based filtering via useWorkflowContext
 */
export function ConsultationDialog({
  open,
  onOpenChange,
  leadId,
  consultation,
  currentScheduledAt,
  mode,
}: ConsultationDialogProps) {
  const isCreate = mode === "create";
  const isEdit = mode === "edit";

  const addMutation = useAddConsultation();
  const updateMutation = useUpdateConsultation();

  // ✅ FIX: Fetch lead data to get current consultation status for CREATE mode
  const { data: lead } = useLead(leadId, open && isCreate);

  // Determine current status ID based on mode:
  // - CREATE mode: use lead's current consultation_status_id
  // - EDIT mode: use the consultation's status (for editing existing consultation)
  const currentStatusId = isCreate
    ? (lead?.consultation_status_id || null)
    : (consultation?.consultation_status_id || null);

  // Get allowed next statuses using FSM engine (filtered by selectable_mode)
  // This ensures officers only see statuses they're allowed to select
  const { data: allowedStatuses, isLoading: statusesLoading } = useAllowedNextStatuses(
    currentStatusId,
    leadId
  );

  // ✅ PHASE-BASED WORKFLOW: Get workflow context for phase filtering
  const { data: workflowContext } = useWorkflowContext(leadId, { enabled: open });
  const allowedByPhase = getAllowedStatusIds(workflowContext);

  // Combine transition-based and phase-based filtering for BOTH modes
  const filteredAllowedStatusIds = useMemo(() => {
    const transitionIds = allowedStatuses?.map(s => s.id) || [];

    // If no allowed statuses yet (loading), return undefined to show loading state
    if (transitionIds.length === 0 && statusesLoading) {
      return undefined;
    }

    // If no phase context, use transition-based filtering only
    if (allowedByPhase.size === 0) {
      return transitionIds.length > 0 ? transitionIds : undefined;
    }

    // Intersect: status must be allowed by BOTH transitions AND phase
    const filtered = transitionIds.filter(id => allowedByPhase.has(id));
    return filtered.length > 0 ? filtered : transitionIds; // Fallback to transition-only if phase filter returns empty
  }, [allowedStatuses, allowedByPhase, statusesLoading]);

  // Fetch all consultation statuses to check is_final/outcome_type
  const { data: allStatuses = [] } = useConsultationStatuses();

  const form = useForm<ConsultationFormValues>({
    resolver: zodResolver(consultationSchema),
    defaultValues: {
      scheduled_at: undefined,
      status_id: "",
      notes: "",
      method: "phone",
      duration_minutes: undefined,
      loss_reason_code: null,
      loss_reason_note: "",
    },
  });

  // Watch status_id to conditionally show loss reason
  const watchedStatusId = useWatch({ control: form.control, name: "status_id" });
  const selectedStatus = useMemo(() => {
    return allStatuses.find(s => s.id === watchedStatusId) || null;
  }, [allStatuses, watchedStatusId]);
  const showLossReason = showsLossReason(selectedStatus);

  const openedAppointment = consultation?.scheduled_at ?? null;
  const currentAppointment = currentScheduledAt === undefined ? openedAppointment : currentScheduledAt;
  const [chosenAppointment, knownAppointment] = useWatch({
    control: form.control,
    name: ["scheduled_at", "known_appointment"],
  });
  // Xét cả giờ đã biết: hẹn dời đi rồi quay về đúng giờ lúc mở khung vẫn là vừa đổi với người đã theo giờ ở giữa.
  const isAppointmentChangedElsewhere =
    open &&
    !isSameAppointmentTime(currentAppointment, chosenAppointment) &&
    [openedAppointment, knownAppointment].some((at) => !isSameAppointmentTime(at, currentAppointment));

  // Reset/populate form when dialog opens
  useEffect(() => {
    if (!open) {
      form.reset();
      return;
    }

    if (isEdit && consultation) {
      // Populate form with existing consultation data
      form.reset({
        scheduled_at: consultation.scheduled_at
          ? new Date(consultation.scheduled_at)
          : undefined,
        status_id: consultation.consultation_status_id || "",
        notes: consultation.notes || "",
        // FE4: nhánh !== "system" ở đây CHỈ để thu hẹp kiểu — field form `method`
        // cố tình loại "system" (ConsultationMethod gồm "system", không cho chọn),
        // nên phải xử lý case đó khi gán. KHÔNG phải coerce nghiệp vụ: cuộc system
        // đã bị Nhóm 6 ẩn nút "Sửa" (can_edit=false) → dialog không mở cho system,
        // và BE reserve sentinel 'system' ở input (schema 422 + service 400). Method
        // thật (phone/email/…) luôn được giữ nguyên, không bị đổi thầm.
        method:
          consultation.method && consultation.method !== "system"
            ? consultation.method
            : "phone",
        duration_minutes: consultation.duration_minutes || undefined,
        // Loss reason: stored directly on Consultation (source of truth)
        loss_reason_code: consultation.loss_reason_code || null,
        loss_reason_note: consultation.loss_reason_note || "",
      });
    } else if (isCreate) {
      // Reset to empty for create mode
      form.reset({
        scheduled_at: undefined,
        status_id: "",
        notes: "",
        method: "phone",
        duration_minutes: undefined,
        loss_reason_code: null,
        loss_reason_note: "",
      });
    }
  }, [open, consultation, isEdit, isCreate, form]);

  const onSubmit = async (data: ConsultationFormValues) => {
    const targetStatus = allStatuses.find(s => s.id === data.status_id);
    const lossReasonCode = data.loss_reason_code ?? null;
    const lossReasonNote = data.loss_reason_note?.trim() ?? "";
    const isNewStatus = data.status_id !== consultation?.consultation_status_id;
    const isNewLossReason = lossReasonCode !== (consultation?.loss_reason_code ?? null);

    // Lượt từ chối cũ vốn không có lý do thì vẫn sửa được phần khác của nó.
    if (requiresLossReason(targetStatus) && !lossReasonCode && (isNewStatus || isNewLossReason)) {
      form.setError("loss_reason_code", {
        type: "required",
        message: "Vui lòng chọn lý do từ chối trước khi lưu",
      });
      return;
    }

    // Lượt cũ vốn chọn "Khác" mà không ghi gì thì vẫn sửa được phần khác của nó, miễn không đụng tới trạng thái và lý do.
    const keepsLossReasonAsIs =
      !isNewStatus &&
      !isNewLossReason &&
      lossReasonNote === (consultation?.loss_reason_note?.trim() ?? "");
    if (
      showsLossReason(targetStatus) &&
      showsLossReasonNote(lossReasonCode) &&
      !lossReasonNote &&
      !keepsLossReasonAsIs
    ) {
      form.setError("loss_reason_code", {
        type: "required",
        message: "Vui lòng ghi rõ lý do khác",
      });
      return;
    }
    // Ô chữ chỉ hiện với "Khác": đổi sang lý do cụ thể thì chữ đã gõ không còn thấy, không được gửi kèm.
    const savedLossReasonNote = isNewLossReason ? "" : (consultation?.loss_reason_note ?? "");
    const visibleLossReasonNote = showsLossReasonNote(lossReasonCode)
      ? lossReasonNote
      : savedLossReasonNote;

    if (isCreate) {
      // Create mode: validate required fields
      if (!data.scheduled_at) {
        form.setError("scheduled_at", {
          type: "required",
          message: "Vui lòng chọn ngày giờ hẹn",
        });
        toast.error("Vui lòng chọn ngày giờ hẹn");
        return;
      }
      if (!data.status_id) {
        form.setError("status_id", {
          type: "required",
          message: "Vui lòng chọn trạng thái",
        });
        toast.error("Vui lòng chọn trạng thái");
        return;
      }

      addMutation.mutate(
        {
          leadId,
          data: {
            scheduled_at: data.scheduled_at.toISOString(),
            status_id: data.status_id,
            notes: data.notes,
            method: data.method || "phone",
            // Include loss reason if provided
            ...(data.loss_reason_code && {
              loss_reason_code: data.loss_reason_code,
              loss_reason_note: visibleLossReasonNote || undefined,
            }),
          },
        },
        {
          onSuccess: () => {
            onOpenChange(false);
          },
        }
      );
    } else if (isEdit && consultation) {
      const appointmentOutcome = getAppointmentOutcome(currentAppointment, data);
      if (appointmentOutcome === "ask") {
        toast.error("Lịch hẹn của lượt này vừa đổi", {
          description: "Chọn theo giờ nào ở dòng báo ngay trên nút Cập Nhật rồi lưu lại.",
        });
        return;
      }

      // Edit mode: partial update
      const updateData: ConsultationUpdate & {
        loss_reason_code?: string | null;
        loss_reason_note?: string;
      } = {};
      // Chỉ gửi khi người dùng đụng tới giờ: hộp thoại mở từ trước còn giữ giờ cũ, gửi kèm
      // là sửa mỗi ghi chú cũng kéo lùi lịch hẹn người khác vừa dời, và nhắc lại lần nữa.
      if (appointmentOutcome === "save") {
        updateData.scheduled_at = data.scheduled_at?.toISOString() ?? null;
        // Đúng giờ người dùng đã biết: hẹn không đổi từ lúc mở khung, hoặc đã đổi và họ đồng ý đè lên giờ này.
        updateData.expected_scheduled_at = currentAppointment;
      }
      // FE5: form seed status_id = giá trị hiện tại nên LUÔN truthy → nếu gửi
      // vô điều kiện thì sửa mỗi ghi chú vẫn PATCH kèm status_id cũ (BE nhận
      // "transition về chính nó" + FE invalidate lists/pipeline thừa). Chỉ gửi
      // khi khác status hiện tại của consultation.
      if (data.status_id && data.status_id !== consultation.consultation_status_id) {
        updateData.status_id = data.status_id;
      }
      if (data.notes !== undefined) updateData.notes = data.notes;
      if (data.method) updateData.method = data.method;
      if (data.duration_minutes !== undefined) updateData.duration_minutes = data.duration_minutes;
      // Cũng chỉ gửi khi người dùng đổi: người khác vừa chuyển lượt này sang từ chối kèm lý do thì sửa mỗi ghi chú
      // không được xoá lý do ấy, hay bị đòi một lý do mà khung này không hiện ô để chọn.
      if (!keepsLossReasonAsIs) {
        updateData.loss_reason_code = lossReasonCode;
        updateData.loss_reason_note = lossReasonCode ? visibleLossReasonNote : "";
      }

      updateMutation.mutate(
        {
          leadId,
          consultationId: consultation.id,
          data: updateData,
        },
        {
          onSuccess: () => {
            onOpenChange(false);
          },
        }
      );
    }
  };

  const isSubmitting = addMutation.isPending || updateMutation.isPending;
  const { isDirty } = form.formState;

  // Don't render if edit mode but no consultation
  if (isEdit && !consultation) return null;

  return (
    <FormDialog open={open} onOpenChange={onOpenChange} isDirty={isDirty}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle>
            {isCreate ? "Lên lịch tư vấn" : "Sửa Ghi Nhận Tư Vấn"}
          </DialogTitle>
          <DialogDescription>
            {isCreate
              ? "Tạo lịch hẹn tư vấn mới cho lead này"
              : "Cập nhật thông tin ghi nhận tư vấn"}
          </DialogDescription>
        </DialogHeader>

        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
            {/* Method - only shown in edit mode */}
            {isEdit && (
              <FormField
                control={form.control}
                name="method"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Phương thức</FormLabel>
                    <Select onValueChange={field.onChange} value={field.value}>
                      <FormControl>
                        <SelectTrigger>
                          <SelectValue placeholder="Chọn phương thức" />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {SELECTABLE_CONSULTATION_METHODS.map((value) => (
                          <SelectItem key={value} value={value}>
                            {getConsultationMethodMeta(value).label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <FormMessage />
                  </FormItem>
                )}
              />
            )}

            {/* Scheduled At */}
            <FormField
              control={form.control}
              name="scheduled_at"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    {isCreate ? "Ngày giờ hẹn *" : "Lịch hẹn tiếp theo"}
                  </FormLabel>
                  <FormControl>
                    <DateTimePicker
                      value={field.value}
                      onChange={(date) => {
                        if (knownAppointment === undefined) {
                          form.setValue("known_appointment", openedAppointment);
                        }
                        // Bấm Xóa thì ô giờ báo `undefined`: biểu mẫu sẽ hiện lại giờ ban đầu, trong khi lưu là bỏ hẹn.
                        field.onChange(date ?? null);
                      }}
                      placeholder="Chọn ngày giờ"
                      minDate={isCreate ? new Date() : undefined}
                      error={form.formState.errors.scheduled_at?.message}
                    />
                  </FormControl>
                  <FormDescription>
                    {isCreate
                      ? "Thời gian dự kiến tư vấn"
                      : "Thời gian hẹn tư vấn tiếp theo (nếu có)"}
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            {/* Status */}
            <FormField
              control={form.control}
              name="status_id"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    {isCreate ? "Trạng thái *" : "Trạng thái"}
                  </FormLabel>
                  <FormControl>
                    <SmartConsultationStatusSelector
                      value={field.value}
                      onChange={(value) => {
                        field.onChange(value);
                        // Clear loss reason error AND values when status changes
                        form.clearErrors("loss_reason_code");
                        form.setValue("loss_reason_code", null);
                        form.setValue("loss_reason_note", "");
                      }}
                      placeholder="Chọn trạng thái"
                      allowedStatusIds={filteredAllowedStatusIds}
                      // Danh sách lượt chuyển không chứa trạng thái đang có: thiếu nó thì ô trống như mất dữ liệu.
                      keepStatusId={isEdit ? consultation?.consultation_status_id : undefined}
                      disabled={statusesLoading}
                      variant="select"
                      showOutcomeType
                    />
                  </FormControl>
                  <FormDescription>
                    {isCreate
                      ? "Trạng thái hiện tại của lịch hẹn"
                      : "Trạng thái tư vấn hiện tại"}
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            {/* Loss Reason - Shown for all negative outcomes */}
            {showLossReason && (
              <FormField
                control={form.control}
                name="loss_reason_code"
                render={({ field }) => (
                  <FormItem>
                    <FormControl>
                      <LossReasonQuickSelect
                        value={field.value ?? null}
                        onChange={(code, note) => {
                          field.onChange(code);
                          if (note !== undefined) {
                            form.setValue("loss_reason_note", note);
                          }
                          // Clear error on selection
                          form.clearErrors("loss_reason_code");
                        }}
                        note={form.watch("loss_reason_note")}
                        onNoteChange={(note) => form.setValue("loss_reason_note", note)}
                        error={form.formState.errors.loss_reason_code?.message}
                        required={requiresLossReason(selectedStatus)}
                      />
                    </FormControl>
                  </FormItem>
                )}
              />
            )}

            {/* Notes */}
            <FormField
              control={form.control}
              name="notes"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>{isCreate ? "Ghi chú (Tùy chọn)" : "Ghi chú"}</FormLabel>
                  <FormControl>
                    <Textarea
                      placeholder={
                        isCreate
                          ? "Thêm ghi chú về buổi tư vấn..."
                          : "Thêm ghi chú về cuộc tư vấn..."
                      }
                      className="resize-none"
                      rows={4}
                      {...field}
                    />
                  </FormControl>
                  {isCreate && (
                    <FormDescription>
                      Thông tin thêm hoặc nội dung tư vấn
                    </FormDescription>
                  )}
                  <FormMessage />
                </FormItem>
              )}
            />

            {/* Duration - only shown in edit mode */}
            {isEdit && (
              <FormField
                control={form.control}
                name="duration_minutes"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Thời lượng (phút)</FormLabel>
                    <FormControl>
                      <Input
                        type="number"
                        placeholder="30"
                        {...field}
                        onChange={(e) =>
                          field.onChange(e.target.value ? Number(e.target.value) : undefined)
                        }
                        value={field.value || ""}
                      />
                    </FormControl>
                    <FormDescription>Thời lượng cuộc tư vấn</FormDescription>
                    <FormMessage />
                  </FormItem>
                )}
              />
            )}

            {isAppointmentChangedElsewhere && (
              <ChangedAppointmentNote
                current={currentAppointment}
                chosen={chosenAppointment}
                outcome={getAppointmentOutcome(currentAppointment, {
                  scheduled_at: chosenAppointment,
                  known_appointment: knownAppointment,
                })}
                disabled={isSubmitting}
                // Nút này chỉ hiện sau khi đã chọn giờ hoặc đã bấm "Đặt …": khung đã mang dấu "đã sửa" từ lúc ấy.
                onTakeCurrent={() => {
                  form.setValue("known_appointment", currentAppointment);
                  form.setValue("scheduled_at", currentAppointment ? new Date(currentAppointment) : null);
                }}
                onOverwrite={() =>
                  form.setValue("known_appointment", currentAppointment, { shouldDirty: true })
                }
              />
            )}

            <FormActions stackOnMobile showDivider>
              <CancelButton disabled={isSubmitting} />
              <Button type="submit" disabled={isSubmitting}>
                {isSubmitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                {isCreate ? "Lưu lịch hẹn" : "Cập Nhật"}
              </Button>
            </FormActions>
          </form>
        </Form>
      </DialogContent>
    </FormDialog>
  );
}
