// src/components/leads/UnsavedConsultationNote.tsx
/**
 * Khối "Ghi chú chưa lưu" cho hai màn báo lỗi của lead. Lead bị xoá hoặc chuyển người thì form không hiện nữa, nhưng ô ghi dở
 * vẫn còn trong kho: không có khối này thì cán bộ không lấy lại được chữ đã gõ, và cảnh báo đóng tab kêu mãi.
 */
"use client";

import { Copy, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useSessionUser } from "@/hooks/useSessionUser";
import { copyToClipboard } from "@/lib/clipboard";
import {
  consultationDraftKey,
  hasUnsavedContent,
  useConsultationDraftStore,
} from "@/lib/stores/consultation-draft.store";
import { cn } from "@/lib/utils";

/** Chép ghi chú và báo kết quả — dùng chung với nút trên thông báo lưu hỏng. */
export async function copyConsultationNotes(notes: string): Promise<void> {
  if (await copyToClipboard(notes)) toast.success("Đã sao chép ghi chú");
  else toast.error("Không sao chép được, hãy bôi đen rồi chép tay");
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
  const discard = useConsultationDraftStore((s) => s.discard);

  if (!draft || !hasUnsavedContent(draft)) return null;

  const isSaving = draft.phase === "saving";
  const hasNotes = draft.notes.trim().length > 0;

  return (
    <section
      aria-label="Ghi chú chưa lưu"
      className={cn(
        "space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-left text-sm text-amber-900",
        className
      )}
    >
      <p className="font-medium">
        Ghi chú chưa lưu{draft.leadName ? ` cho ${draft.leadName}` : ""}
      </p>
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
          onClick={() => discard(draft.key, draft.attemptId)}
        >
          <Trash2 className="mr-1.5 h-3.5 w-3.5" />
          {isSaving ? "Đang lưu…" : "Bỏ nội dung"}
        </Button>
      </div>
    </section>
  );
}
