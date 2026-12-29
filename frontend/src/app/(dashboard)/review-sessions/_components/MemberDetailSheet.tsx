"use client"

import type { Dispatch, SetStateAction } from "react"
import Link from "next/link"
import { useIsMutating } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import type { AnswerDraft } from "@/components/admission-review/ReviewSelectionPicker"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Label } from "@/components/ui/label"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { reviewWriteKey, useRemoveReviewMember, useReviewMember } from "@/lib/hooks/use-review-sessions"
import {
  REMOVE_AS_MISTAKE_HINT,
  REMOVE_AS_MISTAKE_LABEL,
  REMOVE_DONE,
  memberWriteErrorMessage,
} from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import { perChoiceStatusLabel, reasonLabel, scoreLabel } from "@/lib/review-sessions/row-labels"
import {
  MEMBER_REMOVE_REASON_MAX_LENGTH,
  codePointLength,
  type ReviewMemberIssue,
} from "@/lib/zod/review-sessions"
import type { SecretaryQuestion } from "@/lib/zod/review-selections"

import type { AdjustmentDraft } from "./MemberAdjustmentSection"
import { MemberDecisionSection } from "./MemberDecisionSection"
import { ReselectNotice } from "./MemberPasteDialog"
import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Bản soạn dở ở khung chi tiết của MỘT em — do màn cha giữ (sống qua lúc trang tải lại lỗi). */
export interface MemberDraft {
  memberId: number
  /** phần "Bỏ khỏi danh sách" đang mở */
  remove: { reason: string; asMistake: boolean } | null
  answers: Partial<Record<SecretaryQuestion, AnswerDraft>>
  adjustment: AdjustmentDraft | null
}

const emptyDraft = (memberId: number): MemberDraft => ({ memberId, remove: null, answers: {}, adjustment: null })

interface Props {
  sessionId: number
  /** `null` ⇒ đóng khung */
  memberId: number | null
  /** `version` của E3 mới nhất đang xem — gửi kèm M6 */
  version: number
  /** `has_selections` của E3 */
  hasSelections: boolean
  busy: boolean
  draft: MemberDraft | null
  /** nhận cả hàm cập nhật: ghi xong một phần không được đè chữ đang gõ ở phần khác */
  onDraftChange: Dispatch<SetStateAction<MemberDraft | null>>
  onClose: () => void
}

function Issues({ title, items, testId }: { title: string; items: ReviewMemberIssue[]; testId: string }) {
  if (items.length === 0) return null
  return (
    <section className="space-y-2" data-testid={testId}>
      <h3 className="text-sm font-medium">{title}</h3>
      <ul className="space-y-2 text-sm">
        {items.map((i, n) => (
          <li key={`${i.code}-${n}`} className="rounded-md border p-2">
            <p className="font-medium">{i.text}</p>
            {i.detail !== null ? <p className="text-muted-foreground">{i.detail}</p> : null}
            <p>Ai xử lý: {i.owner_group_label}</p>
            <p>Bước tiếp theo: {i.next_step}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}

/**
 * S1 — khung chi tiết MỘT em của lần xét `list` (M2): mục cần xử lý, cảnh báo, dòng của lượt kiểm (`row`, `null` khi chưa kiểm), kết quả
 * cuối (`decision`, S2), bỏ em có lý do (M6 — chỉ khi máy chủ trả `can_remove`). Không gọi `review-reasons` (Ban thư ký không có quyền): câu lý do của từng
 * nguyện vọng lấy từ bảng câu sẵn có của giao diện.
 */
export function MemberDetailSheet({ sessionId, memberId, version, hasSelections, busy, draft, onDraftChange, onClose }: Props) {
  const q = useReviewMember(sessionId, memberId)
  const remove = useRemoveReviewMember(sessionId)
  const data = q.isError ? undefined : q.data
  const item = data?.item
  const row = data?.row ?? null
  const own = draft !== null && draft.memberId === memberId ? draft : null
  const removing = own?.remove ?? null
  const reason = removing?.reason ?? ""
  const asMistake = removing?.asMistake ?? false
  // Đang gửi hoặc đang tải lại ⇒ lần ghi sau phải chờ `version`, `last_selection_id` mới. Đang gửi thì khung cũng chưa đóng: đóng là mất câu
  // từ chối của máy chủ và lý do đã gõ.
  const sending = useIsMutating({ mutationKey: reviewWriteKey(sessionId) }) > 0
  const locked = busy || q.isFetching || sending
  const change = (patch: (current: MemberDraft) => MemberDraft) => {
    if (memberId === null) return
    onDraftChange((previous) => patch(previous?.memberId === memberId ? previous : emptyDraft(memberId)))
  }
  const length = codePointLength(reason.trim())
  const reasonOk = length >= 1 && length <= MEMBER_REMOVE_REASON_MAX_LENGTH

  const close = () => {
    remove.reset()
    onDraftChange(null)
    onClose()
  }

  const submit = () => {
    if (memberId === null || !reasonOk) return
    remove.mutate(
      { memberId, body: { reason: reason.trim(), version, ...(asMistake ? { as_mistake: true } : {}) } },
      {
        onSuccess: () => {
          toast.success(REMOVE_DONE)
          close()
        },
      },
    )
  }

  return (
    <Sheet open={memberId !== null} onOpenChange={(open) => (open || sending ? undefined : close())}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl" data-testid="khung-ho-so">
        <SheetHeader>
          <SheetTitle data-testid="khung-ten">{item ? item.full_name : "Chi tiết hồ sơ"}</SheetTitle>
          <SheetDescription data-testid="khung-dau">
            {item ? `${item.profile_code} · ${item.result_label}` : "Kết quả và các mục cần xử lý của hồ sơ."}
          </SheetDescription>
        </SheetHeader>

        <div className="mt-4 space-y-4">
          {q.isError ? (
            <ReviewErrorAlert testId="khung-loi" message={describeReviewSessionError(q.error, "read").message} />
          ) : !data || !item ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Đang tải hồ sơ…
            </p>
          ) : (
            <>
              {/* Ban thư ký thấy danh sách toàn trường, trang hồ sơ thì theo đơn vị / người phụ trách ⇒ máy chủ nói có mở được không. */}
              {data.can_open_profile ? (
                <Link
                  href={`/admissions/${item.profile_id}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm underline"
                  data-testid="khung-mo-ho-so"
                >
                  Mở hồ sơ
                </Link>
              ) : null}
              <p className="text-sm text-muted-foreground">
                Thêm lúc {formatDateTimeVN(item.added_at)}
                {item.added_by_full_name !== null ? ` bởi ${item.added_by_full_name}` : ""} ·{" "}
                {data.run ? `Kiểm lúc ${formatDateTimeVN(data.run.finished_at)}` : "Chưa kiểm"}
              </p>
              <Issues title="Mục cần xử lý" items={item.issues} testId="khung-muc" />
              <Issues title="Cảnh báo" items={item.warnings} testId="khung-canh-bao" />

              {row !== null ? (
                <section className="space-y-1 text-sm" data-testid="khung-dong">
                  <h3 className="font-medium">Kết quả của lượt kiểm</h3>
                  <p>Tổng điểm xét: {scoreLabel(row.review_total)}</p>
                  <p>Điểm sàn: {scoreLabel(row.floor_score)}</p>
                  {row.per_choice.length ? (
                    <ul className="list-disc pl-5">
                      {row.per_choice.map((c) => (
                        <li key={c.choice_id}>
                          NV{c.display_order}: {perChoiceStatusLabel(c.status)}
                          {c.reason_codes.length ? ` — ${c.reason_codes.map((code) => reasonLabel(code)).join("; ")}` : ""}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </section>
              ) : null}

              {data.decision !== null ? (
                <MemberDecisionSection
                  key={item.member_id}
                  sessionId={sessionId}
                  detail={data}
                  decision={data.decision}
                  busy={locked}
                  answers={own?.answers ?? {}}
                  onAnswerChange={(question, answer) =>
                    change((current) => {
                      const answers = { ...current.answers }
                      if (answer === null) delete answers[question]
                      else answers[question] = answer
                      return { ...current, answers }
                    })
                  }
                  adjustmentDraft={own?.adjustment ?? null}
                  onAdjustmentChange={(adjustment) => change((current) => ({ ...current, adjustment }))}
                />
              ) : null}

              {item.can_remove ? (
                removing !== null ? (
                  <div className="space-y-2">
                    <Label htmlFor="bo-ly-do">Lý do bỏ hồ sơ (bắt buộc)</Label>
                    <Textarea
                      id="bo-ly-do"
                      data-testid="bo-ly-do"
                      value={reason}
                      disabled={remove.isPending}
                      onChange={(e) => change((current) => ({ ...current, remove: { reason: e.target.value, asMistake } }))}
                    />
                    <p className="text-xs text-muted-foreground">
                      Tối đa {MEMBER_REMOVE_REASON_MAX_LENGTH} ký tự ({length}/{MEMBER_REMOVE_REASON_MAX_LENGTH}).
                    </p>
                    <div className="flex items-center gap-2">
                      <Checkbox
                        id="bo-dua-nham"
                        data-testid="bo-dua-nham"
                        checked={asMistake}
                        disabled={remove.isPending}
                        aria-describedby="bo-dua-nham-giai-thich"
                        onCheckedChange={(checked) =>
                          change((current) => ({ ...current, remove: { reason, asMistake: checked === true } }))
                        }
                      />
                      <Label htmlFor="bo-dua-nham">{REMOVE_AS_MISTAKE_LABEL}</Label>
                    </div>
                    <p id="bo-dua-nham-giai-thich" className="text-xs text-muted-foreground">
                      {REMOVE_AS_MISTAKE_HINT}
                    </p>
                    <ReselectNotice show={hasSelections} />
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => change((current) => ({ ...current, remove: null }))}
                        disabled={remove.isPending}
                      >
                        Không bỏ
                      </Button>
                      <Button
                        type="button"
                        variant="destructive"
                        onClick={submit}
                        disabled={!reasonOk || locked}
                        data-testid="bo-xac-nhan"
                      >
                        {remove.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                        Xác nhận bỏ
                      </Button>
                    </div>
                  </div>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => change((current) => ({ ...current, remove: { reason: "", asMistake: false } }))}
                    data-testid="bo-mo"
                  >
                    Bỏ khỏi danh sách
                  </Button>
                )
              ) : null}
            </>
          )}
          {remove.error ? (
            <ReviewErrorAlert
              testId="bo-loi"
              message={memberWriteErrorMessage(describeReviewSessionError(remove.error, "write"))}
            />
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  )
}
