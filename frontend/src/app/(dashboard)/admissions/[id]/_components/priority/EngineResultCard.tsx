/**
 * Q9 #07 Phase E.4 — § 2 Khu vực ưu tiên (KV) card with 5 states.
 *
 * Officer-friendly UX refactor: keeps the engine result + reason on
 * the main surface, but pushes the law citation and admin-override
 * affordance into disclosures so the main flow stays focused on
 * "what KV applies right now" instead of legal references.
 *
 * 5 states (per spec Section II wireframe):
 *
 *   🟢 happy        — engine OK, KV resolved
 *   🟠 ambiguous    — requires_manual_override; primary CTA "Chọn KV thủ công"
 *   ⚠ missing      — cultural/vocational chưa fill; redirect to §1
 *   🔒 frozen       — post-submit, read-only; show frozen snapshot
 *   🔧 override     — manual_override_reason non-null; show overrider + reason
 *
 * Thêm hai trạng thái `previewGap` do PriorityTab truyền (hồ sơ nháp chưa có kết quả tính thử).
 *
 * Override CTA via disclosure (collapsed default for happy/frozen;
 * expanded primary for ambiguous). Dialog state lifted to caller
 * (PriorityTab) — this component dispatches `onOpenOverride` callback.
 */
"use client"

import { ChevronDown, FileText, ShieldAlert, ShieldCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible"
import { localizeReason } from "@/components/admissions/kv-labels"
import type { PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"
import {
  hasEffectiveManualOverride,
  isEducationLevelMissing,
  PREVIEW_GAP_TEXT,
  type PreviewGap,
  previewOverrideVerdict,
  resolveEngineDisplay,
  resolveManualOverrideInfo,
} from "./engineDisplay"

export type EngineResultState =
  | "happy"
  | "ambiguous"
  | "missing"
  | "frozen"
  | "override"
  | PreviewGap

const STATE_HEADERS: Record<
  EngineResultState,
  { icon: string; title: string; tone: string }
> = {
  happy:     { icon: "🟢", title: "Khu vực ưu tiên (KV)",        tone: "border-emerald-200 bg-emerald-50/40" },
  ambiguous: { icon: "🟠", title: "Cần xác minh thủ công",       tone: "border-orange-300 bg-orange-50/60" },
  missing:   { icon: "⚠", title: "Thiếu thông tin trình độ",    tone: "border-amber-300 bg-amber-50/40" },
  frozen:    { icon: "🔒", title: "Khu vực ưu tiên (đã chốt)",  tone: "border-slate-300 bg-slate-50/60" },
  override:  { icon: "🔧", title: "Cán bộ đã ấn định KV",        tone: "border-purple-300 bg-purple-50/40" },
  calculating: { icon: "⏳", title: PREVIEW_GAP_TEXT.calculating, tone: "border-slate-300 bg-slate-50/60" },
  unavailable: { icon: "⚠", title: PREVIEW_GAP_TEXT.unavailable, tone: "border-amber-300 bg-amber-50/40" },
}

/**
 * Pure derivation — exported for unit tests.
 *
 * Precedence (mirror PriorityHeaderBanner P1 contract):
 *   1. manual_override_reason → "override" (always)
 *   2. status !== draft + snapshot.kv_resolved → "frozen" (snapshot wins post-submit)
 *   3. isEducationLevelMissing → "missing"
 *   4. status === draft AND preview present → derive from PREVIEW only;
 *      KHÔNG fallback snapshot stale khi preview.kv_resolved=null
 *   5. draft + no preview → snapshot-derived (initial load defensive)
 */
export function deriveEngineState(
  profile: Pick<
    AdmissionProfileResponse,
    "status" | "cultural_education_level" | "priority_resolution_snapshot"
  >,
  preview: PreviewPriorityKvResponse | null,
): EngineResultState {
  const snapshot = profile.priority_resolution_snapshot ?? {}
  // E3 (bug P8): bản xem trước của máy chủ nói rõ ấn định còn hiệu lực / bị từ chối ⇒ theo máy chủ; không ⇒ ảnh chụp như cũ.
  if (hasEffectiveManualOverride(profile, preview)) return "override"

  const isPostDraft = profile.status !== "draft"
  if (isPostDraft && snapshot.kv_resolved) return "frozen"

  if (isEducationLevelMissing(profile, preview)) return "missing"

  // Draft + preview present → preview takes precedence (live engine).
  // Critical: don't fallback snapshot when preview says "no KV" — UI must
  // reflect engine's current view, not stale frozen snapshot.
  if (preview) {
    if (preview.requires_manual_override) return "ambiguous"
    if (preview.kv_resolved) return "happy"
    return "ambiguous"
  }

  // No preview (initial load) — snapshot defensive fallback.
  if (snapshot.requires_manual_override) return "ambiguous"
  if (snapshot.kv_resolved) return "happy"
  return "ambiguous"
}

export interface EngineResultCardProps {
  profile: AdmissionProfileResponse
  /** Live preview from /preview-priority-kv (post §1 edit). */
  preview: PreviewPriorityKvResponse | null
  /** Hồ sơ nháp chưa có kết quả cho dữ liệu đang chọn ⇒ thẻ chỉ nói vậy, không đọc ảnh chụp. */
  previewGap?: PreviewGap | null
  /** Officer/admin permission flag — toggles override disclosure. */
  canOverride: boolean
  /** Caller opens dialog (state lifted to PriorityTab). */
  onOpenOverride: () => void
  /**
   * Commit 3 — officer hard-deny CTA. Khi `!canOverride && requires_manual_override`,
   * EngineResultCard render "Sửa dữ liệu nguồn" link để officer chuyển sang
   * tab Học tập (step 3) thay vì silent absence của primary CTA.
   */
  onNavigateToAcademic?: () => void
}

export function EngineResultCard({
  profile,
  preview,
  previewGap,
  canOverride,
  onOpenOverride,
  onNavigateToAcademic,
}: EngineResultCardProps) {
  const state = previewGap ?? deriveEngineState(profile, preview)
  const header = STATE_HEADERS[state]
  const snapshot = profile.priority_resolution_snapshot ?? {}

  // Commit 8 followup — pure helper extract (priority/engineDisplay.ts):
  // gom 4 IIFE precedence logic (kv/lawCitation/reason/areaBonus) thành 1
  // pure function unit-testable độc lập.
  const { kv, lawCitation, reason, areaBonus } = resolveEngineDisplay(profile, preview)
  const overrideInfo = state === "override" ? resolveManualOverrideInfo(profile, preview) : null
  // E3: ấn định tay bị máy chủ từ chối (nháp) ⇒ câu owner đã duyệt 25-11 cho `manual_override_unverified:<mã>` (kv-labels).
  const refusedReason =
    previewOverrideVerdict(profile, preview) === "refused" && preview?.manual_override_refused_reason
      ? localizeReason(`manual_override_unverified:${preview.manual_override_refused_reason}`)
      : null

  return (
    <section
      data-testid="engine-result-card"
      data-state={state}
      className={`space-y-3 rounded-lg border p-4 transition-opacity group-data-[refreshing=true]/priority:opacity-60 ${header.tone}`}
    >
      <div className="flex items-baseline gap-2 text-base font-semibold">
        <span aria-hidden="true">{header.icon}</span>
        <span>{header.title}</span>
      </div>

      {/* Happy / frozen / override → KV + bonus + reason. Law citation
          MOVED into the disclosure below to keep main flow focused. */}
      {(state === "happy" || state === "frozen" || state === "override") && (
        <div className="space-y-2 text-sm">
          {kv ? (
            <p className="flex items-baseline gap-2">
              <span className="font-bold">{kv}</span>
              {typeof areaBonus === "number" && areaBonus > 0 && (
                <span className="tabular-nums">(+{areaBonus.toFixed(2)}đ)</span>
              )}
              {state === "frozen" && snapshot.frozen_at && (
                <span className="ml-2 text-xs opacity-70">
                  · chốt {formatTimestamp(snapshot.frozen_at as string)}
                </span>
              )}
            </p>
          ) : (
            <p className="italic text-muted-foreground">Chưa có KV.</p>
          )}

          {/* Đoàn 3c: mã lý do / căn cứ của máy chủ → câu tiếng Việt (một bảng: kv-labels.ts). */}
          {reason && (
            <p className="text-sm" data-testid="engine-result-reason">
              <span className="font-medium">Lý do:</span> {localizeReason(reason)}
            </p>
          )}

          {overrideInfo && (
            <div
              className="mt-2 rounded-md border border-purple-200 bg-purple-50/60 p-2 text-xs"
              data-testid="engine-result-override-info"
            >
              <p>
                <span className="font-medium">Ấn định bởi:</span>{" "}
                {/* Bản xem trước (nháp, máy chủ công nhận) `manual_override.by_name` → ảnh chụp
                    `manual_override_by_name`; thiếu tên → `#{id}`. */}
                <span data-testid="engine-result-override-by">{overrideInfo.by}</span>
                {overrideInfo.at && (
                  <span className="ml-2 opacity-70" data-testid="engine-result-override-at">
                    · {formatTimestamp(overrideInfo.at)}
                  </span>
                )}
              </p>
              <p className="mt-1">
                <span className="font-medium">Lý do ấn định:</span>{" "}
                <span data-testid="engine-result-override-reason">{overrideInfo.reason}</span>
              </p>
            </div>
          )}
        </div>
      )}

      {/* Ambiguous — primary CTA visible cho người có quyền override.
          Commit 3 — officer hard-deny: nếu không canOverride, render hint
          "Đề nghị quản lý ấn định KV" + secondary link "Sửa dữ liệu nguồn"
          (navigate tới tab Học tập) thay vì silent absence của CTA. */}
      {state === "ambiguous" && (
        <div className="space-y-2 text-sm">
          {refusedReason && (
            <p data-testid="engine-result-override-refused">{refusedReason}</p>
          )}
          {reason && localizeReason(reason) !== refusedReason && (
            <p data-testid="engine-result-reason">
              <span className="font-medium">Lý do:</span> {localizeReason(reason)}
            </p>
          )}
          {canOverride ? (
            <Button
              type="button"
              size="sm"
              onClick={onOpenOverride}
              data-testid="engine-result-ambiguous-cta"
              className="bg-orange-600 hover:bg-orange-700 text-white"
            >
              <ShieldAlert className="h-4 w-4 mr-2" />
              Chọn KV thủ công
            </Button>
          ) : (
            <div
              data-testid="engine-result-officer-deny-cta"
              className="rounded-md border border-orange-200 bg-orange-50/60 p-2 space-y-2"
            >
              <p className="text-sm">
                Bạn không có quyền ấn định KV thủ công. Vui lòng{" "}
                <span className="font-medium">đề nghị quản lý</span> ấn định,
                hoặc bổ sung dữ liệu nguồn để hệ thống tự xác định.
              </p>
              {onNavigateToAcademic && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={onNavigateToAcademic}
                  data-testid="engine-result-officer-navigate-academic"
                >
                  Sửa dữ liệu nguồn (Tab Học tập)
                </Button>
              )}
            </div>
          )}
        </div>
      )}

      {/* Missing — instructional, no primary CTA */}
      {state === "missing" && (
        <p className="text-sm text-muted-foreground">
          Vui lòng khai trình độ văn hóa ở phần trên + lịch sử học THPT ở tab
          “Học tập” để hệ thống xác định KV.
        </p>
      )}

      {state === "unavailable" && (
        <p className="text-sm">
          Máy chủ chưa tính được với dữ liệu đang nhập. Kiểm tra tên trường và năm học ở tab “Học tập”,
          hoặc tải lại trang.
        </p>
      )}

      {/* Căn cứ chi tiết disclosure — collapsed default, expands to show
          the law citation. Kept out of main flow per PR-3 audit P1 UX. */}
      {lawCitation && !previewGap && (
        <Collapsible>
          <CollapsibleTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="engine-result-citation-disclosure"
              className="gap-2 text-muted-foreground hover:text-foreground"
            >
              <FileText className="h-4 w-4" />
              Căn cứ chi tiết
              <ChevronDown className="h-4 w-4" />
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent
            className="pt-2 text-xs text-muted-foreground"
            data-testid="engine-result-citation-content"
          >
            {lawCitation}
          </CollapsibleContent>
        </Collapsible>
      )}

      {/* Override admin affordance — collapsed default cho happy/frozen.
          Wording avoids "dialog" / "override" English jargon.
          `unavailable` vẫn mở: máy chủ xét hồ sơ ĐÃ LƯU, một dòng học tập đang gõ dở không được chặn việc ấn định. */}
      {canOverride &&
        (state === "happy" || state === "frozen" || state === "override" || state === "unavailable") && (
          <Collapsible>
            <CollapsibleTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-testid="engine-result-override-disclosure"
                className="gap-2"
              >
                <ChevronDown className="h-4 w-4" />
                {state === "override"
                  ? "Ấn định lại KV"
                  : "Ấn định KV thủ công"}
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="pt-2">
              <Button
                type="button"
                variant="default"
                size="sm"
                onClick={onOpenOverride}
                data-testid="engine-result-override-trigger"
              >
                <ShieldCheck className="h-4 w-4 mr-2" />
                Mở hộp thoại ấn định KV
              </Button>
            </CollapsibleContent>
          </Collapsible>
        )}
    </section>
  )
}

// =============================================================================
// PURE HELPERS
// =============================================================================
// deriveLawCitationFallback + resolveEngineDisplay extracted vào engineDisplay.ts
// (Commit 8 followup) để unit-test pure tách khỏi component render.

function formatTimestamp(iso: string): string {
  try {
    const d = new Date(iso)
    return d.toLocaleString("vi-VN", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    })
  } catch {
    return iso
  }
}
