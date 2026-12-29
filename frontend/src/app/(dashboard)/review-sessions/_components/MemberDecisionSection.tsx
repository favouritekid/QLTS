"use client"

/**
 * S2 — khối "Kết quả cuối" của một em: trúng hay loại, ai quyết, các câu Ban thư ký phải trả lời, rồi phần Admin điều chỉnh. Mọi câu,
 * cờ, số do máy chủ trả.
 */
import { ReviewSelectionPicker, type AnswerDraft } from "@/components/admission-review/ReviewSelectionPicker"
import {
  RUN_RULE_OUTDATED_FACT,
  RUN_RULE_OUTDATED_MESSAGE,
  decisionSourceLabel,
  seatTieText,
} from "@/lib/review-selections/messages"
import type { MemberDecision } from "@/lib/zod/review-decision"
import type { SecretaryQuestion } from "@/lib/zod/review-selections"
import type { ReviewMemberDetail } from "@/lib/zod/review-sessions"

import { MemberAdjustmentSection, type AdjustmentDraft } from "./MemberAdjustmentSection"

interface Props {
  sessionId: number
  detail: ReviewMemberDetail
  decision: MemberDecision
  busy: boolean
  answers: Partial<Record<SecretaryQuestion, AnswerDraft>>
  onAnswerChange: (question: SecretaryQuestion, draft: AnswerDraft | null) => void
  adjustmentDraft: AdjustmentDraft | null
  onAdjustmentChange: (draft: AdjustmentDraft | null) => void
}

export function MemberDecisionSection({
  sessionId,
  detail,
  decision,
  busy,
  answers,
  onAnswerChange,
  adjustmentDraft,
  onAdjustmentChange,
}: Props) {
  const { item, row } = detail
  const source = decisionSourceLabel(decision.decision_source)
  const choiceOrder = (choiceId: number | null) => row?.per_choice.find((c) => c.choice_id === choiceId)?.display_order
  const finalOrder = decision.outcome === "admitted" ? choiceOrder(decision.final_choice_id) : undefined
  const basedOn = {
    runId: decision.based_on_run_id,
    rowHash: decision.row_hash,
    lastSelectionId: decision.last_selection_id,
  }

  return (
    <section className="space-y-3" data-testid="khung-ket-qua-cuoi">
      <h3 className="text-sm font-medium">Kết quả cuối</h3>
      <p className="text-sm" data-testid="ket-qua-cuoi-dong">
        <span className="font-medium">{item.outcome_label ?? "—"}</span>
        {source !== null ? ` · ${source}` : ""}
        {finalOrder !== undefined ? ` · Nguyện vọng ${finalOrder}` : ""}
      </p>
      {decision.seat_ties.map((tie) => (
        <p key={tie.limit} className="text-sm text-muted-foreground" data-testid="cau-bang-diem">
          {seatTieText(tie)}
        </p>
      ))}

      {/* Câu "loại khỏi lần này" luôn có mặt; máy chủ chỉ trả rỗng khi lượt kiểm tính theo luật xét cũ. */}
      {decision.questions.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="cau-hoi-luat-cu">
          {decision.can_answer ? RUN_RULE_OUTDATED_MESSAGE : RUN_RULE_OUTDATED_FACT}
        </p>
      ) : (
        decision.questions.map((q) => (
          <ReviewSelectionPicker
            key={q.question}
            sessionId={sessionId}
            profileId={item.profile_id}
            question={q}
            basedOn={basedOn}
            canAnswer={decision.can_answer}
            busy={busy}
            draft={answers[q.question] ?? null}
            onDraftChange={(draft) => onAnswerChange(q.question, draft)}
          />
        ))
      )}

      {decision.can_adjust || decision.adjustment.current !== null ? (
        <MemberAdjustmentSection
          sessionId={sessionId}
          profileId={item.profile_id}
          adjustment={decision.adjustment}
          choiceOrder={choiceOrder}
          canAdjust={decision.can_adjust}
          basedOn={basedOn}
          busy={busy}
          draft={adjustmentDraft}
          onDraftChange={onAdjustmentChange}
        />
      ) : null}
    </section>
  )
}
