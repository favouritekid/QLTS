// src/components/leads/consultation-toasts.tsx
/**
 * Thông báo của lượt tư vấn đang nằm ngoài form: "Sẽ lưu …" và "lưu hỏng".
 *
 * Thông báo lưu hỏng sống theo KHO chứ không theo bộ lưu: khung dashboard có thể gỡ hoặc ẩn trước lúc dọn phiên, mà khung thông
 * báo thì nằm ngoài khung ấy — đóng theo vòng đời của bộ lưu là để tên người học của người trước nằm lại cho người sau.
 */
"use client";

import { toast, type ExternalToast } from "sonner";

import {
  copyConsultationNotes,
  describeDraftFailure,
  useDiscardDraft,
} from "@/components/leads/UnsavedConsultationNote";
import { addConsultationErrorTitle } from "@/hooks/useLeads";
import {
  useConsultationDraftStore,
  type ConsultationDraft,
} from "@/lib/stores/consultation-draft.store";

/** Đủ to để chạm trên điện thoại. */
const BUTTON_CLASS_NAME = "!h-11 !px-3 sm:!h-7";

/** Nội dung chiếm trọn hàng trên, nút xuống hàng dưới. */
const TOAST_CLASS_NAMES: ExternalToast["classNames"] = {
  toast: "flex-wrap",
  content: "basis-4/5",
  actionButton: BUTTON_CLASS_NAME,
  cancelButton: BUTTON_CLASS_NAME,
};

/**
 * Mỗi lần hiện là một mã mới: sonner gỡ thông báo chậm vài nhịp, hiện lại đúng mã vừa gỡ thì bị lần gỡ ấy cuốn theo.
 */
let shownCount = 0;
function nextToastId(kind: "countdown" | "failed", attemptId: number): string {
  shownCount += 1;
  return `consultation-${kind}-${attemptId}-${shownCount}`;
}

const displayName = ({ leadId, leadName }: ConsultationDraft) => leadName ?? `lead #${leadId}`;

// ---------------------------------------------------------------------------
// "Sẽ lưu … cho …"
// ---------------------------------------------------------------------------

export function showCountdownToast(draft: ConsultationDraft): string {
  const { key, attemptId, outcome } = draft;
  const id = nextToastId("countdown", attemptId);
  toast.info(`Sẽ lưu «${outcome?.name ?? ""}» cho ${displayName(draft)}`, {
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
// Lưu hỏng
// ---------------------------------------------------------------------------

/** Thông báo hỏng đang hiện, theo mã lượt. Không giữ ghi chú hay tên lead ở đây. */
const shownFailures = new Map<
  number,
  { toastId: string; userId: number; stopWatching: () => void }
>();

function forgetFailureToast(attemptId: number, toastId: string): void {
  const shown = shownFailures.get(attemptId);
  // sonner báo "đã đóng" muộn: lúc ấy lượt này có thể đã được hiện lại bằng mã khác.
  if (shown?.toastId !== toastId) return;
  shown.stopWatching();
  shownFailures.delete(attemptId);
}

function closeFailureToast(attemptId: number): void {
  const shown = shownFailures.get(attemptId);
  if (!shown) return;
  forgetFailureToast(attemptId, shown.toastId);
  toast.dismiss(shown.toastId);
}

/** Ô còn hỏng ĐÚNG lượt ấy thì trả ô, không thì `null`. */
function findFailedDraft(key: string, attemptId: number): ConsultationDraft | null {
  const draft = useConsultationDraftStore.getState().drafts[key];
  return draft?.phase === "failed" && draft.attemptId === attemptId ? draft : null;
}

function DiscardToastButton({ draftKey, attemptId }: { draftKey: string; attemptId: number }) {
  const { label, pressProps } = useDiscardDraft(draftKey, attemptId);
  // `data-button` / `data-cancel` để sonner vẽ như nút phụ của nó. Không dùng nút phụ có sẵn: bấm một lần là nó đóng thông báo.
  return (
    <button
      type="button"
      data-button
      data-cancel
      className={`pointer-events-auto ${BUTTON_CLASS_NAME}`}
      {...pressProps}
    >
      {label}
    </button>
  );
}

export function showFailureToast(draft: ConsultationDraft): void {
  const { key, attemptId, userId, uncertainSince } = draft;
  if (!findFailedDraft(key, attemptId)) return;
  closeFailureToast(attemptId);

  const toastId = nextToastId("failed", attemptId);
  shownFailures.set(attemptId, {
    toastId,
    userId,
    stopWatching: useConsultationDraftStore.subscribe(() => {
      if (!findFailedDraft(key, attemptId)) closeFailureToast(attemptId);
    }),
  });
  toast.error(addConsultationErrorTitle(displayName(draft), { uncertain: uncertainSince !== null }), {
    id: toastId,
    description: describeDraftFailure(draft),
    // Không tự tắt: người dùng có thể đang ở lead khác.
    duration: Infinity,
    classNames: TOAST_CLASS_NAMES,
    onDismiss: () => forgetFailureToast(attemptId, toastId),
    cancel: <DiscardToastButton draftKey={key} attemptId={attemptId} />,
    action: draft.notes.trim()
      ? {
          label: "Sao chép ghi chú",
          onClick: (event) => {
            // sonner đóng thông báo sau mỗi cú bấm trừ khi bị chặn; ở đây phải còn để bấm tiếp.
            event.preventDefault();
            // Đọc từ kho lúc bấm: ô không còn thì không còn gì để chép.
            const current = findFailedDraft(key, attemptId);
            if (current?.notes.trim()) void copyConsultationNotes(current.notes);
          },
        }
      : undefined,
  });
}

/**
 * Thông báo hỏng đi theo người đang đăng nhập: đóng của người khác, và hiện lại ô còn hỏng của người này — khung vừa gắn lại, hoặc
 * lượt hỏng về lúc không ai hiện được nó.
 */
export function syncFailureToasts(userId: number | null): void {
  for (const [attemptId, shown] of [...shownFailures]) {
    if (shown.userId !== userId) closeFailureToast(attemptId);
  }
  for (const draft of Object.values(useConsultationDraftStore.getState().drafts)) {
    if (draft.userId === userId && draft.phase === "failed" && !shownFailures.has(draft.attemptId)) {
      showFailureToast(draft);
    }
  }
}
