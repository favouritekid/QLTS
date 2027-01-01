/**
 * S2 — MỘT câu hỏi của Ban thư ký: chỉ hiện thứ máy chủ trả, bản soạn do màn cha giữ, nút khoá khi đang tải lại. Thân gửi, lỗi và nút tắt
 * còn được khoá ở `MemberDecisionSection.test.tsx` (dựng qua đúng trang). Dữ liệu giả.
 */
import { useState } from "react"
import { describe, expect, it } from "vitest"
import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithClient } from "@/components/document-review/test-helpers"
import { STALE_RULE_OUTDATED_BADGE, staleBadges } from "@/lib/review-selections/messages"
import { questionGia } from "@/test/mocks/review-sessions-data"
import { memberQuestionSchema } from "@/lib/zod/review-decision"

import { ReviewSelectionPicker, type AnswerDraft } from "./ReviewSelectionPicker"

const LUA_CHON = {
  id: 55,
  session_id: 7,
  profile_id: 4102,
  question: "seat",
  kind: "admit_over_major_quota",
  choice_id: 102,
  based_on_run_id: 9,
  based_on_row_hash: "2".repeat(64),
  decided_by_user_id: 3,
  decided_by_username: "thuky01",
  decided_by_full_name: "Thư Ký Một",
  decided_at: "2026-11-22T02:00:00Z",
  note: null,
  supersedes_id: null,
  is_stale: false,
  stale_reasons: [],
}

const MOC = { runId: 9, rowHash: "2".repeat(64), lastSelectionId: 55 }
type BanDau = Omit<AnswerDraft, "anchor">

function Khung({ over, busy = false, initial = null }: { over?: Record<string, unknown>; busy?: boolean; initial?: BanDau | null }) {
  const [draft, setDraft] = useState<AnswerDraft | null>(initial === null ? null : { ...initial, anchor: MOC })
  return (
    <ReviewSelectionPicker
      sessionId={7}
      draftId="102:seat"
      profileId={4102}
      question={memberQuestionSchema.parse(questionGia(over))}
      basedOn={MOC}
      error={null}
      onErrorChange={() => undefined}
      onSaved={() => undefined}
      read={{ isFetching: false, isError: false, dataUpdatedAt: 0 }}
      onReload={() => undefined}
      canAnswer
      busy={busy}
      draft={draft}
      onDraftChange={setDraft}
    />
  )
}

describe("ReviewSelectionPicker", () => {
  it("tiêu đề là câu của máy chủ; câu trả lời trước có ghi chú", () => {
    renderWithClient(<Khung over={{ in_advance: true }} />)
    expect(screen.getByText("Có nhận em này vào chỗ còn lại không?")).toBeInTheDocument()
    expect(screen.getByText("Trả lời trước, phòng khi Admin cho vào.")).toBeInTheDocument()
  })

  it("câu không bắt buộc, hoặc đã trả lời còn mới ⇒ không 'Cần trả lời'", () => {
    renderWithClient(<Khung over={{ answer: LUA_CHON }} />)
    expect(screen.queryByText("Cần trả lời")).toBeNull()
    expect(screen.getByRole("button", { name: "Đổi lựa chọn" })).toBeInTheDocument()
  })

  it("chọn rồi gõ lý do ⇒ giữ cả hai; đang tải lại ⇒ nút ghi khoá", async () => {
    const u = userEvent.setup()
    renderWithClient(<Khung />)
    await u.click(screen.getByLabelText("Cho trúng"))
    await u.type(screen.getByLabelText("Lý do"), "abc")
    expect(screen.getByLabelText("Cho trúng")).toBeChecked()
    expect(screen.getByRole("button", { name: "Ghi lựa chọn" })).toBeEnabled()
  })

  it("busy ⇒ nút ghi khoá dù đã chọn", () => {
    renderWithClient(<Khung busy initial={{ kind: "admit_over_major_quota", note: "" }} />)
    expect(screen.getByRole("button", { name: "Ghi lựa chọn" })).toBeDisabled()
  })

  it.each([
    ["không còn", "keep_despite_inactive" as const, undefined],
    ["đang tắt", "admit_over_major_quota" as const, false],
  ])("lựa chọn trong bản soạn %s ⇒ coi như chưa chọn, lý do đã gõ giữ nguyên", (_ten, kind, enabled) => {
    const options =
      enabled === false
        ? [{ kind: "admit_over_major_quota", label: "Cho trúng", note_required: false, enabled, blocked_text: "<vì sao>" }]
        : undefined
    renderWithClient(<Khung over={options ? { options } : undefined} initial={{ kind, note: "<đã gõ>" }} />)
    for (const r of screen.getAllByRole("radio")) expect(r).not.toBeChecked()
    expect(screen.getByRole("button", { name: "Ghi lựa chọn" })).toBeDisabled()
    expect(screen.getByLabelText("Lý do")).toHaveValue("<đã gõ>")
  })

  it("nhãn 'đã cũ' hiện trên màn là đúng câu (khớp trọn phần tử)", () => {
    renderWithClient(<Khung over={{ answer: { ...LUA_CHON, is_stale: true, stale_reasons: ["rule_outdated"] } }} />)
    expect(screen.getByText(STALE_RULE_OUTDATED_BADGE)).toBeInTheDocument()
  })
})

// R45 (owner duyệt NGUYÊN VĂN 28-11): câu nhãn "luật xét cũ". `toHaveTextContent(chuỗi)` chỉ kiểm CHỨA ⇒ một chữ / dấu thừa ở đầu
// hoặc cuối câu vẫn xanh; hai ca dưới khớp TOÀN chuỗi (`toBe` / `toEqual` / `getByText` khớp trọn phần tử), nên lệch một ký tự là đỏ.
const CAU_LUAT_CU_DA_DUYET = "Đã cũ — lần chọn này dựa trên kết quả tính theo luật xét cũ"

describe("R45: câu nhãn 'luật xét cũ' đúng nguyên văn owner duyệt", () => {
  it("hằng số + staleBadges trả ĐÚNG câu (em dash U+2014, NFC), không thêm bớt ký tự", () => {
    expect(CAU_LUAT_CU_DA_DUYET.includes("—")).toBe(true)
    expect(CAU_LUAT_CU_DA_DUYET.normalize("NFC")).toBe(CAU_LUAT_CU_DA_DUYET)
    expect(STALE_RULE_OUTDATED_BADGE).toBe(CAU_LUAT_CU_DA_DUYET)
    expect(staleBadges({ is_stale: true, stale_reasons: ["rule_outdated"] })).toEqual([CAU_LUAT_CU_DA_DUYET])
    expect(staleBadges({ is_stale: true, stale_reasons: ["session_cancelled"] })).toEqual(["Đã cũ — lần xét đã huỷ"])
    expect(staleBadges({ is_stale: true, stale_reasons: ["row_changed", "rule_outdated"] })).toEqual([
      "Đã cũ — kết quả của hồ sơ đã đổi sau lần chọn này",
      CAU_LUAT_CU_DA_DUYET,
    ])
  })
})

describe("staleBadges (R40 / Y4)", () => {
  it("máy chủ báo cũ mà không kèm lý do đọc được ⇒ nhãn chung; không cũ ⇒ rỗng (kể cả có lý do lạc)", () => {
    expect(staleBadges({ is_stale: true, stale_reasons: [] })).toEqual([
      "Đã cũ — kết quả của hồ sơ đã đổi sau lần chọn này",
    ])
    expect(staleBadges({ is_stale: true, stale_reasons: ["constructor"] })).toEqual([
      "Đã cũ — kết quả của hồ sơ đã đổi sau lần chọn này",
    ])
    expect(staleBadges({ is_stale: false, stale_reasons: ["rule_outdated"] })).toEqual([])
  })
})
