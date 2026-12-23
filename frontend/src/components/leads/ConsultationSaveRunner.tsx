// src/components/leads/ConsultationSaveRunner.tsx
/**
 * Bộ lưu lượt tư vấn — nơi DUY NHẤT gửi lệnh lưu, gắn một lần ở `DashboardLayout`, không vẽ gì.
 *
 * Đồng hồ và lệnh gửi nằm ở đây chứ không ở form: chuyển lead là gỡ hoặc ẩn form, mà lượt đang đếm vẫn phải được lưu. Mọi đường
 * gửi (đồng hồ, "Lưu ngay", Ctrl+Enter) đi qua `send` → `claimForSave`; giành được ô mới gửi, nên hai bộ lưu cùng gắn hay
 * effect chạy hai lần (StrictMode) cũng không gửi trùng.
 */
"use client";

import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { addDays, addHours, addMinutes, set } from "date-fns";
import { toast, type ExternalToast } from "sonner";

import { copyConsultationNotes } from "@/components/leads/UnsavedConsultationNote";
import { useAddConsultation, type AddConsultationVariables } from "@/hooks/useLeads";
import { useSessionUser } from "@/hooks/useSessionUser";
import { isApiLoggedOut } from "@/lib/api/session-flags";
import { AUTH_ME_QUERY_KEY, pickSessionUser } from "@/lib/auth/session-user";
import { isSessionSwitchPending } from "@/lib/auth/session-switch-notice";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  hasUnsavedContent,
  onSaveRequest,
  useConsultationDraftStore,
  type ConsultationDraft,
  type SaveTrigger,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";
import type { ConsultationCreate } from "@/types/lead.types";

// ---------------------------------------------------------------------------
// Dựng lệnh lưu
// ---------------------------------------------------------------------------

/** "30 phút nữa" / "1 giờ nữa" tính từ lúc GỬI, nên chỉ quy ra giờ ở đây. */
function resolveScheduledAt(draft: ConsultationDraft, now: Date): string | null {
  switch (draft.scheduleOption) {
    case "30m":
      return addMinutes(now, 30).toISOString();
    case "1h":
      return addHours(now, 1).toISOString();
    case "tomorrow":
      return set(addDays(now, 1), {
        hours: 9,
        minutes: 0,
        seconds: 0,
        milliseconds: 0,
      }).toISOString();
    case "custom":
      return draft.customDateTime ? draft.customDateTime.toISOString() : null;
    default:
      return null;
  }
}

function buildPayload(
  draft: ConsultationDraft,
  outcome: NonNullable<ConsultationDraft["outcome"]>,
  now: Date
): ConsultationCreate {
  return {
    status_id: outcome.id,
    method: draft.method,
    notes: draft.notes.trim() || `Ghi nhận: ${outcome.name}`,
    scheduled_at: resolveScheduledAt(draft, now),
    ...(draft.lossReasonCode && {
      loss_reason_code: draft.lossReasonCode,
      loss_reason_note: draft.lossReasonNote || undefined,
    }),
  };
}

// ---------------------------------------------------------------------------
// Thông báo
// ---------------------------------------------------------------------------

/** Nút trong thông báo đủ to để chạm trên điện thoại; nội dung chiếm trọn hàng trên, nút xuống hàng dưới. */
const TOAST_CLASS_NAMES: ExternalToast["classNames"] = {
  toast: "flex-wrap",
  content: "basis-4/5",
  actionButton: "!h-11 !px-3 sm:!h-7",
  cancelButton: "!h-11 !px-3 sm:!h-7",
};

function failureToastId(attemptId: number): string {
  return `consultation-failed-${attemptId}`;
}

/**
 * Nút cho câu báo lỗi mà `useAddConsultation` in ra. Chỉ gắn khi ô của lượt đang gửi còn trong kho: đã thoát phiên thì câu báo
 * tự tắt theo hạn chung, không để lại tên lead trên màn hình.
 */
function failureToastOptions({ leadId }: AddConsultationVariables): ExternalToast | undefined {
  const draft = Object.values(useConsultationDraftStore.getState().drafts).find(
    (d) => d.leadId === leadId && d.phase === "saving"
  );
  if (!draft) return undefined;
  const { key, attemptId, notes } = draft;
  return {
    id: failureToastId(attemptId),
    duration: Infinity,
    classNames: TOAST_CLASS_NAMES,
    cancel: {
      label: "Bỏ nội dung",
      onClick: () => useConsultationDraftStore.getState().discard(key, attemptId),
    },
    action: notes.trim()
      ? {
          label: "Sao chép ghi chú",
          onClick: (event) => {
            // sonner đóng thông báo sau mỗi cú bấm trừ khi bị chặn; ở đây phải còn để bấm tiếp.
            event.preventDefault();
            const current = useConsultationDraftStore.getState().drafts[key];
            void copyConsultationNotes(current?.attemptId === attemptId ? current.notes : notes);
          },
        }
      : undefined,
  };
}

/**
 * Mã thông báo có thêm số lần hiện: sonner gỡ thông báo chậm vài nhịp, hiện lại đúng mã vừa gỡ thì bị lần gỡ ấy cuốn theo.
 */
let countdownToastCount = 0;

function showCountdownToast(draft: ConsultationDraft): string {
  const { key, attemptId, leadId, leadName, outcome } = draft;
  countdownToastCount += 1;
  const id = `consultation-countdown-${attemptId}-${countdownToastCount}`;
  toast.info(`Sẽ lưu «${outcome?.name ?? ""}» cho ${leadName ?? `lead #${leadId}`}`, {
    id,
    // Đóng khi ô rời trạng thái đang đếm, không theo hạn chung.
    duration: Infinity,
    classNames: TOAST_CLASS_NAMES,
    action: {
      label: "Huỷ",
      onClick: () => useConsultationDraftStore.getState().cancelCountdown(key, attemptId),
    },
  });
  return id;
}

// ---------------------------------------------------------------------------
// Bộ lưu
// ---------------------------------------------------------------------------

/** Liên kết mở ứng dụng khác: trình duyệt vẫn phát `beforeunload` dù trang không hề rời đi. */
const EXTERNAL_APP_LINK = /^(tel|mailto|sms):/i;

export function ConsultationSaveRunner() {
  const queryClient = useQueryClient();
  const userId = useSessionUser()?.id ?? null;
  const { mutateAsync } = useAddConsultation({
    errorToast: failureToastOptions,
    failFastOffline: true,
  });
  const hasUnsaved = useConsultationDraftStore((s) =>
    Object.values(s.drafts).some((d) => d.userId === userId && hasUnsavedContent(d))
  );

  useEffect(() => {
    if (userId === null) return;

    const { getState, subscribe } = useConsultationDraftStore;

    const deliver = async (draft: ConsultationDraft) => {
      const { key, attemptId, leadId, leadName, outcome } = draft;
      if (!outcome) return;
      try {
        await mutateAsync({
          leadId,
          leadName: leadName ?? undefined,
          data: buildPayload(draft, outcome, new Date()),
        });
      } catch {
        // Câu báo do `useAddConsultation` in; ở đây chỉ giữ lại nội dung.
        getState().failSave(key, attemptId);
        return;
      }
      getState().finishSave(key, attemptId);
    };

    const send = (key: string, trigger: SaveTrigger) => {
      if (isApiLoggedOut()) return;
      // Hỏi "ai đang đăng nhập" đúng lúc gửi, không dùng giá trị của lần vẽ trước.
      const sender = pickSessionUser(
        queryClient.getQueryData<User>(AUTH_ME_QUERY_KEY),
        useAuthStore.getState().user,
        !isSessionSwitchPending()
      );
      const claimed = getState().claimForSave(key, {
        trigger,
        userId: sender?.id ?? null,
        now: Date.now(),
      });
      if (claimed) void deliver(claimed);
    };

    // --- Đồng hồ: theo mốc giờ, nên tab ẩn bị trình duyệt bóp nhịp vẫn gửi đúng một lần khi quay lại.
    let timer: ReturnType<typeof setTimeout> | undefined;
    const sendDueDrafts = () => {
      clearTimeout(timer);
      const now = Date.now();
      let nextAt = Infinity;
      for (const draft of Object.values(getState().drafts)) {
        if (draft.phase !== "counting" || draft.saveAt === null) continue;
        if (draft.saveAt <= now) send(draft.key, "timer");
        else nextAt = Math.min(nextAt, draft.saveAt);
      }
      // Gửi ở trên có thể đã gọi lồng hàm này và hẹn giờ rồi.
      clearTimeout(timer);
      if (nextAt !== Infinity) timer = setTimeout(sendDueDrafts, nextAt - now);
    };

    // --- "Sẽ lưu … cho …" kèm Huỷ, chỉ cho lead đang đếm mà form không còn hiện.
    const countdownToasts = new Map<string, { attemptId: number; toastId: string }>();
    const syncCountdownToasts = () => {
      const { drafts, openLeadCounts } = getState();
      const wanted = Object.values(drafts).filter(
        (d) => d.phase === "counting" && d.userId === userId && !openLeadCounts[d.leadId]
      );
      for (const [key, shown] of countdownToasts) {
        if (wanted.some((d) => d.key === key && d.attemptId === shown.attemptId)) continue;
        toast.dismiss(shown.toastId);
        countdownToasts.delete(key);
      }
      for (const draft of wanted) {
        // Đã hiện thì thôi, kể cả khi người dùng tự đóng: đóng thông báo không đổi gì ở ô.
        if (countdownToasts.has(draft.key)) continue;
        countdownToasts.set(draft.key, {
          attemptId: draft.attemptId,
          toastId: showCountdownToast(draft),
        });
      }
    };

    const stopListening = [
      onSaveRequest((key) => send(key, "manual")),
      subscribe((state, previous) => {
        for (const old of Object.values(previous.drafts)) {
          const current = state.drafts[old.key];
          const stillFailed = current?.phase === "failed" && current.attemptId === old.attemptId;
          if (old.phase === "failed" && !stillFailed) toast.dismiss(failureToastId(old.attemptId));
        }
        sendDueDrafts();
        syncCountdownToasts();
      }),
    ];
    document.addEventListener("visibilitychange", sendDueDrafts);
    sendDueDrafts();
    syncCountdownToasts();

    return () => {
      for (const stop of stopListening) stop();
      document.removeEventListener("visibilitychange", sendDueDrafts);
      clearTimeout(timer);
      // Không còn ai gửi nữa thì câu "Sẽ lưu" không còn đúng.
      for (const { toastId } of countdownToasts.values()) toast.dismiss(toastId);
    };
  }, [userId, mutateAsync, queryClient]);

  useEffect(() => {
    if (!hasUnsaved) return;

    let openingExternalApp = false;
    const onClick = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!link || !EXTERNAL_APP_LINK.test(link.getAttribute("href") ?? "")) return;
      // `beforeunload` của cú bấm này tới ngay trong lúc xử lý click; hết nhịp là cảnh báo trở lại như thường.
      openingExternalApp = true;
      setTimeout(() => {
        openingExternalApp = false;
      }, 0);
    };
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      // Cờ hỏi LÚC rời trang: lối thoát phiên bật cờ rồi mới chuyển trang, hỏi lại là chặn lượt chuyển bắt buộc.
      if (openingExternalApp || isApiLoggedOut()) return;
      event.preventDefault();
      event.returnValue = "";
    };
    document.addEventListener("click", onClick, true);
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => {
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("beforeunload", onBeforeUnload);
    };
  }, [hasUnsaved]);

  return null;
}
