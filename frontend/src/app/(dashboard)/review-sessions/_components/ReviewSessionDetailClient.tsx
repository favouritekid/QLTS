"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useState } from "react"
import { AlertTriangle, Loader2, RefreshCw } from "lucide-react"

import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { NavGatedLink } from "@/components/common/NavGatedLink"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useReviewRunTracker } from "@/lib/hooks/use-review-run-tracker"
import { useReloadReviewSession, useReviewSession, useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import type { CapDraft } from "@/lib/review-sessions/cap-draft"
import { newDraftId } from "@/lib/review-sessions/draft-id"
import { newFloorDraft, type FloorDraft } from "@/lib/review-sessions/floor-draft"
import { RUN_RULE_OUTDATED_FACT, RUN_RULE_OUTDATED_MESSAGE } from "@/lib/review-selections/messages"
import {
  CANCELLED_FLOORS_NOTE,
  CONFIG_CHANGED_BANNER,
  CONFIG_CHANGED_FACT,
  LOCKED_BANNER,
  NO_DONE_RUN,
  RELOADING,
  REVIEW_DRAFT_NOTE,
  SESSION_ACTION_LABEL,
  canStartRun,
  configChangedNotice,
  describeReviewSessionError,
  knownSessionActions,
  latestDoneRunLink,
  lockedByText,
  quotaTableDraftBanner,
  quotaTableHref,
  quotaTableLinkLabel,
  quotaTableStatusLabel,
  sessionStatusLabel,
  unlockedByText,
  userRef,
  type ReviewErrorKind,
  type SessionAction,
} from "@/lib/review-sessions/messages"
import {
  OLD_DECISION_NONE,
  SCOPE_LABEL,
  detachedWriteErrorMessage,
  oldDecisionLabel,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import { isBusyPhase } from "@/lib/review-sessions/run-tracking"
import { REVIEW_SESSIONS_ROUTE, reviewRunHref } from "@/lib/review-sessions/url"

import { CancelReviewSessionDialog, type CancelDraft } from "./CancelReviewSessionDialog"
import { ClosedDraftError } from "./ClosedDraftError"
import { LatestRunSummary } from "./LatestRunSummary"
import { MemberDetailSheet, memberDraftErrors, type MemberDraft } from "./MemberDetailSheet"
import { EMPTY_MEMBER_FILTERS, MemberListSection, type MemberFilters } from "./MemberListSection"
import { MemberPasteDialog, newPasteDraft, type PasteDraft } from "./MemberPasteDialog"
import { OldDecisionDialog, newOldDecisionDraft, type OldDecisionDraft } from "./OldDecisionDialog"
import type { MarkDraft } from "./RemovedMembersBlock"
import { ReviewErrorAlert } from "./ReviewErrorAlert"
import { ReviewFloorsSection } from "./ReviewFloorsSection"
import { ReviewRunTrackerBand } from "./ReviewRunTrackerBand"
import { ReviewRunsSection } from "./ReviewRunsSection"
import { ReviewSessionCapsSection } from "./ReviewSessionCapsSection"
import { ReviewSessionOutcomeSection } from "./ReviewSessionOutcomeSection"

/** Máy chủ từ chối cho xem lần xét, không phải trục trặc lúc tải. */
const ACCESS_LOST: ReadonlySet<ReviewErrorKind> = new Set(["unauthorized", "forbidden", "not_found"])

function Banner({ testId, children }: { testId: string; children: string }) {
  return (
    <Alert data-testid={testId}>
      <AlertTriangle className="h-4 w-4" />
      <AlertDescription>{children}</AlertDescription>
    </Alert>
  )
}

/**
 * M2 — chi tiết lần xét (E3, `no-store`; query `staleTime` / `gcTime` 0 — đính chính 2 §1). Lấy lại khi vào trang, sau MỌI thao
 * tác ghi (hook lo, bất kể kết quả) và khi bấm "Tải lại". Tải lỗi (kể cả 429) ⇒ hiện LỖI, không vẽ dữ liệu cũ.
 *
 * Thanh nút CHỈ theo `available_actions` của máy chủ (`[]` ⇒ không nút; giá trị lạ bỏ qua) — không theo `status`, không theo vai.
 * Trong lúc E3 đang tải lại, nút ghi bị khoá để thao tác kế luôn dùng `version` mới nhất. F1 làm "Huỷ lần xét" (M7); F2 mở "Sửa
 * điểm sàn" (M3 — soạn theo E10, lưu qua E4); F3 mở "Kiểm hồ sơ" (M4 — E6 rồi theo dõi lượt qua E7 / E8, `useReviewRunTracker`) và
 * danh sách lượt kiểm (E7, chỉ tải khi mở). Băng cảnh báo hiện NGUYÊN cờ máy chủ, không suy.
 *
 * F3 — việc theo dõi lượt kiểm (pha + hẹn hỏi lại) cũng nằm Ở ĐÂY, TRƯỚC mọi nhánh dữ liệu / lỗi (khuôn F01-4): E6 xong ⇒ E3 tải
 * lại; nếu E3 lỗi (vd 429) thì nhánh lỗi vẫn vẽ băng theo dõi và việc theo dõi KHÔNG dừng. Lượt của lần bấm này `done` ⇒ mở M5.
 *
 * Rà F01-4 (CHẶN): MỌI bản soạn (`null` = đang đóng) cùng câu từ chối gần nhất của nó nằm Ở ĐÂY — TRƯỚC mọi nhánh dữ liệu / lỗi — nên
 * sống qua lúc E3 tải lại lỗi (nhánh lỗi tháo hộp, ô soạn). Tải lại thành công ⇒ hộp hiện lại (nếu máy chủ còn cho thao tác) với NGUYÊN
 * chữ đã gõ và câu từ chối. MỘT nguồn: hộp không giữ bản sao. Trang dựng thành phần này với `key` = id lần xét ⇒ bản soạn không mang
 * sang lần xét khác.
 *  - Hộp hay ô soạn không được vẽ (trang tải lỗi, máy chủ thôi cho thao tác) ⇒ câu từ chối hiện ngay trên trang, không để mất im lặng.
 *  - Còn lệnh ghi đang gửi ⇒ khoá mọi nút ghi và nút mở bản soạn mới của lần xét (`useReviewWritesPending`).
 *
 * S1 — lần xét `scope_kind = "list"` thêm bảng kiểm theo danh sách (`MemberListSection`), khung chi tiết, "Dán danh sách", "Sửa Quyết
 * định cũ"; `year` giữ nguyên màn cũ. Đóng hộp dán ⇒ xoá danh sách (số CCCD chỉ ở bộ nhớ). `can_view_runs = false` ⇒ không liên kết
 * kết quả lượt, không danh sách lượt (E7).
 */
export function ReviewSessionDetailClient({ sessionId }: { sessionId: number }) {
  const q = useReviewSession(sessionId)
  const reload = useReloadReviewSession(sessionId)
  const pending = useReviewWritesPending(sessionId)
  const [cancelDraft, setCancelDraft] = useState<CancelDraft | null>(null)
  const [floorDraft, setFloorDraft] = useState<FloorDraft | null>(null)
  const [capDraft, setCapDraft] = useState<CapDraft | null>(null)
  const [markDraft, setMarkDraft] = useState<MarkDraft | null>(null)
  const [pasteDraft, setPasteDraft] = useState<PasteDraft | null>(null)
  const [decisionDraft, setDecisionDraft] = useState<OldDecisionDraft | null>(null)
  const [memberFilters, setMemberFilters] = useState<MemberFilters>(EMPTY_MEMBER_FILTERS)
  const [openMemberId, setOpenMemberId] = useState<number | null>(null)
  const [memberDraft, setMemberDraft] = useState<MemberDraft | null>(null)

  // Máy chủ thôi cho thao tác (vd lần xét vừa bị huỷ) ⇒ hộp biến mất, bản soạn bỏ đi; lệnh của nó còn đang gửi hoặc còn câu từ chối thì giữ.
  const disallowed = (action: SessionAction): boolean => q.data !== undefined && !q.data.available_actions.includes(action)
  const withdrawn = (draft: { draftId: number } | null, action: SessionAction): boolean =>
    draft !== null && disallowed(action) && !pending.includes(draft.draftId)
  if (withdrawn(cancelDraft, "cancel") && (!cancelDraft?.error || q.data?.status === "cancelled")) setCancelDraft(null)
  if (withdrawn(floorDraft, "edit_floors") && !floorDraft?.writeError) setFloorDraft(null)
  if (withdrawn(decisionDraft, "edit_old_decision") && !decisionDraft?.error) setDecisionDraft(null)
  // Danh sách đã dán là số CCCD ⇒ hết quyền thêm em, kể cả khi trang bị từ chối đọc, thì xoá ngay, không chờ lệnh thêm em đang gửi (lệnh ấy
  // chỉ mang id hồ sơ); phần còn lại giữ như trên. Trang tải lỗi vì lý do khác (mạng, 429, 5xx) ⇒ còn quyền ⇒ còn danh sách.
  const accessLost = q.isError && ACCESS_LOST.has(describeReviewSessionError(q.error, "read").kind)
  if (pasteDraft !== null && (accessLost || disallowed("edit_members"))) {
    if (pasteDraft.error === null && !pending.includes(pasteDraft.draftId)) setPasteDraft(null)
    else if (pasteDraft.text !== "") setPasteDraft({ ...pasteDraft, text: "" })
  }
  const allows = (action: SessionAction) => q.data?.available_actions.includes(action) === true
  // `can_view_runs` và `GET …/caps` cùng một cổng ở máy chủ ⇒ người khác không gọi.
  const showCaps = q.data?.scope_kind === "list" && q.data.can_view_runs
  /** `drawn` = hộp hoặc ô soạn đang được vẽ, tự nó hiện câu từ chối */
  const refusals: { testId: string; drawn: boolean; error: WriteError | null | undefined; close: () => void }[] = [
    { testId: "huy-loi", drawn: allows("cancel"), error: cancelDraft?.error, close: () => setCancelDraft(null) },
    { testId: "san-loi", drawn: allows("edit_floors"), error: floorDraft?.writeError, close: () => setFloorDraft(null) },
    { testId: "dan-loi", drawn: allows("edit_members"), error: pasteDraft?.error, close: () => setPasteDraft(null) },
    { testId: "qd-loi", drawn: allows("edit_old_decision"), error: decisionDraft?.error, close: () => setDecisionDraft(null) },
    { testId: "so-em-loi", drawn: showCaps, error: capDraft?.writeError, close: () => setCapDraft(null) },
    { testId: "dau-loi", drawn: showCaps, error: markDraft?.error, close: () => setMarkDraft(null) },
  ]
  const router = useRouter()
  // `year`: kiểm xong ⇒ mở trang lượt (như trước S1). `list`: ở lại — bảng danh sách tải lại tại chỗ (phác thảo owner), băng "đã
  // xong" vẫn có liên kết sang trang lượt.
  const stayOnDone = q.data?.scope_kind === "list"
  const tracker = useReviewRunTracker(sessionId, (runId) => {
    if (!stayOnDone) router.push(reviewRunHref(sessionId, runId))
  })
  const busy = q.isFetching
  // Lệnh ghi trước chưa xong ⇒ chưa có `version` mới cho lệnh sau.
  const locked = busy || pending.length > 0
  // Nút chạy kiểm khoá tạm: như trên, hoặc đang gửi / theo dõi lượt (không bấm lại — HĐ4 E6).
  const runLocked = locked || isBusyPhase(tracker.phase)
  // Bấm được nút chạy kiểm NGAY LÚC NÀY — MỘT chỗ cho nút, băng theo dõi và hai băng "đã cũ": không câu nào bảo bấm một nút đang khoá.
  const canPressRun = !q.isError && !runLocked && canStartRun(q.data)
  const runLabel = stayOnDone && q.data?.latest_run !== null ? "Kiểm lại" : SESSION_ACTION_LABEL.run_evaluate
  const trackerBand = (
    <ReviewRunTrackerBand
      sessionId={sessionId}
      phase={tracker.phase}
      runButton={canPressRun ? runLabel : null}
      onRetry={tracker.retry}
    />
  )

  if (q.isError) {
    const held: [testId: string, error: WriteError | null | undefined][] = [
      ...refusals.map((r): [string, WriteError | null | undefined] => [r.testId, r.error]),
      ...memberDraftErrors(memberDraft),
    ]
    return (
      <div className="space-y-3">
        <ReviewErrorAlert testId="lan-xet-loi" message={describeReviewSessionError(q.error, "read").message} />
        {held.map(([testId, error]) =>
          error ? (
            <ReviewErrorAlert key={testId} testId={testId} message={detachedWriteErrorMessage(error.view, "failed")} />
          ) : null,
        )}
        {trackerBand}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => void q.refetch()} disabled={q.isFetching} data-testid="lan-xet-tai-lai">
            <RefreshCw className="mr-1 h-4 w-4" />
            Tải lại
          </Button>
          <Button asChild variant="ghost">
            <Link href={REVIEW_SESSIONS_ROUTE} data-testid="ve-danh-sach">
              Về danh sách lần xét
            </Link>
          </Button>
        </div>
      </div>
    )
  }

  if (!q.data) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="lan-xet-dang-tai">
        <Loader2 className="h-4 w-4 animate-spin" /> Đang tải lần xét…
      </p>
    )
  }

  const s = q.data
  const actions = knownSessionActions(s.available_actions)
  const isList = s.scope_kind === "list"
  // Mục 43 — một chỗ quyết (huỷ ⇒ không băng; không có nút "Kiểm hồ sơ" ⇒ câu chỉ nêu sự thật).
  // S1: `list` có lượt `input_outdated` ⇒ băng `notice` của máy chủ (bảng danh sách) nói thay; câu "Điểm sàn hoặc bảng chỉ tiêu đã
  // đổi" sẽ sai khi chỉ thêm / bỏ em.
  const configNotice = s.latest_run?.input_outdated
    ? null
    : configChangedNotice(s, s.latest_run?.config_changed_since_run, runLocked)
  const ruleNotice = configChangedNotice(s, s.latest_run?.rule_outdated, runLocked)
  // Ghi lựa chọn không tăng `version` ⇒ trang có thể chưa biết lần xét vừa có lựa chọn: mở chỗ thêm hoặc bỏ em thì đọc lại E3.
  const refreshSession = () => void q.refetch()

  // Mỗi thao tác một nhánh: thao tác khai thêm mà quên nhánh là lỗi kiểu, không rơi thành nút của thao tác khác.
  const actionButton = (a: SessionAction) => {
    switch (a) {
      case "cancel":
        return (
          <Button
            key={a}
            variant="destructive"
            disabled={locked}
            onClick={() =>
              setCancelDraft({
                draftId: newDraftId(),
                open: true,
                reason: cancelDraft?.reason ?? "",
                baseVersion: s.version,
                error: null,
              })
            }
            data-testid="nut-cancel"
          >
            {SESSION_ACTION_LABEL[a]}
          </Button>
        )
      case "edit_floors":
        return (
          <Button
            key={a}
            variant="outline"
            disabled={locked || floorDraft !== null}
            onClick={() => setFloorDraft(newFloorDraft())}
            data-testid="nut-edit_floors"
          >
            {SESSION_ACTION_LABEL[a]}
          </Button>
        )
      case "edit_members":
        return (
          <Button
            key={a}
            variant="outline"
            disabled={locked}
            onClick={() => {
              setPasteDraft(newPasteDraft())
              refreshSession()
            }}
            data-testid="nut-edit_members"
          >
            {SESSION_ACTION_LABEL[a]}
          </Button>
        )
      case "edit_old_decision":
        return (
          <Button
            key={a}
            variant="outline"
            disabled={locked}
            onClick={() => setDecisionDraft(newOldDecisionDraft(s.old_decision))}
            data-testid="nut-edit_old_decision"
          >
            {SESSION_ACTION_LABEL[a]}
          </Button>
        )
      case "run_evaluate":
        // "Kiểm hồ sơ": gửi `version` của E3 đang xem + mốc `latest_run.id` (tra E7 khi mất kết nối). Khoá theo `canPressRun`.
        // Lượt kết thúc / lỗi ⇒ mở lại; máy chủ là chốt (409 / 503).
        return (
          <Button
            key={a}
            variant="outline"
            disabled={!canPressRun}
            onClick={() => tracker.start(s.version, s.latest_run?.id ?? null)}
            data-testid={`nut-${a}`}
          >
            {runLabel}
          </Button>
        )
      default: {
        const missing: never = a
        return missing
      }
    }
  }

  return (
    <div className="space-y-4">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold" data-testid="lan-xet-tieu-de">
            Lần xét số {s.seq_no} — năm {s.academic_year} — {s.admission_round.round_name}
          </h1>
          <Badge variant="outline" data-testid="lan-xet-trang-thai">
            {sessionStatusLabel(s.status)}
          </Badge>
          {isList ? (
            <Badge variant="outline" data-testid="lan-xet-pham-vi">
              {SCOPE_LABEL[s.scope_kind]}
            </Badge>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
          <span data-testid="lan-xet-bang-chi-tieu">
            Bảng chỉ tiêu năm: {quotaTableStatusLabel(s.quota_table.status)} (phiên bản {s.quota_table.version}) ·{" "}
            <NavGatedLink href={quotaTableHref(s.academic_year)} className="underline" testId="lan-xet-lien-ket-bang-chi-tieu">
              {quotaTableLinkLabel(s.academic_year)}
            </NavGatedLink>
          </span>
          <span data-testid="lan-xet-tao">
            Tạo bởi {userRef(s.created_by_user_id, s.created_by_full_name)} lúc {formatDateTimeVN(s.created_at)}
          </span>
        </div>
        {isList ? (
          <p className="text-sm" data-testid="lan-xet-qd-cu">
            Quyết định cũ: {s.old_decision ? oldDecisionLabel(s.old_decision) : OLD_DECISION_NONE}
          </p>
        ) : null}
        {s.cancelled_at !== null ? (
          <p className="text-sm" data-testid="lan-xet-huy">
            Huỷ bởi {userRef(s.cancelled_by_user_id, s.cancelled_by_full_name)} lúc {formatDateTimeVN(s.cancelled_at)}
            {s.cancel_reason !== null ? ` — Lý do: ${s.cancel_reason}` : null}
          </p>
        ) : null}
        {s.status === "locked" ? (
          <p className="text-sm" data-testid="lan-xet-khoa">
            {lockedByText(userRef(s.locked_by_user_id, s.locked_by_full_name), formatDateTimeVN(s.locked_at))}
          </p>
        ) : null}
        {s.unlocked_at !== null ? (
          <p className="text-sm" data-testid="lan-xet-mo-khoa">
            {unlockedByText(
              userRef(s.unlocked_by_user_id, s.unlocked_by_full_name),
              formatDateTimeVN(s.unlocked_at),
              s.unlock_reason,
            )}
          </p>
        ) : null}
        {s.status === "locked" ? null : <p className="text-sm text-muted-foreground">{REVIEW_DRAFT_NOTE}</p>}
      </header>

      <div className="flex flex-wrap items-center gap-2">
        {actions.length ? (
          <div className="flex flex-wrap gap-2" data-testid="thanh-nut">
            {actions.map(actionButton)}
          </div>
        ) : null}
        <Button variant="ghost" onClick={reload} disabled={busy} data-testid="lan-xet-tai-lai">
          <RefreshCw className="mr-1 h-4 w-4" />
          Tải lại
        </Button>
        {busy ? (
          <span className="text-sm text-muted-foreground" data-testid="lan-xet-dang-tai-lai">
            {RELOADING}
          </span>
        ) : null}
      </div>
      {trackerBand}
      {refusals.map((r) =>
        r.error && !r.drawn ? (
          <ClosedDraftError
            key={r.testId}
            testId={r.testId}
            message={detachedWriteErrorMessage(r.error.view, "loaded")}
            onClose={r.close}
          />
        ) : null,
      )}

      {configNotice ? (
        <Banner testId="bang-cau-hinh-doi">{configNotice === "act" ? CONFIG_CHANGED_BANNER : CONFIG_CHANGED_FACT}</Banner>
      ) : null}
      {/* R20 / R24: lượt mới nhất theo bộ luật cũ (cờ máy chủ `rule_outdated`) — máy chủ từ chối ghi lựa chọn, màn chỉ báo. Đã huỷ ⇒
          không kiểm lại được nữa ⇒ không băng; không có nút chạy ⇒ chỉ nêu sự thật (cùng luật `configChangedNotice`). */}
      {ruleNotice ? (
        <Banner testId="bang-luat-cu">{ruleNotice === "act" ? RUN_RULE_OUTDATED_MESSAGE : RUN_RULE_OUTDATED_FACT}</Banner>
      ) : null}
      {s.quota_table.status === "draft" ? (
        <Banner testId="bang-chi-tieu-nhap">{quotaTableDraftBanner(s.academic_year)}</Banner>
      ) : null}
      {s.status === "cancelled" ? <Banner testId="bang-da-huy">{CANCELLED_FLOORS_NOTE}</Banner> : null}
      {s.status === "locked" ? <Banner testId="bang-da-khoa">{LOCKED_BANNER}</Banner> : null}

      <section className="space-y-2 rounded-md border p-4 text-sm" data-testid="lan-xet-tom-tat">
        <div>
          Số điểm sàn: <span data-testid="lan-xet-so-san">{s.floors.length}</span>
        </div>
        <div className="space-y-1">
          <div className="font-medium">Lượt kiểm gần nhất</div>
          <LatestRunSummary run={s.latest_run} session={s} testId="lan-xet-luot" />
        </div>
        {!s.can_view_runs ? null : s.latest_done_run_id === null ? (
          <p className="text-muted-foreground" data-testid="lan-xet-chua-luot-xong">
            {NO_DONE_RUN}
          </p>
        ) : (
          <Link href={reviewRunHref(s.id, s.latest_done_run_id)} className="underline" data-testid="lan-xet-xem-ket-qua">
            {latestDoneRunLink(s.latest_done_run_id)}
          </Link>
        )}
      </section>

      <ReviewFloorsSection
        sessionId={s.id}
        floors={s.floors}
        canEdit={actions.includes("edit_floors")}
        busy={busy}
        draft={floorDraft}
        onDraftChange={setFloorDraft}
      />

      {showCaps ? (
        <ReviewSessionCapsSection
          sessionId={s.id}
          busy={busy}
          draft={capDraft}
          onDraftChange={setCapDraft}
          markDraft={markDraft}
          onMarkDraftChange={setMarkDraft}
        />
      ) : null}

      {s.can_view_runs ? <ReviewRunsSection sessionId={s.id} session={s} /> : null}

      {isList ? (
        <>
          {s.status === "cancelled" ? null : <ReviewSessionOutcomeSection sessionId={s.id} canRecheck={canPressRun} />}
          <MemberListSection
            sessionId={s.id}
            filters={memberFilters}
            onFiltersChange={setMemberFilters}
            canAdd={actions.includes("edit_members")}
            busy={locked}
            onOpenMember={(memberId) => {
              setMemberDraft(null)
              setOpenMemberId(memberId)
            }}
          />
          <MemberDetailSheet
            sessionId={s.id}
            memberId={openMemberId}
            version={s.version}
            hasSelections={s.has_selections}
            sessionReadAt={q.dataUpdatedAt}
            onReloadSession={reload}
            onRefreshSession={refreshSession}
            canRecheck={canPressRun}
            busy={busy}
            draft={memberDraft}
            onDraftChange={setMemberDraft}
            onClose={() => setOpenMemberId(null)}
          />
          <MemberPasteDialog
            sessionId={s.id}
            busy={busy}
            hasSelections={s.has_selections}
            draft={actions.includes("edit_members") ? pasteDraft : null}
            onDraftChange={setPasteDraft}
          />
          <OldDecisionDialog
            sessionId={s.id}
            current={s.old_decision}
            busy={busy}
            sessionReadAt={q.dataUpdatedAt}
            onReloadSession={reload}
            draft={actions.includes("edit_old_decision") ? decisionDraft : null}
            onDraftChange={setDecisionDraft}
          />
        </>
      ) : null}

      <CancelReviewSessionDialog
        sessionId={s.id}
        version={s.version}
        seqNo={s.seq_no}
        academicYear={s.academic_year}
        busy={busy}
        draft={actions.includes("cancel") ? cancelDraft : null}
        onDraftChange={setCancelDraft}
      />
    </div>
  )
}
