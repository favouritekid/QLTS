// src/components/kpi/KpiFormDialog.tsx
"use client";

import { useId, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

/** Khớp `Reason` trong `app/schemas/kpi_planning.py`. */
const REASON_MIN_LENGTH = 5;
const REASON_MAX_LENGTH = 500;

interface Props {
  title: string;
  description?: ReactNode;
  /** Các ô riêng của thao tác, nằm trên ô lý do. */
  children?: ReactNode;
  confirmLabel: string;
  /** Các ô riêng chưa hợp lệ. */
  disabled?: boolean;
  pending: boolean;
  destructive?: boolean;
  /** Lập mới thì máy chủ không đòi lý do. */
  askReason?: boolean;
  className?: string;
  onConfirm: (reason: string) => void;
  onClose: () => void;
}

/**
 * Khung chung cho mọi thao tác ghi về chỉ tiêu: các ô riêng, lý do, nút lưu.
 *
 * Nơi gọi giữ thao tác ghi và chỉ đóng hộp khi máy chủ đã nhận, để bị từ chối thì người
 * dùng còn nguyên những gì vừa nhập.
 */
export function KpiFormDialog({
  title,
  description,
  children,
  confirmLabel,
  disabled = false,
  pending,
  destructive = false,
  askReason = true,
  className,
  onConfirm,
  onClose,
}: Props) {
  const reasonId = useId();
  const [reason, setReason] = useState("");
  const trimmed = reason.trim();
  const blocked =
    disabled || pending || (askReason && trimmed.length < REASON_MIN_LENGTH);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!blocked) onConfirm(trimmed);
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !pending && onClose()}>
      <DialogContent className={className}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className={description ? undefined : "sr-only"}>
            {description ?? title}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {children}
          {askReason && (
            <div className="space-y-2">
              <Label htmlFor={reasonId}>Lý do</Label>
              <Textarea
                id={reasonId}
                value={reason}
                maxLength={REASON_MAX_LENGTH}
                rows={2}
                aria-describedby={`${reasonId}-hint`}
                onChange={(e) => setReason(e.target.value)}
              />
              <p
                id={`${reasonId}-hint`}
                className="text-xs text-muted-foreground"
              >
                Bắt buộc, ít nhất {REASON_MIN_LENGTH} ký tự. Lý do được lưu trong
                lịch sử thay đổi.
              </p>
            </div>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={onClose}
              disabled={pending}
            >
              Huỷ
            </Button>
            <Button
              type="submit"
              variant={destructive ? "destructive" : "default"}
              disabled={blocked}
            >
              {pending ? "Đang lưu…" : confirmLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
