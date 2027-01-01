"use client"

import { useRouter } from "next/navigation"
import { useState } from "react"
import { Loader2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { NavGatedLink } from "@/components/common/NavGatedLink"
import { useCreateReviewSession, useReviewRounds } from "@/lib/hooks/use-review-sessions"
import {
  CREATE_NOTE,
  CREATE_UNCERTAIN,
  RELOAD_BUTTON,
  describeReviewSessionError,
  quotaTableHref,
  quotaTableLinkLabel,
  roundStateLabel,
} from "@/lib/review-sessions/messages"
import { OLD_DECISION_PAIR_HINT, SCOPE_LABEL } from "@/lib/review-sessions/member-messages"
import { reviewSessionHref } from "@/lib/review-sessions/url"
import type { ReviewRoundOption, ReviewScopeKind } from "@/lib/zod/review-sessions"

import { OldDecisionFields, oldDecisionInput } from "./OldDecisionFields"
import { ReviewErrorAlert } from "./ReviewErrorAlert"
import { yearOptions } from "./years"

const SELECT_CLASS = "h-10 w-full rounded-md border border-border bg-card px-2 text-sm md:h-9"

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  defaultYear: number
  /** Máy chủ có nhận phạm vi "Theo danh sách" không (E2 `supports_list_scope`). `false` ⇒ không hiện ô chọn phạm vi, chỉ tạo toàn năm. */
  allowListScope: boolean
}

/**
 * M1 — hộp "Tạo lần xét" (E1). Chọn năm ⇒ tải đợt của năm ⇒ chọn đợt ⇒ Tạo. Owner G1: ĐƯỢC chọn đợt "Ngừng", KHÔNG được chọn đợt
 * đã lưu trữ. Tầng CHỦ SỞ HỮU là máy chủ (`admission_review_service.round_accepts_new_session` ⇒ 400 `review_round_archived`, màn
 * hiện nguyên câu máy chủ). Ở đây chỉ là lớp UX thêm (phụ lục HĐ4 E10 §2, rà R2): đợt có `archived_at` hiện nhãn "Đã lưu trữ" và
 * KHÔNG chọn được, để người dùng khỏi gặp một lượt 400 đoán trước được. Nội dung chỉ dựng khi hộp mở ⇒ mở lại là bắt đầu sạch.
 */
export function CreateReviewSessionDialog({ open, onOpenChange, defaultYear, allowListScope }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="hop-tao-lan-xet">
        <DialogHeader>
          <DialogTitle>Tạo lần xét nháp</DialogTitle>
          <DialogDescription>{CREATE_NOTE}</DialogDescription>
        </DialogHeader>
        {open ? (
          <CreateReviewSessionForm
            defaultYear={defaultYear}
            allowListScope={allowListScope}
            onClose={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

interface CreateErrorView {
  message: string
  /** năm lấy từ `academic_year` trong THÂN 409 `REVIEW_QUOTA_TABLE_MISSING` (đính chính 2 §3) */
  quotaYear: number | null
}

/**
 * Lỗi E1 (thiết kế §3.2): 409 thiếu bảng ⇒ câu máy chủ + liên kết bảng chỉ tiêu năm ấy; mất kết nối / 5xx (trừ đóng băng) ⇒ "chưa
 * rõ đã tạo hay chưa"; còn lại theo bảng chung §5. Rẽ nhánh theo MÃ.
 */
function createErrorView(error: unknown): CreateErrorView {
  const v = describeReviewSessionError(error, "write")
  if (v.errorCode === "REVIEW_QUOTA_TABLE_MISSING") {
    const y = v.data?.academic_year
    return { message: v.message, quotaYear: typeof y === "number" && Number.isInteger(y) ? y : null }
  }
  if (v.kind === "uncertain" || (v.kind !== "frozen" && v.status !== undefined && v.status >= 500)) {
    return { message: CREATE_UNCERTAIN, quotaYear: null }
  }
  return { message: v.message, quotaYear: null }
}

/**
 * Đợt CHỌN ĐƯỢC trong hộp = chưa lưu trữ (`archived_at` trống) — cùng nghĩa vị từ máy chủ `round_accepts_new_session` (máy chủ là
 * chốt). MỘT chỗ cho cả khoá lựa chọn lẫn kiểm "đợt đã chọn còn hợp lệ" (sau 400, danh sách đợt tải lại có thể đã lưu trữ đợt ấy).
 */
function roundSelectable(round: ReviewRoundOption): boolean {
  return round.archived_at === null
}

function CreateReviewSessionForm({
  defaultYear,
  allowListScope,
  onClose,
}: Pick<Props, "defaultYear" | "allowListScope"> & { onClose: () => void }) {
  const router = useRouter()
  const [year, setYear] = useState(defaultYear)
  const [roundId, setRoundId] = useState("")
  const [chosenScope, setScope] = useState<ReviewScopeKind>("year")
  // Máy chủ thôi hỗ trợ giữa chừng (lùi ảnh lúc hộp đang mở) ⇒ về toàn năm, không gửi khoá mà nó từ chối.
  const scope: ReviewScopeKind = allowListScope ? chosenScope : "year"
  const [decisionNumber, setDecisionNumber] = useState("")
  const [decisionDate, setDecisionDate] = useState("")
  const decision = oldDecisionInput(decisionNumber, decisionDate)
  // Hai ô chỉ có nghĩa với "Theo danh sách" — "Toàn năm" không gửi (máy chủ: 400 `old_decision_scope_invalid`).
  const decisionOk = scope === "year" || decision.complete
  const rounds = useReviewRounds(year)
  const create = useCreateReviewSession()

  const roundItems: ReviewRoundOption[] = rounds.isError ? [] : (rounds.data?.items ?? [])
  // Đợt đã chọn phải còn trong danh sách MỚI NHẤT và còn chọn được (sau 400 `review_round_invalid` / `review_round_archived`
  // danh sách được tải lại).
  const roundSelected = roundItems.some((r) => String(r.id) === roundId && roundSelectable(r))
  const canSubmit = roundSelected && decisionOk && !create.isPending && !rounds.isFetching
  const err = create.error ? createErrorView(create.error) : null

  const submit = () => {
    create.mutate(
      // "Toàn năm": thân y như trước S1 (máy chủ hiểu thiếu `scope_kind` là "year").
      scope === "year"
        ? { academic_year: year, admission_round_id: Number(roundId) }
        : {
            academic_year: year,
            admission_round_id: Number(roundId),
            scope_kind: scope,
            old_decision_number: decision.number,
            old_decision_date: decision.signedOn,
          },
      {
        onSuccess: (session) => {
          onClose()
          router.push(reviewSessionHref(session.id))
        },
      },
    )
  }

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <Label htmlFor="tao-nam">Năm tuyển sinh</Label>
        <select
          id="tao-nam"
          data-testid="tao-nam"
          className={SELECT_CLASS}
          value={year}
          disabled={create.isPending}
          onChange={(e) => {
            setYear(Number(e.target.value))
            setRoundId("")
            create.reset()
          }}
        >
          {yearOptions(year).map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </select>
      </div>

      <div className="space-y-1">
        <Label htmlFor="tao-dot">Đợt</Label>
        {rounds.isError ? (
          <ReviewErrorAlert testId="tao-dot-loi" message={describeReviewSessionError(rounds.error, "read").message}>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void rounds.refetch()}
              disabled={rounds.isFetching}
              data-testid="tao-dot-tai-lai"
            >
              {RELOAD_BUTTON}
            </Button>
          </ReviewErrorAlert>
        ) : !rounds.data ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="tao-dot-dang-tai">
            <Loader2 className="h-4 w-4 animate-spin" /> Đang tải danh sách đợt…
          </p>
        ) : roundItems.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="tao-dot-rong">
            Năm {year} chưa có đợt tuyển sinh nào.
          </p>
        ) : (
          <select
            id="tao-dot"
            data-testid="tao-dot"
            className={SELECT_CLASS}
            value={roundSelected ? roundId : ""}
            disabled={create.isPending}
            onChange={(e) => {
              setRoundId(e.target.value)
              create.reset()
            }}
          >
            <option value="">— Chọn đợt —</option>
            {roundItems.map((r) => (
              <option key={r.id} value={String(r.id)} disabled={!roundSelectable(r)}>
                {`${r.round_name} (${r.round_code}) — ${roundStateLabel(r)}`}
              </option>
            ))}
          </select>
        )}
      </div>

      {allowListScope ? (
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Phạm vi</legend>
          {(["year", "list"] as const).map((value) => (
            <label key={value} className="mr-4 inline-flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="tao-pham-vi"
                value={value}
                checked={scope === value}
                disabled={create.isPending}
                onChange={() => {
                  setScope(value)
                  create.reset()
                }}
                data-testid={`tao-pham-vi-${value}`}
              />
              {SCOPE_LABEL[value]}
            </label>
          ))}
        </fieldset>
      ) : null}

      {scope === "list" ? (
        <div className="space-y-2">
          <OldDecisionFields
            idPrefix="tao-qd"
            number={decisionNumber}
            signedOn={decisionDate}
            disabled={create.isPending}
            onNumberChange={(v) => {
              setDecisionNumber(v)
              create.reset()
            }}
            onSignedOnChange={(v) => {
              setDecisionDate(v)
              create.reset()
            }}
          />
          {!decision.complete ? (
            <p className="text-sm text-destructive" role="alert" data-testid="tao-qd-thieu">
              {OLD_DECISION_PAIR_HINT}
            </p>
          ) : null}
        </div>
      ) : null}

      {err ? (
        <ReviewErrorAlert testId="tao-loi" message={err.message}>
          {err.quotaYear !== null ? (
            <NavGatedLink href={quotaTableHref(err.quotaYear)} className="font-medium underline" testId="tao-lien-ket-bang-chi-tieu">
              {quotaTableLinkLabel(err.quotaYear)}
            </NavGatedLink>
          ) : null}
        </ReviewErrorAlert>
      ) : null}

      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={create.isPending}>
          Bỏ
        </Button>
        <Button type="button" onClick={submit} disabled={!canSubmit} data-testid="tao-xac-nhan">
          {create.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          Tạo
        </Button>
      </DialogFooter>
    </div>
  )
}
