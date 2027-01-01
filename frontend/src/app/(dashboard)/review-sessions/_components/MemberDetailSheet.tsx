"use client"

import type { Dispatch, SetStateAction } from "react"
import Link from "next/link"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { DraftChangedNotice } from "@/components/admission-review/DraftChangedNotice"
import type { AnswerDraft } from "@/components/admission-review/ReviewSelectionPicker"
import { WriteErrorNotice } from "@/components/admission-review/WriteErrorNotice"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Label } from "@/components/ui/label"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useRemoveReviewMember, useReviewMember, useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { isMemberSlot, memberSlotId } from "@/lib/review-sessions/draft-id"
import {
  REMOVE_AS_MISTAKE_HINT,
  REMOVE_AS_MISTAKE_LABEL,
  REMOVE_DONE,
  detachedWriteErrorMessage,
  isStaleWrite,
  memberWriteErrorMessage,
  reloadState,
  writeError,
  type ReadState,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import { advanceAnchor, type DraftAnchor } from "@/lib/review-selections/draft-anchor"
import { RELOAD_BUTTON, describeReviewSessionError } from "@/lib/review-sessions/messages"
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
  /** phần "Bỏ khỏi danh sách" đang mở; `baseVersion`: `version` của lần xét lúc mở */
  remove: { reason: string; asMistake: boolean; baseVersion: number } | null
  answers: Partial<Record<SecretaryQuestion, AnswerDraft>>
  adjustment: AdjustmentDraft | null
  /** câu từ chối của lần ghi gần nhất ở từng phần: sống qua lúc khung tải lại lỗi */
  errors: Partial<Record<WriteSlot, WriteError>>
}

type WriteSlot = SecretaryQuestion | "adjustment" | "remove"

const slotErrorTestId = (slot: WriteSlot) =>
  slot === "remove" ? "bo-loi" : slot === "adjustment" ? "loi-dieu-chinh" : `loi-${slot}`

/** Mọi câu từ chối còn treo của khung, kèm mã phần tử của từng câu. */
export const memberDraftErrors = (draft: MemberDraft | null): [testId: string, error: WriteError][] =>
  (Object.entries(draft?.errors ?? {}) as [WriteSlot, WriteError][]).map(([slot, error]) => [slotErrorTestId(slot), error])

const emptyDraft = (memberId: number): MemberDraft => ({ memberId, remove: null, answers: {}, adjustment: null, errors: {} })

function withError(draft: MemberDraft, slot: WriteSlot, error: WriteError | null): MemberDraft {
  const errors = { ...draft.errors }
  if (error === null) delete errors[slot]
  else errors[slot] = error
  return { ...draft, errors }
}

/** Người dùng vừa ghi xong một câu ⇒ các bản soạn khác cùng mốc chuyển sang dòng mới. */
function advanceDrafts(draft: MemberDraft, sent: DraftAnchor, newId: number): MemberDraft {
  const answers: MemberDraft["answers"] = {}
  for (const [question, answer] of Object.entries(draft.answers) as [SecretaryQuestion, AnswerDraft][]) {
    answers[question] = advanceAnchor(answer, sent, newId)
  }
  const adjustment = draft.adjustment === null ? null : advanceAnchor(draft.adjustment, sent, newId)
  return { ...draft, answers, adjustment }
}

interface Props {
  sessionId: number
  /** `null` ⇒ đóng khung */
  memberId: number | null
  /** `version` của E3 mới nhất đang xem — gửi kèm M6 */
  version: number
  /** `has_selections` của E3 */
  hasSelections: boolean
  /** lúc E3 đang xem được đọc xong, và cách đọc lại nó */
  sessionReadAt: number
  onReloadSession: () => void
  /** đọc lại riêng E3: `hasSelections` có thể vừa đổi mà `version` không đổi */
  onRefreshSession: () => void
  /** người xem bấm được nút chạy kiểm ở trang */
  canRecheck: boolean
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
 * cuối (`decision`, S2), bỏ em có lý do (M6 — chỉ khi máy chủ trả `can_remove`). Không gọi `review-reasons` (Ban thư ký không có quyền):
 * câu lý do của từng nguyện vọng lấy từ bảng câu sẵn có của giao diện.
 */
export function MemberDetailSheet(props: Props) {
  const { sessionId, memberId, version, hasSelections, sessionReadAt, onReloadSession, onRefreshSession, busy } = props
  const { canRecheck, draft, onDraftChange, onClose } = props
  const q = useReviewMember(sessionId, memberId)
  const data = q.isError ? undefined : q.data
  const item = data?.item
  const row = data?.row ?? null
  const own = draft !== null && draft.memberId === memberId ? draft : null
  const removing = own?.remove ?? null
  const reason = removing?.reason ?? ""
  const asMistake = removing?.asMistake ?? false
  // Đang gửi hoặc đang tải lại ⇒ lần ghi sau phải chờ `version`, `last_selection_id` mới. Lệnh của chính em này đang gửi thì khung cũng chưa
  // đóng: đóng là mất câu từ chối của máy chủ và lý do đã gõ.
  const pending = useReviewWritesPending(sessionId)
  const locked = busy || q.isFetching || pending.length > 0
  const sending = memberId !== null && pending.some((id) => isMemberSlot(id, memberId))
  const removeSlot = memberId === null ? undefined : memberSlotId(memberId, "remove")
  const sendingRemove = removeSlot !== undefined && pending.includes(removeSlot)
  /** Chỉ đụng bản soạn của em `memberId`; màn cha xoá bản soạn khi mở em khác. */
  const change = (patch: (current: MemberDraft) => MemberDraft) => {
    if (memberId === null) return
    onDraftChange((previous) =>
      previous !== null && previous.memberId !== memberId ? previous : patch(previous ?? emptyDraft(memberId)),
    )
  }
  const length = codePointLength(reason.trim())
  const reasonOk = length >= 1 && length <= MEMBER_REMOVE_REASON_MAX_LENGTH
  // Lần xét đổi giữa chừng ⇒ xem lại rồi mới bỏ được.
  const removeChanged = removing !== null && removing.baseVersion !== version

  const close = () => {
    onDraftChange(null)
    onClose()
  }

  const remove = useRemoveReviewMember(sessionId, {
    onSuccess: (removedId) => {
      toast.success(REMOVE_DONE)
      if (removedId === memberId) close()
    },
    onError: (e, removedId) => {
      const failed = writeError(e)
      onDraftChange((d) => (d !== null && d.memberId === removedId ? withError(d, "remove", failed) : d))
    },
  })

  const submit = () => {
    if (memberId === null || removeSlot === undefined || removing === null || !reasonOk) return
    change((current) => withError(current, "remove", null))
    remove.mutate({
      draftId: removeSlot,
      memberId,
      noticeShown: hasSelections,
      body: { reason: reason.trim(), version: removing.baseVersion, ...(asMistake ? { as_mistake: true } : {}) },
    })
  }

  const memberRead: ReadState = { isFetching: q.isFetching, isError: q.isError, dataUpdatedAt: q.dataUpdatedAt }
  const reloadMember = () => void q.refetch()
  const errors = own?.errors ?? {}
  // Phần nào đang vẽ thì câu lỗi nằm ở đó; phần không còn vẽ (khung tải lỗi, câu hỏi đã rời) thì hiện ở cuối khung.
  const decision = data?.decision ?? null
  const drawn = new Set<string>([
    ...(decision?.questions.map((question) => question.question) ?? []),
    ...(decision !== null && (decision.can_adjust || decision.adjustment.current !== null) ? ["adjustment"] : []),
  ])
  const orphaned = (Object.entries(errors) as [WriteSlot, WriteError][]).filter(([slot]) => slot !== "remove" && !drawn.has(slot))
  const removeError = errors.remove ?? null
  const removeFormDrawn = item?.can_remove === true && removing !== null
  // Bỏ em thì phải xem lại cả lần xét lẫn em này ⇒ hai lượt đọc đều xong mới nói "đã tải bản mới".
  const removeState =
    removeError === null
      ? null
      : reloadState(
          { isFetching: busy || q.isFetching, isError: q.isError, dataUpdatedAt: Math.min(sessionReadAt, q.dataUpdatedAt) },
          removeError.at,
        )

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
            <ReviewErrorAlert testId="khung-loi" message={describeReviewSessionError(q.error, "read").message}>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={reloadMember}
                disabled={q.isFetching}
                data-testid="khung-tai-lai"
              >
                {RELOAD_BUTTON}
              </Button>
            </ReviewErrorAlert>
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
                  canRecheck={canRecheck}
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
                  errors={errors}
                  onErrorChange={(slot, error) => change((current) => withError(current, slot, error))}
                  onSaved={(sent, newId) => change((current) => advanceDrafts(current, sent, newId))}
                  read={memberRead}
                  onReload={reloadMember}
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
                      disabled={sendingRemove}
                      onChange={(e) =>
                        change((current) => ({ ...current, remove: { ...removing, reason: e.target.value } }))
                      }
                    />
                    <p className="text-xs text-muted-foreground">
                      Tối đa {MEMBER_REMOVE_REASON_MAX_LENGTH} ký tự ({length}/{MEMBER_REMOVE_REASON_MAX_LENGTH}).
                    </p>
                    <div className="flex items-center gap-2">
                      <Checkbox
                        id="bo-dua-nham"
                        data-testid="bo-dua-nham"
                        checked={asMistake}
                        disabled={sendingRemove}
                        aria-describedby="bo-dua-nham-giai-thich"
                        onCheckedChange={(checked) =>
                          change((current) => ({ ...current, remove: { ...removing, asMistake: checked === true } }))
                        }
                      />
                      <Label htmlFor="bo-dua-nham">{REMOVE_AS_MISTAKE_LABEL}</Label>
                    </div>
                    <p id="bo-dua-nham-giai-thich" className="text-xs text-muted-foreground">
                      {REMOVE_AS_MISTAKE_HINT}
                    </p>
                    <ReselectNotice show={hasSelections} />
                    {removeChanged && !locked ? (
                      <DraftChangedNotice
                        testId="doi-bo"
                        onAccept={() => change((current) => ({ ...current, remove: { ...removing, baseVersion: version } }))}
                      />
                    ) : null}
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => change((current) => withError({ ...current, remove: null }, "remove", null))}
                        disabled={sendingRemove}
                      >
                        Không bỏ
                      </Button>
                      <Button
                        type="button"
                        variant="destructive"
                        onClick={submit}
                        disabled={!reasonOk || locked || removeChanged}
                        data-testid="bo-xac-nhan"
                      >
                        {sendingRemove ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                        Xác nhận bỏ
                      </Button>
                    </div>
                  </div>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={locked}
                    onClick={() => {
                      change((current) => ({ ...current, remove: { reason: "", asMistake: false, baseVersion: version } }))
                      onRefreshSession()
                    }}
                    data-testid="bo-mo"
                  >
                    Bỏ khỏi danh sách
                  </Button>
                )
              ) : null}
            </>
          )}
          {orphaned.map(([slot, error]) => {
            const state = reloadState(memberRead, error.at)
            return (
              <WriteErrorNotice
                key={slot}
                testId={slotErrorTestId(slot)}
                message={detachedWriteErrorMessage(error.view, state)}
                // Khung tải lỗi thì nút Tải lại đã nằm ở câu lỗi trên cùng.
                onReload={!q.isError && isStaleWrite(error.view) && state === "failed" ? reloadMember : null}
              />
            )
          })}
          {removeError !== null && removeState !== null ? (
            <ReviewErrorAlert
              testId="bo-loi"
              message={(removeFormDrawn ? memberWriteErrorMessage : detachedWriteErrorMessage)(removeError.view, removeState)}
            >
              {!q.isError && isStaleWrite(removeError.view) && removeState === "failed" ? (
                <Button type="button" variant="outline" size="sm" onClick={onReloadSession} data-testid="bo-loi-tai-lai">
                  {RELOAD_BUTTON}
                </Button>
              ) : null}
            </ReviewErrorAlert>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  )
}
