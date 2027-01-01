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
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { addDays, addHours, addMinutes, set } from "date-fns";
import { toast } from "sonner";

import {
  showCountdownToast,
  showFailureToast,
  syncFailureToasts,
} from "@/components/leads/consultation-toasts";
import {
  describeAddConsultationError,
  useAddConsultation,
  type AddConsultationVariables,
} from "@/hooks/useLeads";
import { useSessionUser } from "@/hooks/useSessionUser";
import {
  isApiLoggedOut,
  isLeavingByForce,
  readLoginEpochState,
} from "@/lib/api/session-flags";
import { AUTH_ME_QUERY_KEY, pickSessionUser } from "@/lib/auth/session-user";
import { isSessionSwitchPending } from "@/lib/auth/session-switch-notice";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  hasUnsavedContent,
  onSaveRequest,
  showsLossReasonNote,
  useConsultationDraftStore,
  type ConsultationDraft,
  type SaveTrigger,
} from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";
import type { ConsultationCreate } from "@/types/lead.types";

// ---------------------------------------------------------------------------
// Dựng lệnh lưu
// ---------------------------------------------------------------------------

type ScheduleFields = Pick<ConsultationCreate, "scheduled_at" | "keep_appointment">;

/** "30 phút nữa" / "1 giờ nữa" tính từ lúc GỬI, nên chỉ quy ra giờ ở đây. */
function resolveSchedule(draft: ConsultationDraft, now: Date): ScheduleFields {
  switch (draft.scheduleOption) {
    case "30m":
      return { scheduled_at: addMinutes(now, 30).toISOString() };
    case "1h":
      return { scheduled_at: addHours(now, 1).toISOString() };
    case "tomorrow":
      return {
        scheduled_at: set(addDays(now, 1), {
          hours: 9,
          minutes: 0,
          seconds: 0,
          milliseconds: 0,
        }).toISOString(),
      };
    case "custom":
      return { scheduled_at: draft.customDateTime?.toISOString() ?? null };
    case "keep":
      // Gửi đúng giờ người dùng đã thấy, kể cả khi màn hình đã biết hẹn vừa đổi: máy chủ từ chối chứ không ai tự chọn thay họ.
      return { scheduled_at: draft.keptAppointment, keep_appointment: true };
    default:
      return { scheduled_at: null };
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
    ...resolveSchedule(draft, now),
    ...(draft.lossReasonCode && {
      loss_reason_code: draft.lossReasonCode,
      // Đổi từ "Khác" sang lý do cụ thể thì ô chữ ẩn đi nhưng kho còn giữ chữ cũ.
      ...(showsLossReasonNote(draft.lossReasonCode) && { loss_reason_note: draft.lossReasonNote }),
    }),
  };
}

// ---------------------------------------------------------------------------
// Trình duyệt đang là của ai
// ---------------------------------------------------------------------------

/**
 * Tab khác vừa đăng nhập NGƯỜI KHÁC: cookie phiên dùng chung nên gửi lúc này là ghi lượt tư vấn dưới tên người ấy, dù tab này còn
 * hiện người cũ. Chỉ tin bằng chứng rõ: không đọc được hoặc chưa có dữ liệu thì không chặn. Đây là lối báo SỚM; cookie đổi trước
 * khi dấu này đổi nên chốt chặn thật là máy chủ, nó so `senderId` với phiên của chính lệnh ấy.
 */
function isBrowserSignedInAsOther(userId: number): boolean {
  const login = readLoginEpochState();
  return login.known && login.userId !== null && login.userId !== userId;
}

function showOtherLoginToast(): void {
  toast.error("Chưa lưu: trình duyệt này đã đăng nhập tài khoản khác", {
    id: "consultation-other-login",
    description: "Sao chép ghi chú nếu cần rồi tải lại trang.",
  });
}

/** Hỏi "ai đang đăng nhập" đúng lúc cần, không dùng giá trị của lần vẽ trước. */
function readSessionUserId(queryClient: QueryClient): number | null {
  const user = pickSessionUser(
    queryClient.getQueryData<User>(AUTH_ME_QUERY_KEY),
    useAuthStore.getState().user,
    !isSessionSwitchPending()
  );
  return user?.id ?? null;
}

/**
 * Lúc lệnh có kết quả, người đang nhìn màn hình có còn là người đã gửi không. Đã thoát phiên thì ô không còn; đã sang người khác thì
 * mã người lệch — cả hai đều không được in câu có tên lead.
 */
function isSenderStillHere(queryClient: QueryClient, { key, attemptId, userId }: ConsultationDraft) {
  const current = useConsultationDraftStore.getState().drafts[key];
  return current?.attemptId === attemptId && userId === readSessionUserId(queryClient);
}

/** Ô của từng lệnh đang bay, theo chính đối tượng đã đưa cho lệnh. */
const sentDrafts = new WeakMap<AddConsultationVariables, ConsultationDraft>();

// ---------------------------------------------------------------------------
// Bộ lưu
// ---------------------------------------------------------------------------

/** Liên kết mở ứng dụng khác: trình duyệt vẫn phát `beforeunload` dù trang không hề rời đi. */
const EXTERNAL_APP_LINK = /^(tel|mailto|sms):/i;

export function ConsultationSaveRunner() {
  const queryClient = useQueryClient();
  const userId = useSessionUser()?.id ?? null;
  const { mutateAsync } = useAddConsultation({
    silentError: true,
    failFastOffline: true,
    canAnnounceSuccess: (variables) => {
      const draft = sentDrafts.get(variables);
      return !isApiLoggedOut() && draft !== undefined && isSenderStillHere(queryClient, draft);
    },
    onRecorded: (variables) => {
      const draft = sentDrafts.get(variables);
      if (draft) useConsultationDraftStore.getState().finishSave(draft.key, draft.attemptId);
    },
  });
  const hasUnsaved = useConsultationDraftStore((s) =>
    Object.values(s.drafts).some((d) => d.userId === userId && hasUnsavedContent(d))
  );

  useEffect(() => {
    syncFailureToasts(userId);
    if (userId === null) return;

    const { getState, subscribe } = useConsultationDraftStore;

    const deliver = async (draft: ConsultationDraft) => {
      const { key, attemptId, leadId, leadName, outcome } = draft;
      if (!outcome) return;
      try {
        const variables: AddConsultationVariables = {
          leadId,
          leadName: leadName ?? undefined,
          senderId: draft.userId,
          data: buildPayload(draft, outcome, new Date()),
        };
        sentDrafts.set(variables, draft);
        await mutateAsync(variables);
      } catch (error) {
        // Đã ghi xong thì ô không còn (`onRecorded`), nên lỗi của lượt tải lại dữ liệu theo sau không thành "lưu hỏng".
        getState().failSave(key, attemptId, describeAddConsultationError(error), Date.now());
        // Báo ngay cả khi khung đã gỡ.
        if (isSenderStillHere(queryClient, draft)) showFailureToast(getState().drafts[key]);
      }
    };

    const send = (key: string, trigger: SaveTrigger) => {
      if (isApiLoggedOut()) return;
      const senderId = readSessionUserId(queryClient);
      if (senderId !== null && isBrowserSignedInAsOther(senderId)) {
        // Sẽ không gửi được nữa: đừng để màn hình còn hứa "Sẽ lưu".
        getState().stopCountdown(key);
        showOtherLoginToast();
        return;
      }
      const claimed = getState().claimForSave(key, {
        trigger,
        userId: senderId,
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
      subscribe(() => {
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
      // Cờ hỏi LÚC rời trang: lối thoát phiên và lối buộc đổi mật khẩu bật cờ rồi mới chuyển trang, hỏi lại là chặn lượt chuyển
      // bắt buộc.
      if (openingExternalApp || isApiLoggedOut() || isLeavingByForce()) return;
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
