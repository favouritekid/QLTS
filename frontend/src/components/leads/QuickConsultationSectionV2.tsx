// src/components/leads/QuickConsultationSectionV2.tsx
// V2.2: Streamlined two-step layout — note fast, choose result
"use client";

import React, {
  useState,
  useMemo,
  useEffect,
  useCallback,
  useRef,
  useSyncExternalStore,
} from "react";
import { toast } from "sonner";
import { format, addMinutes, addHours } from "date-fns";
import { vi } from "date-fns/locale";
import {
  Loader2,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  Check,
  AlertTriangle,
  Pencil,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
// Tooltip removed — Step 2 uses inline hint text instead
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { DateTimePicker } from "@/components/common/form";
import { cn, sanitizeColorCode } from "@/lib/utils";
import { ColorDot } from "@/components/ui/dynamic-color-badge";
import { useAllowedNextStatuses } from "@/hooks/usePipeline";
import { useLead, useLeadTimeline } from "@/hooks/useLeads";
import { usePressGap } from "@/hooks/usePressGap";
import { useSessionUser } from "@/hooks/useSessionUser";
import type { ConsultationStatus, ConsultationMethod } from "@/types/lead.types";
import {
  LossReasonQuickSelect,
  showsLossReason,
  requiresLossReason,
} from "@/components/leads/LossReasonQuickSelect";
import { TimelineReloadNotice } from "@/components/leads/TimelineLoadNotice";
import { UnsavedConsultationNote, useDiscardDraft } from "@/components/leads/UnsavedConsultationNote";
import {
  SELECTABLE_CONSULTATION_METHODS,
  getConsultationMethodMeta,
} from "@/lib/constants/consultation-methods";
import { isSameAppointmentTime } from "@/lib/leads/appointment-clock";
import {
  CONSULTATION_COUNTDOWN_MS,
  EMPTY_DRAFT_FIELDS,
  consultationDraftKey,
  findSaveBlocker,
  requestSaveNow,
  useConsultationDraftStore,
  type ConsultationDraft,
  type DraftFields,
  type ScheduleOption,
} from "@/lib/stores/consultation-draft.store";

// =============================================================================
// TYPES & CONFIG
// =============================================================================

interface QuickConsultationSectionV2Props {
  leadId: number;
}

// =============================================================================
// HELPERS
// =============================================================================

const getSchedulePreviewText = ({
  scheduleOption: option,
  customDateTime: customDate,
  keptAppointment,
}: Pick<DraftFields, "scheduleOption" | "customDateTime" | "keptAppointment">): string => {
  const now = new Date();
  switch (option) {
    case "30m":
      return format(addMinutes(now, 30), "'Gọi lại lúc' HH:mm", {
        locale: vi,
      });
    case "1h":
      return format(addHours(now, 1), "'Gọi lại lúc' HH:mm", { locale: vi });
    case "tomorrow":
      return "Gọi lại lúc 09:00 ngày mai";
    case "custom":
      return customDate
        ? format(customDate, "'Gọi lại lúc' HH:mm, EEEE dd/MM", {
            locale: vi,
          })
        : "Chọn thời gian…";
    case "keep":
      return keptAppointment
        ? format(new Date(keptAppointment), "'Giữ hẹn' HH:mm, EEEE dd/MM", { locale: vi })
        : "";
    default:
      return "";
  }
};

const getOutcomeSortOrder = (
  outcomeType: string | null | undefined
): number => {
  switch (outcomeType) {
    case "positive":
      return 0;
    case "neutral":
      return 1;
    case "negative":
      return 2;
    default:
      return 1;
  }
};

/**
 * "Lưu ngay" và Ctrl+Enter: báo thứ còn thiếu, đủ rồi mới nhờ bộ lưu gửi. Đọc thẳng từ kho để luôn thấy trạng thái mới nhất.
 */
const saveDraftNow = (draftKey: string) => {
  const draft = useConsultationDraftStore.getState().drafts[draftKey];
  if (!draft) return;
  switch (findSaveBlocker(draft)) {
    case "missing_loss_reason":
      toast.error("Vui lòng chọn lý do từ chối trước khi lưu");
      return;
    case "missing_loss_reason_note":
      toast.error("Vui lòng nhập lý do cụ thể");
      return;
    default:
      requestSaveNow(draftKey);
  }
};

/**
 * Khung nổi đang mở. Khung không chiếm cả màn hình (Trợ lý nhắc hẹn) không đánh dấu ẩn phần bên dưới nên phải tự tìm. Hộp thoại tự
 * viết (khung nhắc gọi lại) không có `data-state`: có mặt là đang mở. Menu và danh sách thì phải ghi rõ đang mở, vì có loại nằm sẵn
 * trong trang.
 */
const OPEN_LAYER = [
  ...["dialog", "alertdialog"].map((role) => `[role="${role}"]:not([data-state="closed"])`),
  ...["menu", "listbox"].map((role) => `[role="${role}"][data-state="open"]`),
].join(", ");

/**
 * Ctrl+Enter chỉ thuộc về form khi người dùng đang ở form: tiêu điểm nằm trong form, hoặc không nằm ở đâu cả mà không có khung nào
 * khác đang mở và form không bị đánh dấu ẩn. Gõ trong hộp thoại sửa lượt cũ mà form phía sau lưu là lưu thứ người dùng không nhìn
 * thấy, và có thể ghi trùng một lượt chưa rõ.
 */
const isShortcutForForm = (form: HTMLElement | null, target: EventTarget | null): boolean => {
  if (!form || !(target instanceof Node)) return false;
  if (form.contains(target)) return true;
  if (target !== document.body || form.closest('[aria-hidden="true"], [inert]') !== null) return false;
  return [...document.querySelectorAll(OPEN_LAYER)].every((layer) => layer.contains(form));
};

const COUNTDOWN_SECONDS = CONSULTATION_COUNTDOWN_MS / 1000;

/** Số giây còn lại tính từ mốc giờ sẽ lưu: rời đi rồi quay lại vẫn đúng, không đếm lại từ đầu. */
function useSecondsLeft(saveAt: number | null): number {
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (saveAt === null) return () => undefined;
      const id = setInterval(onChange, 200);
      return () => clearInterval(id);
    },
    [saveAt]
  );
  const read = () =>
    saveAt === null
      ? COUNTDOWN_SECONDS
      : Math.min(COUNTDOWN_SECONDS, Math.max(0, Math.ceil((saveAt - Date.now()) / 1000)));
  return useSyncExternalStore(subscribe, read, () => COUNTDOWN_SECONDS);
}

/** Hẹn còn ở phía trước không. Trang này hay mở cả ngày nên phải tự đổi khi giờ hẹn trôi qua. */
function useIsUpcoming(at: string | null | undefined): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (!at) return () => undefined;
      const id = setInterval(onChange, 30_000);
      return () => clearInterval(id);
    },
    [at]
  );
  const read = () => Boolean(at) && new Date(at as string).getTime() > Date.now();
  return useSyncExternalStore(subscribe, read, () => false);
}

interface KeepAppointmentNoteProps {
  /** Giờ hẹn hiện tại của lead. */
  current: string | null;
  isCurrentUpcoming: boolean;
  /** Giờ hẹn người dùng đã chọn giữ; `null` là chưa chọn. */
  kept: string | null;
  disabled: boolean;
  onKeep: (appointment: string) => void;
  onRelease: () => void;
}

/** Nói về hẹn đang có của lead, và báo khi hẹn đã chọn giữ không còn hoặc đã qua giờ. */
function KeepAppointmentNote({
  current,
  isCurrentUpcoming,
  kept,
  disabled,
  onKeep,
  onRelease,
}: KeepAppointmentNoteProps) {
  const currentText = current && format(new Date(current), "HH:mm dd/MM");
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

  if (kept === null) {
    if (!current || !isCurrentUpcoming) return null;
    return (
      <p className="mt-1 text-xs text-muted-foreground">
        Đang có hẹn {currentText}. Nói chuyện được rồi thì hẹn này hết; muốn giữ, bấm{" "}
        {renderAction("Giữ giờ hẹn này", () => onKeep(current))}.
      </p>
    );
  }

  const isStillBooked = isSameAppointmentTime(current, kept);
  if (isStillBooked && isCurrentUpcoming) return null;
  // Hẹn còn mà đã qua giờ thì máy chủ vẫn nhận; chỉ khi hẹn không còn đúng giờ ấy mới bị từ chối.
  const notice = isStillBooked
    ? "Giờ hẹn bạn chọn giữ đã qua. Lưu thì hẹn vẫn còn và tính là trễ; muốn bỏ, bấm"
    : `Hẹn bạn chọn giữ không còn nữa${current ? `, lead đang có hẹn ${currentText}` : ""}. Chọn lại trước khi lưu:`;
  return (
    <p
      role="status"
      className="mt-1 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"
    >
      {notice}{" "}
      {current && isCurrentUpcoming && (
        <>{renderAction("Giữ giờ mới", () => onKeep(current))} hoặc </>
      )}
      {renderAction("Không giữ hẹn", onRelease)}.
    </p>
  );
}

/** Vạch chạy 5 giây. Gắn lại giữa chừng thì chạy tiếp từ chỗ đang dở (`key` theo lượt). */
function CountdownBar({ saveAt }: { saveAt: number }) {
  const [elapsed] = useState(() =>
    Math.max(0, CONSULTATION_COUNTDOWN_MS - (saveAt - Date.now()))
  );
  return (
    <div className="h-1 bg-primary countdown-bar" style={{ animationDelay: `-${elapsed}ms` }} />
  );
}

/**
 * Câu cảnh báo dặn xem dòng thời gian, nên phải nói khi dòng thời gian đang hiện CHƯA phải bản đọc sau lượt "chưa rõ".
 */
function TimelineFreshness({ leadId, since }: { leadId: number; since: number }) {
  const { isFetched, isError, isPaused, isFetching, dataUpdatedAt, refetch } =
    useLeadTimeline(leadId);
  // `isFetched`: dữ liệu trang gửi kèm mang giờ mở trang chứ không phải giờ đọc, nên chưa tự đọc lần nào thì chưa tin.
  const isUpToDate = isFetched && !isError && !isPaused && dataUpdatedAt >= since;

  useEffect(() => {
    if (!isUpToDate) void refetch({ cancelRefetch: false });
  }, [isUpToDate, refetch]);

  if (isUpToDate) return null;
  return (
    <TimelineReloadNotice
      className="basis-full"
      isReloading={isFetching}
      onReload={() => void refetch()}
    >
      Chưa cập nhật được dòng thời gian
    </TimelineReloadNotice>
  );
}

/** Xem dòng thời gian thấy đã lưu rồi thì đây là lối ra duy nhất: ô từng "chưa rõ" chỉ hết khi lưu xong hoặc bị bỏ. */
function DiscardButton({ draft }: { draft: ConsultationDraft }) {
  const { label, pressProps } = useDiscardDraft(draft.key, draft.attemptId);
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-11 sm:h-7 px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
      {...pressProps}
    >
      {label}
    </Button>
  );
}

// =============================================================================
// V2.2 COMPONENT
// =============================================================================

export function QuickConsultationSectionV2({
  leadId,
}: QuickConsultationSectionV2Props) {
  // --- Data ---
  const { data: lead } = useLead(leadId);
  const currentStatusId = lead?.consultation_status_id;
  const {
    data: loadedStatuses,
    isLoading: statusesLoading,
    error,
    isError,
    refetch: refetchStatuses,
  } = useAllowedNextStatuses(currentStatusId, leadId);
  const userId = useSessionUser()?.id ?? null;

  // Source of truth: lead.consultation_status is the current status.
  // FSM engine only returns configured transitions and may omit it.
  // Inject current status from lead data if FSM didn't include it.
  const statuses = useMemo(() => {
    const fsmStatuses = loadedStatuses ?? [];
    if (!lead?.consultation_status || !currentStatusId) return fsmStatuses;
    const hasCurrentInFsm = fsmStatuses.some((s) => s.id === currentStatusId);
    if (hasCurrentInFsm) return fsmStatuses;
    return [lead.consultation_status as ConsultationStatus, ...fsmStatuses];
  }, [loadedStatuses, lead?.consultation_status, currentStatusId]);
  // Đã có danh sách mà lượt tải lại hỏng thì giữ form: người dùng có thể đang ghi dở.
  const cannotLoadStatuses = isError && loadedStatuses === undefined;

  // --- Ô ghi dở của lead này (kho giữ, form chỉ đọc / ghi) ---
  const draftKey = userId === null ? null : consultationDraftKey(userId, leadId);
  const draft = useConsultationDraftStore((s) =>
    draftKey === null ? undefined : s.drafts[draftKey]
  );
  const { editFields, selectOutcome, selectLossReason, clearOutcome, openLead } =
    useConsultationDraftStore.getState();

  const { notes, method, scheduleOption, customDateTime, keptAppointment, lossReasonNote } =
    draft ?? EMPTY_DRAFT_FIELDS;
  const lossReasonCode = draft?.lossReasonCode ?? null;
  const phase = draft?.phase ?? "editing";
  const isSaving = phase === "saving";
  const uncertainSince = draft?.uncertainSince ?? null;
  const isUncertain = uncertainSince !== null;
  const savingStatusId = isSaving ? draft?.outcome?.id : undefined;
  // Đang gửi thì thanh chờ và ô lý do ẩn đi, nút kết quả hiện vòng xoay.
  const pendingOutcome = isSaving ? null : (draft?.outcome ?? null);
  const lacksLossReason = pendingOutcome?.requiresLossReason === true && !lossReasonCode;
  // Chưa biết ai đang đăng nhập thì không có ô nào để ghi vào.
  const locked = userId === null || isSaving;
  const secondsLeft = useSecondsLeft(draft?.saveAt ?? null);
  const nextAppointment = lead?.next_activity_at ?? null;
  const isAppointmentUpcoming = useIsUpcoming(nextAppointment);
  const schedulePreview = getSchedulePreviewText({ scheduleOption, customDateTime, keptAppointment });

  // --- Trạng thái chỉ của giao diện ---
  const [isDatePickerOpen, setIsDatePickerOpen] = useState(false);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [showPreviousStage, setShowPreviousStage] = useState(false);

  // Bắt đầu lưu thì thu phần lịch hẹn lại, cho lượt ghi kế tiếp.
  const [seenPhase, setSeenPhase] = useState(phase);
  if (seenPhase !== phase) {
    setSeenPhase(phase);
    if (isSaving) setScheduleOpen(false);
  }

  // Báo cho bộ lưu biết lead này đang mở. Trang được giữ ở dạng ẩn thì effect bị dọn, tức là hết mở.
  useEffect(() => openLead(leadId), [openLead, leadId]);

  // --- "Lưu ngay" / "Vẫn lưu lại" / Ctrl+Enter ---
  // Rỗng khi form đang bị thay bằng màn chờ / màn lỗi: lúc ấy cảnh báo "chưa rõ" không hiện nên phím tắt không được gửi.
  const formRef = useRef<HTMLDivElement>(null);
  const isSeparatePress = usePressGap();
  const pressSave = useCallback(
    (key: string): boolean => {
      const isSeparate = isSeparatePress();
      const current = useConsultationDraftStore.getState().drafts[key];
      if (!current?.outcome || current.phase === "saving") return false;
      // Gửi lại lượt chưa rõ phải là chủ ý sau khi đã thấy cảnh báo. Không tính: cú thứ hai của một lần bấm đúp vào "Lưu ngay" mà
      // máy chủ lỗi ngay ở giữa.
      if (current.uncertainSince !== null && !isSeparate) return false;
      saveDraftNow(key);
      return true;
    },
    [isSeparatePress]
  );

  useEffect(() => {
    if (draftKey === null) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key !== "Enter" || e.repeat) return;
      if (!isShortcutForForm(formRef.current, e.target)) return;
      if (pressSave(draftKey)) e.preventDefault();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [draftKey, pressSave]);

  // ==========================================================================
  // ACTIONS
  // ==========================================================================

  const editDraft = (patch: Partial<DraftFields>) => {
    if (userId === null) return;
    editFields({ userId, leadId, leadName: lead?.full_name ?? null }, patch);
  };

  const handleStatusClick = (status: ConsultationStatus) => {
    if (userId === null || pendingOutcome?.id === status.id) return;
    selectOutcome(
      { userId, leadId, leadName: lead?.full_name ?? null },
      {
        id: status.id,
        name: status.name,
        isFinal: status.is_final === true,
        asksLossReason: showsLossReason(status),
        requiresLossReason: requiresLossReason(status),
      },
      Date.now()
    );
  };

  const handleLossReasonSelect = (code: string | null) => {
    if (draftKey !== null) selectLossReason(draftKey, code, Date.now());
  };

  // ==========================================================================
  // STATUS GROUPING
  // ==========================================================================

  const groupedStatuses = useMemo(() => {
    const universal: ConsultationStatus[] = [];
    const previousStage: ConsultationStatus[] = [];
    const sameStage: ConsultationStatus[] = [];
    const nextStage: ConsultationStatus[] = [];

    const currentStageOrder = lead?.pipeline_stage?.order ?? -1;
    const currentStageId = lead?.pipeline_stage_id;

    const displayStatuses = statuses.filter((s) => {
      if (s.is_universal) {
        universal.push(s);
        return false;
      }
      return true;
    });

    displayStatuses.forEach((status) => {
      const statusStageOrder = status.stage?.order ?? -1;
      if (
        statusStageOrder < currentStageOrder &&
        statusStageOrder !== -1 &&
        currentStageOrder !== -1
      ) {
        previousStage.push(status);
      } else if (
        statusStageOrder === currentStageOrder ||
        status.stage_id === currentStageId
      ) {
        sameStage.push(status);
      } else {
        nextStage.push(status);
      }
    });

    const sortByOutcomeThenOrder = (
      a: ConsultationStatus,
      b: ConsultationStatus
    ) => {
      const diff = getOutcomeSortOrder(a.outcome_type) - getOutcomeSortOrder(b.outcome_type);
      if (diff !== 0) return diff;
      return (a.display_order ?? 999) - (b.display_order ?? 999);
    };

    previousStage.sort((a, b) => {
      const diff = getOutcomeSortOrder(a.outcome_type) - getOutcomeSortOrder(b.outcome_type);
      if (diff !== 0) return diff;
      return (b.stage?.order ?? 0) - (a.stage?.order ?? 0);
    });

    sameStage.sort(sortByOutcomeThenOrder);
    nextStage.sort(sortByOutcomeThenOrder);

    return { universal, previousStage, sameStage, nextStage };
  }, [statuses, lead?.pipeline_stage?.order, lead?.pipeline_stage_id]);

  // ==========================================================================
  // RENDER HELPERS
  // ==========================================================================

  const getStatusButtonClasses = (
    status: ConsultationStatus,
    group: "previous" | "same" | "next"
  ) => {
    const isCurrentStatus = status.id === currentStatusId;
    const isPending = pendingOutcome?.id === status.id;

    // Vùng chạm 44 px theo THIẾT BỊ chứ không theo cỡ màn: máy tính bảng màn rộng vẫn là ngón tay.
    const base =
      "relative flex min-w-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-left text-xs font-medium transition-colors min-h-11 [@media(pointer:fine)]:min-h-0";

    if (isPending) {
      // Vòng chọn nằm TRONG nút: nút sát mép khung không bị lấn ra ngoài.
      return cn(base, "ring-2 ring-inset ring-primary", getOutcomeBg(status.outcome_type));
    }
    if (isCurrentStatus) {
      return cn(base, "border-2 border-primary bg-primary/5 text-primary hover:bg-primary/10");
    }
    if (group === "previous") {
      return cn(base, "opacity-60 hover:opacity-90", getOutcomeBg(status.outcome_type));
    }
    return cn(base, getOutcomeBg(status.outcome_type));
  };

  const getOutcomeBg = (outcomeType: string | null | undefined) => {
    switch (outcomeType) {
      case "positive":
        return "border border-success-200 bg-success-50 text-success-700 hover:bg-success-100";
      case "negative":
        return "border border-error-200 bg-error-50 text-error-600 hover:bg-error-100";
      default:
        return "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100";
    }
  };

  const renderStatusGrid = (
    items: ConsultationStatus[],
    group: "previous" | "same" | "next"
  ) => (
    <div className="outcome-grid-frame">
      <div className="outcome-grid">
        {items.map((status) => {
          const isCurrentStatus = status.id === currentStatusId;
          const isPending = pendingOutcome?.id === status.id;
          return (
            <button
              key={status.id}
              type="button"
              className={getStatusButtonClasses(status, group)}
              onClick={() => handleStatusClick(status)}
              disabled={locked}
              aria-label={`Chuyển sang trạng thái: ${status.name}`}
            >
              {savingStatusId === status.id ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin flex-shrink-0" />
              ) : isPending ? (
                <CheckCircle2 className="h-3.5 w-3.5 flex-shrink-0" />
              ) : isCurrentStatus ? (
                <Check className="h-3.5 w-3.5 flex-shrink-0" />
              ) : (
                <span
                  className="h-2 w-2 flex-shrink-0 rounded-full"
                  style={{ backgroundColor: sanitizeColorCode(status.color_code) }}
                />
              )}
              <span className="min-w-0 [overflow-wrap:anywhere]">{status.name}</span>
            </button>
          );
        })}
      </div>
    </div>
  );

  // ==========================================================================
  // LOADING / ERROR / EMPTY
  // ==========================================================================

  if (statusesLoading) {
    return (
      <div className="flex items-center justify-center p-6">
        <Loader2 className="text-muted-foreground h-5 w-5 animate-spin" />
      </div>
    );
  }

  // Hai màn này thay chỗ cả ô ghi chú: chữ đang ghi dở phải còn lấy ra được.
  if (cannotLoadStatuses) {
    return (
      <div className="space-y-3">
        <div className="rounded-lg bg-error-50 p-4 text-sm text-error-600">
          <p className="font-medium">Không thể tải trạng thái</p>
          <p className="mt-1 text-xs">{error?.message || "Lỗi không xác định"}</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-3 h-11 sm:h-8"
            onClick={() => void refetchStatuses()}
          >
            Thử lại
          </Button>
        </div>
        <UnsavedConsultationNote leadId={leadId} />
      </div>
    );
  }

  if (statuses.length === 0) {
    return (
      <div className="space-y-3">
        <div className="text-muted-foreground bg-muted/50 rounded-lg p-4 text-sm">
          <p>Không có trạng thái nào được cấu hình.</p>
          <p className="mt-1 text-xs">Vui lòng liên hệ Admin để thiết lập.</p>
        </div>
        <UnsavedConsultationNote leadId={leadId} />
      </div>
    );
  }

  // ==========================================================================
  // MAIN RENDER
  // ==========================================================================

  return (
    <div id="quick-consultation-section" ref={formRef} className="space-y-4">
      {/* ================================================================ */}
      {/* CURRENT STATUS INDICATOR                                        */}
      {/* ================================================================ */}
      {lead?.consultation_status && (
        <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50/50 px-3 py-2">
          <Check className="h-4 w-4 text-primary" />
          <span className="text-xs text-muted-foreground">Hiện tại:</span>
          <div className="flex items-center gap-1.5">
            <ColorDot
              color={lead.consultation_status.color_code}
              size="sm"
            />
            <span className="text-sm font-semibold text-foreground">
              {lead.consultation_status.name}
            </span>
          </div>
          {lead.pipeline_stage && (
            <Badge variant="outline" className="ml-auto text-xs font-normal">
              {lead.pipeline_stage.name}
            </Badge>
          )}
        </div>
      )}

      {/* ================================================================ */}
      {/* STEP 1: Content (always open, no labels for fields)             */}
      {/* ================================================================ */}
      <div className="space-y-3">
        <Label className="text-muted-foreground text-xs font-medium uppercase tracking-wider">
          Bước 1: Nội dung tư vấn
        </Label>

        {/* Method Selector — no label, self-explanatory */}
        <ToggleGroup
          type="single"
          value={method}
          onValueChange={(value) =>
            value && editDraft({ method: value as ConsultationMethod })
          }
          disabled={locked}
          className="flex flex-wrap justify-start gap-1"
        >
          {SELECTABLE_CONSULTATION_METHODS.map((value) => {
            const { icon: Icon, label } = getConsultationMethodMeta(value);
            return (
              <ToggleGroupItem
                key={value}
                value={value}
                size="sm"
                className={cn(
                  "h-11 sm:h-8 gap-1.5 px-2.5 text-xs",
                  "data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </ToggleGroupItem>
            );
          })}
        </ToggleGroup>

        {/* Notes */}
        <Textarea
          id="quick-notes-v2"
          aria-label="Nội dung tư vấn"
          placeholder="Nội dung tư vấn..."
          value={notes}
          onChange={(e) => editDraft({ notes: e.target.value })}
          disabled={locked}
          rows={2}
          className="resize-none text-sm"
        />

        {/* Schedule — collapsed by default, click to expand */}
        <div>
          <button
            type="button"
            className="flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors min-h-11 sm:min-h-0 py-2 sm:py-0"
            onClick={() => setScheduleOpen((prev) => !prev)}
          >
            <CalendarClock className="h-3.5 w-3.5" />
            <span>Đặt lịch hẹn</span>
            <ChevronDown
              className={cn(
                "h-3.5 w-3.5 transition-transform duration-200",
                scheduleOpen && "rotate-180"
              )}
            />
            {scheduleOption !== "none" && !scheduleOpen && (
              <Badge variant="secondary" className="ml-1 h-4 px-1.5 text-xs">
                {schedulePreview}
              </Badge>
            )}
          </button>

          {/* Chưa tải xong lead thì chưa biết hẹn còn hay mất: đừng báo nhầm là vừa bị huỷ. */}
          {lead && (scheduleOption === "none" || scheduleOption === "keep") && (
            <KeepAppointmentNote
              current={nextAppointment}
              isCurrentUpcoming={isAppointmentUpcoming}
              kept={scheduleOption === "keep" ? keptAppointment : null}
              disabled={locked}
              onKeep={(appointment) =>
                editDraft({ scheduleOption: "keep", keptAppointment: appointment })
              }
              onRelease={() => editDraft({ scheduleOption: "none" })}
            />
          )}

          {scheduleOpen && (
            <div className="mt-2 space-y-2 animate-in slide-in-from-top-1 duration-200">
              <ToggleGroup
                type="single"
                value={scheduleOption}
                onValueChange={(value) => {
                  if (value) {
                    editDraft({ scheduleOption: value as ScheduleOption });
                    if (value === "custom") setIsDatePickerOpen(true);
                  }
                }}
                disabled={locked}
                className="flex flex-wrap justify-start gap-1"
              >
                <ToggleGroupItem
                  value="none"
                  size="sm"
                  className="data-[state=on]:bg-primary data-[state=on]:text-primary-foreground h-11 sm:h-7 px-2.5 text-xs"
                >
                  Không
                </ToggleGroupItem>
                <ToggleGroupItem
                  value="30m"
                  size="sm"
                  className="data-[state=on]:bg-primary data-[state=on]:text-primary-foreground h-11 sm:h-7 px-2.5 text-xs"
                >
                  30p
                </ToggleGroupItem>
                <ToggleGroupItem
                  value="1h"
                  size="sm"
                  className="data-[state=on]:bg-primary data-[state=on]:text-primary-foreground h-11 sm:h-7 px-2.5 text-xs"
                >
                  1h
                </ToggleGroupItem>
                <ToggleGroupItem
                  value="tomorrow"
                  size="sm"
                  className="data-[state=on]:bg-primary data-[state=on]:text-primary-foreground h-11 sm:h-7 px-2.5 text-xs"
                >
                  Ngày mai
                </ToggleGroupItem>
                <ToggleGroupItem
                  value="custom"
                  size="sm"
                  className="data-[state=on]:bg-primary data-[state=on]:text-primary-foreground h-11 sm:h-7 px-2.5 text-xs"
                >
                  <CalendarClock className="mr-1 h-3 w-3" />
                  Tùy chọn
                </ToggleGroupItem>
              </ToggleGroup>

              {scheduleOption === "custom" && (
                <div className="pt-1">
                  <DateTimePicker
                    value={customDateTime}
                    onChange={(date) => editDraft({ customDateTime: date })}
                    placeholder="Chọn ngày giờ"
                    minDate={new Date()}
                    className="h-11 sm:h-8 text-xs"
                    open={isDatePickerOpen}
                    onOpenChange={setIsDatePickerOpen}
                    hideTrigger
                  />
                </div>
              )}

              {scheduleOption !== "none" &&
                (scheduleOption === "custom" ? (
                  // Custom: box preview = nút MỞ LẠI picker để chỉnh ngày giờ
                  // (picker hideTrigger + chỉ auto-mở khi ĐỔI toggle sang custom →
                  // sau khi bấm Xong không còn đường mở lại; box này là trigger).
                  <button
                    type="button"
                    onClick={() => setIsDatePickerOpen(true)}
                    disabled={locked}
                    aria-label="Chỉnh sửa ngày giờ hẹn"
                    className="flex min-h-11 w-full items-center gap-2 rounded-md border border-primary/20 bg-primary/5 px-3 py-2 text-left transition-colors hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 sm:min-h-0"
                  >
                    <CalendarClock className="h-4 w-4 flex-shrink-0 text-primary" />
                    <span className="flex-1 text-sm font-medium text-primary">
                      {schedulePreview}
                    </span>
                    <Pencil className="h-3.5 w-3.5 flex-shrink-0 text-primary/60" aria-hidden="true" />
                  </button>
                ) : (
                  <div className="flex items-center gap-2 rounded-md border border-primary/10 bg-primary/5 px-3 py-2">
                    <CalendarClock className="h-4 w-4 flex-shrink-0 text-primary" />
                    <span className="text-sm font-medium text-primary">{schedulePreview}</span>
                  </div>
                ))}
            </div>
          )}
        </div>
      </div>

      {/* ================================================================ */}
      {/* STEP 2: Choose Result                                           */}
      {/* ================================================================ */}
      <div className="border-t pt-4 space-y-3">
        {/* Mobile: xếp DỌC (tiêu đề trên, gợi ý dưới) để không chật/wrap xấu;
            ngang từ sm+. */}
        <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
          <Label className="text-muted-foreground text-xs font-medium uppercase tracking-wider">
            Bước 2: Kết quả tư vấn
          </Label>
          {!pendingOutcome && !isSaving && (
            <span className="text-xs text-amber-600">
              Chọn một kết quả bên dưới để lưu
            </span>
          )}
        </div>

        {/* ── Không liên hệ được ── */}
        {groupedStatuses.universal.length > 0 && (
          <div className="space-y-1.5">
            <Label className="text-muted-foreground text-xs">
              Không liên hệ được
            </Label>
            <div className="flex flex-wrap gap-1.5">
              {groupedStatuses.universal.map((status) => (
                <button
                  key={status.id}
                  type="button"
                  className={cn(
                    "flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 min-h-11 sm:min-h-0",
                    pendingOutcome?.id === status.id &&
                      "ring-2 ring-primary ring-offset-1"
                  )}
                  onClick={() => handleStatusClick(status)}
                  disabled={locked}
                  aria-label={`Ghi nhận: ${status.name}`}
                >
                  {savingStatusId === status.id ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <ColorDot color={status.color_code} size="sm" />
                  )}
                  {status.name}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* ── Liên hệ được ── */}
        {groupedStatuses.sameStage.length > 0 && (
          <div className="space-y-1.5">
            <Label className="text-muted-foreground text-xs">
              Liên hệ được
            </Label>
            {renderStatusGrid(groupedStatuses.sameStage, "same")}
          </div>
        )}

        {/* Next stage */}
        {groupedStatuses.nextStage.length > 0 && (
          <div className="space-y-1.5">
            <Label className="text-muted-foreground text-xs">
              Tiến tới →
            </Label>
            {renderStatusGrid(groupedStatuses.nextStage, "next")}
          </div>
        )}

        {/* Previous stage — collapsed */}
        {groupedStatuses.previousStage.length > 0 && (
          <div>
            <button
              type="button"
              className="flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors min-h-11 sm:min-h-0 py-2 sm:py-0"
              onClick={() => setShowPreviousStage((prev) => !prev)}
            >
              <ChevronDown
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-200",
                  showPreviousStage && "rotate-180"
                )}
              />
              Xem thêm (giai đoạn trước)
            </button>
            {showPreviousStage && (
              <div className="mt-2 animate-in slide-in-from-top-1 duration-200">
                {renderStatusGrid(groupedStatuses.previousStage, "previous")}
              </div>
            )}
          </div>
        )}
      </div>

      {/* ================================================================ */}
      {/* TERMINAL WARNING (is_final status — e.g. "Đã ngừng tư vấn")      */}
      {/* Thin-client: trust the is_final flag from the API, not a hardcoded id */}
      {/* ================================================================ */}
      {pendingOutcome?.isFinal && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 animate-in slide-in-from-top-2 duration-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0" />
          <span>
            <strong>Trạng thái cuối.</strong> Lead sẽ ngừng tư vấn và{" "}
            <strong>không thể tiếp tục</strong> trừ khi được mở lại (cần
            manager/admin duyệt).
          </span>
        </div>
      )}

      {/* ================================================================ */}
      {/* LOSS REASON (Conditional)                                       */}
      {/* ================================================================ */}
      {pendingOutcome?.asksLossReason && (
        <div className="animate-in slide-in-from-top-2 duration-200">
          <LossReasonQuickSelect
            value={lossReasonCode}
            onChange={handleLossReasonSelect}
            note={lossReasonNote}
            onNoteChange={(note) => editDraft({ lossReasonNote: note })}
            required={pendingOutcome.requiresLossReason}
          />
        </div>
      )}

      {/* ================================================================ */}
      {/* DELAYED COMMIT BAR                                              */}
      {/* Thiếu lý do vẫn hiện: chạm nhầm kết quả từ chối thì phải có lối lùi. */}
      {/* ================================================================ */}
      {draft && pendingOutcome && (
          <div className="animate-in slide-in-from-top-2 overflow-hidden rounded-lg border border-primary/20 bg-primary/5 duration-200">
            {draft.saveAt !== null ? (
              <CountdownBar key={draft.attemptId} saveAt={draft.saveAt} />
            ) : (
              <div className="h-1 w-full bg-primary" />
            )}

            {/* Phải luôn đọc được trọn tên kết quả sắp lưu. Xuống hàng theo bề rộng của KHUNG, không theo cỡ màn hình: khung chi tiết
                bên cạnh danh sách ở máy tính còn hẹp hơn điện thoại. */}
            <div className="flex flex-wrap items-center justify-end gap-2 px-3 py-2">
              <div
                className={cn(
                  "flex min-w-0 items-center gap-2",
                  isUncertain ? "basis-full" : "flex-1 basis-40"
                )}
              >
                {phase === "failed" || isUncertain ? (
                  <AlertTriangle className="h-4 w-4 flex-shrink-0 text-error-600" />
                ) : (
                  <CheckCircle2 className="h-4 w-4 flex-shrink-0 text-primary" />
                )}
                <span className="min-w-0 break-words text-sm text-primary">
                  {isUncertain
                    ? "Chưa rõ đã lưu hay chưa, hãy xem dòng thời gian trước khi lưu lại"
                    : phase === "failed"
                      ? "Chưa lưu được"
                      : phase === "counting"
                        ? "Sẽ lưu"
                        : "Chưa lưu"}
                  :{" "}
                  <strong>{pendingOutcome.name}</strong>
                  {lacksLossReason && ". Chọn lý do để lưu."}
                </span>
              </div>

              {uncertainSince !== null && (
                <TimelineFreshness leadId={leadId} since={uncertainSince} />
              )}

              <div
                className={cn(
                  "flex items-center gap-2",
                  // Ba nút không đủ chỗ trên một hàng ở màn hình hẹp.
                  isUncertain ? "flex-wrap justify-end" : "flex-shrink-0"
                )}
              >
                {isUncertain && <DiscardButton draft={draft} />}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-11 sm:h-7 px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                  onClick={() => clearOutcome(draft.key)}
                >
                  Hoàn tác
                </Button>
                {!lacksLossReason && (
                  <Button
                    type="button"
                    variant="default"
                    size="sm"
                    className="h-11 sm:h-7 px-3 text-xs"
                    onClick={() => pressSave(draft.key)}
                    title="Ctrl+Enter để lưu nhanh"
                  >
                    {isUncertain ? "Vẫn lưu lại" : "Lưu ngay"}
                    <kbd className="ml-1.5 hidden items-center rounded bg-primary-foreground/20 px-1 py-0.5 font-mono text-[9px] sm:inline-flex">
                      {typeof navigator !== "undefined" && /Mac/i.test(navigator.userAgent) ? "⌘↵" : "Ctrl+↵"}
                    </kbd>
                  </Button>
                )}
                {phase === "counting" && (
                  <span className="w-4 text-center text-xs font-medium text-primary">
                    {secondsLeft}s
                  </span>
                )}
              </div>
            </div>
          </div>
        )}
    </div>
  );
}

export default QuickConsultationSectionV2;
