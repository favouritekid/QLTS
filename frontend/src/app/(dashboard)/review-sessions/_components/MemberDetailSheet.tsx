"use client"

import Link from "next/link"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useRemoveReviewMember, useReviewMember } from "@/lib/hooks/use-review-sessions"
import { REMOVE_DONE, memberWriteErrorMessage } from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import { perChoiceStatusLabel, reasonLabel, scoreLabel } from "@/lib/review-sessions/row-labels"
import {
  MEMBER_REMOVE_REASON_MAX_LENGTH,
  codePointLength,
  type ReviewMemberIssue,
} from "@/lib/zod/review-sessions"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Bản soạn dở ở khung chi tiết của MỘT em — do màn cha giữ (sống qua lúc trang tải lại lỗi). */
export interface MemberDraft {
  memberId: number
  reason: string
}

interface Props {
  sessionId: number
  /** `null` ⇒ đóng khung */
  memberId: number | null
  /** `version` của E3 mới nhất đang xem — gửi kèm M6 */
  version: number
  busy: boolean
  draft: MemberDraft | null
  onDraftChange: (draft: MemberDraft | null) => void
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
 * S1 — khung chi tiết MỘT em của lần xét `list` (M2): mục cần xử lý, cảnh báo, dòng của lượt kiểm (`row`, `null` khi chưa kiểm), bỏ em
 * có lý do (M6 — chỉ khi máy chủ trả `can_remove`). Không gọi `review-reasons` (Ban thư ký không có quyền): câu lý do của từng
 * nguyện vọng lấy từ bảng câu sẵn có của giao diện.
 */
export function MemberDetailSheet({ sessionId, memberId, version, busy, draft, onDraftChange, onClose }: Props) {
  const q = useReviewMember(sessionId, memberId)
  const remove = useRemoveReviewMember(sessionId)
  const data = q.isError ? undefined : q.data
  const item = data?.item
  const row = data?.row ?? null
  const removing = draft !== null && draft.memberId === memberId
  const reason = removing ? draft.reason : ""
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
      { memberId, body: { reason: reason.trim(), version } },
      {
        onSuccess: () => {
          toast.success(REMOVE_DONE)
          close()
        },
      },
    )
  }

  return (
    <Sheet open={memberId !== null} onOpenChange={(open) => (open || remove.isPending ? undefined : close())}>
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

              {item.can_remove ? (
                removing ? (
                  <div className="space-y-2">
                    <Label htmlFor="bo-ly-do">Lý do bỏ hồ sơ (bắt buộc)</Label>
                    <Textarea
                      id="bo-ly-do"
                      data-testid="bo-ly-do"
                      value={reason}
                      disabled={remove.isPending}
                      onChange={(e) => onDraftChange({ memberId: item.member_id, reason: e.target.value })}
                    />
                    <p className="text-xs text-muted-foreground">
                      Tối đa {MEMBER_REMOVE_REASON_MAX_LENGTH} ký tự ({length}/{MEMBER_REMOVE_REASON_MAX_LENGTH}).
                    </p>
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" variant="outline" onClick={() => onDraftChange(null)} disabled={remove.isPending}>
                        Không bỏ
                      </Button>
                      <Button
                        type="button"
                        variant="destructive"
                        onClick={submit}
                        disabled={!reasonOk || remove.isPending || busy}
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
                    onClick={() => onDraftChange({ memberId: item.member_id, reason: "" })}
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
