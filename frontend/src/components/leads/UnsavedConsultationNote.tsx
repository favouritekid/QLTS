// src/components/leads/UnsavedConsultationNote.tsx
/**
 * Khối "Ghi chú chưa lưu" cho các màn báo lỗi thay chỗ form: lead không mở được nữa (bị xoá, chuyển người) hoặc form không tải
 * được trạng thái. Ô ghi dở vẫn còn trong kho: không có khối này thì cán bộ không lấy lại được chữ đã gõ, và cảnh báo đóng tab
 * kêu mãi.
 */
"use client";

import { useEffect, useState, type MouseEvent } from "react";
import { Copy, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useSessionUser } from "@/hooks/useSessionUser";
import { copyToClipboard } from "@/lib/clipboard";
import {
  consultationDraftKey,
  hasUnsavedContent,
  useConsultationDraftStore,
  type ConsultationDraft,
} from "@/lib/stores/consultation-draft.store";
import { cn } from "@/lib/utils";

/** Chép ghi chú và báo kết quả — dùng chung với nút trên thông báo lưu hỏng. */
export async function copyConsultationNotes(notes: string): Promise<void> {
  if (await copyToClipboard(notes)) toast.success("Đã sao chép ghi chú");
  else toast.error("Không sao chép được, hãy bôi đen rồi chép tay");
}

/** Quá hạn này mà không bấm lần hai thì hỏi lại từ đầu, để một cú chạm nhầm về sau không thành lời xác nhận. */
const DISCARD_CONFIRM_MS = 5000;

/**
 * Nút "Bỏ nội dung" hai bước, dùng chung cho khối dưới đây và thông báo lưu hỏng. Chỉ nhớ SỐ BẢN của ô lúc bấm lần đầu, không
 * giữ ghi chú: ô đổi (hoặc sang lượt khác) thì lời xác nhận hết hiệu lực, kho cũng từ chối bỏ bản khác.
 */
export function useDiscardDraft(key: string, attemptId: number) {
  const revision = useConsultationDraftStore((s) => {
    const draft = s.drafts[key];
    return draft?.attemptId === attemptId ? draft.revision : null;
  });
  const discard = useConsultationDraftStore((s) => s.discard);
  const [askedRevision, setAskedRevision] = useState<number | null>(null);
  const isAsking = askedRevision !== null && askedRevision === revision;

  useEffect(() => {
    if (askedRevision === null) return;
    const timer = setTimeout(() => setAskedRevision(null), DISCARD_CONFIRM_MS);
    return () => clearTimeout(timer);
  }, [askedRevision]);

  const press = (event: MouseEvent) => {
    // Bấm đúp là MỘT thao tác, không phải một lần bấm và một lần xác nhận.
    if (event.detail > 1 || revision === null) return;
    if (isAsking) discard(key, revision);
    else setAskedRevision(revision);
  };

  return { label: isAsking ? "Bấm lần nữa để bỏ" : "Bỏ nội dung", press };
}

interface UnsavedConsultationNoteProps {
  leadId: number;
  className?: string;
}

export function UnsavedConsultationNote({ leadId, className }: UnsavedConsultationNoteProps) {
  const userId = useSessionUser()?.id ?? null;
  const draft = useConsultationDraftStore((s) =>
    userId === null ? undefined : s.drafts[consultationDraftKey(userId, leadId)]
  );

  if (!draft || !hasUnsavedContent(draft)) return null;
  return <UnsavedNote key={draft.key} draft={draft} className={className} />;
}

function UnsavedNote({ draft, className }: { draft: ConsultationDraft; className?: string }) {
  const { label: discardLabel, press: pressDiscard } = useDiscardDraft(draft.key, draft.attemptId);
  const isSaving = draft.phase === "saving";
  const hasNotes = draft.notes.trim().length > 0;
  const title = draft.failure?.uncertain ? "Ghi chú chưa rõ đã lưu hay chưa" : "Ghi chú chưa lưu";

  return (
    <section
      aria-label={title}
      className={cn(
        "space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-left text-sm text-amber-900",
        className
      )}
    >
      <p className="font-medium">
        {title}
        {draft.leadName ? ` cho ${draft.leadName}` : ""}
      </p>
      {draft.failure && <p className="whitespace-pre-line text-xs">{draft.failure.reason}</p>}
      <p className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words">
        {hasNotes ? draft.notes : "Chưa có chữ nào trong ghi chú."}
      </p>
      {draft.outcome && <p className="text-xs">Kết quả đã chọn: {draft.outcome.name}</p>}
      <div className="flex flex-wrap gap-2">
        {hasNotes && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-11 sm:h-8"
            onClick={() => void copyConsultationNotes(draft.notes)}
          >
            <Copy className="mr-1.5 h-3.5 w-3.5" />
            Sao chép ghi chú
          </Button>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-11 sm:h-8"
          disabled={isSaving}
          onClick={pressDiscard}
        >
          <Trash2 className="mr-1.5 h-3.5 w-3.5" />
          {isSaving ? "Đang lưu…" : discardLabel}
        </Button>
      </div>
    </section>
  );
}
