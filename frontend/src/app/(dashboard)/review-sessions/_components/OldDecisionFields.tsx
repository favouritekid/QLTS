"use client"

import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { OLD_DECISION_NUMBER_MAX_LENGTH } from "@/lib/zod/review-sessions"

/**
 * Hai ô của Quyết định cũ ⇒ giá trị gửi đi: ô trống = `null`; `complete` = cùng có hoặc cùng trống (kiểm DẠNG để khoá nút — máy
 * chủ là chốt: 400 `old_decision_incomplete`).
 */
export function oldDecisionInput(
  number: string,
  signedOn: string,
): { number: string | null; signedOn: string | null; complete: boolean } {
  const n = number.trim() || null
  const d = signedOn || null
  return { number: n, signedOn: d, complete: (n === null) === (d === null) }
}

/** Dùng chung cho hộp "Tạo lần xét" và hộp "Sửa Quyết định cũ". */
export function OldDecisionFields({
  idPrefix,
  number,
  signedOn,
  disabled,
  onNumberChange,
  onSignedOnChange,
}: {
  idPrefix: string
  number: string
  signedOn: string
  disabled: boolean
  onNumberChange: (value: string) => void
  onSignedOnChange: (value: string) => void
}) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="space-y-1">
        <Label htmlFor={`${idPrefix}-so`}>Số Quyết định cũ</Label>
        <Input
          id={`${idPrefix}-so`}
          data-testid={`${idPrefix}-so`}
          value={number}
          disabled={disabled}
          maxLength={OLD_DECISION_NUMBER_MAX_LENGTH}
          autoComplete="off"
          onChange={(e) => onNumberChange(e.target.value)}
        />
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${idPrefix}-ngay`}>Ngày ký Quyết định cũ</Label>
        <Input
          id={`${idPrefix}-ngay`}
          data-testid={`${idPrefix}-ngay`}
          type="date"
          // Thiếu `max` thì trình duyệt cho gõ năm tới sáu chữ số, mà ngày như thế không gửi đi được.
          max="9999-12-31"
          value={signedOn}
          disabled={disabled}
          onChange={(e) => onSignedOnChange(e.target.value)}
        />
      </div>
    </div>
  )
}
