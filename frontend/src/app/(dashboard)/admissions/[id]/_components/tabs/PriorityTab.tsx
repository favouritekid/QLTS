"use client"

/**
 * Priority Tab (Q9 #07 Phase E.4 workbench compose — PR-3).
 *
 * Officer-driven workbench layout per spec V3 Section II. Replaces pre-E.4
 * 2-col KvDecisionPanel + UtPolicyPanel + PrioritySnapshotCard với 1-cột
 * linear flow:
 *
 *   ┌────────────────────────────────────────────────────────────┐
 *   │ PriorityHeaderBanner — 1-dòng "Tạm tính KV + UT = +1,75đ" │
 *   │ § 1. PriorityInputsSection — cultural + vocational + comm. │
 *   │ § 2. EngineResultCard — 5 KV states + law citation         │
 *   │ § 3. UtEvidenceCards — verify + reject + untick + warning  │
 *   │ § 4. PrioritySummaryPanel — tổng + audit + law disclosure  │
 *   └────────────────────────────────────────────────────────────┘
 *
 * Global [Lưu thay đổi] / [Tiếp tục →] buttons render via parent
 * AdmissionActions (per PR-3 adjustment #5, no duplicate action bar).
 *
 * Override dialog state lives here (not in EngineResultCard) cho version
 * guard + currentKv ownership.
 */
import { useState } from "react"
import { UseFormReturn, useWatch } from "react-hook-form"

import { usePreviewPriorityKv } from "@/lib/hooks/use-preview-priority-kv"
import type { PreviewPriorityKvRequest } from "@/lib/api/priority-kv"
import type {
  AdmissionProfileResponse,
  AdmissionProfileUpdateInput,
} from "@/lib/zod/admissions"

import { ApplicableCircularCard } from "../priority/ApplicableCircularCard"
import { EngineResultCard } from "../priority/EngineResultCard"
import type { PreviewGap } from "../priority/engineDisplay"
import { PriorityHeaderBanner } from "../priority/PriorityHeaderBanner"
import { PriorityInputsSection } from "../priority/PriorityInputsSection"
import { PrioritySummaryPanel } from "../priority/PrioritySummaryPanel"
import { UtEvidenceCards } from "../priority/UtEvidenceCards"
import { PriorityOverrideDialog } from "../PriorityOverrideDialog"

interface PriorityTabProps {
  form: UseFormReturn<AdmissionProfileUpdateInput>
  profile: AdmissionProfileResponse
  isEditable: boolean
  /**
   * Adjustment #3 (PR-3 audit cycle): parent (AdmissionDetailClient) wires
   * setCurrentStep(6) callback. UtEvidenceCards "Mở tab Giấy tờ để upload"
   * navigation invokes this. Required prop — no default to surface gaps.
   */
  onNavigateToDocuments: () => void
  /**
   * Commit 3 — officer hard-deny CTA navigation. Parent wires
   * setCurrentStep(3). EngineResultCard "Sửa dữ liệu nguồn" link invokes
   * khi officer không có override permission ở ambiguous state.
   */
  onNavigateToAcademic?: () => void
}

export function PriorityTab({
  form,
  profile,
  isEditable,
  onNavigateToDocuments,
  onNavigateToAcademic,
}: PriorityTabProps) {
  const [overrideDialogOpen, setOverrideDialogOpen] = useState(false)
  // P0-1 fix 2026-05-22 — KHÔNG check user.role string ở FE (vi phạm Thin
  // Client RULE 2 frontend/CLAUDE.md). Đọc mode flag từ BE-aggregated
  // `profile.override_priority_kv_mode` (server-derived qua Casbin policy +
  // status whitelist). Drift-free khi role/policy thay đổi.
  const overrideMode = profile.override_priority_kv_mode ?? "none"

  // Form watches drive live preview query. Same fields as Phase E.3 PriorityTab.
  // Phase E.4 Finding 2 fix: KHÔNG watch + KHÔNG gửi `area_resolution_basis` vì
  // engine giờ tự suy ra basis từ cultural + vocational + permanent_commune_code
  // (yêu cầu nghiệp vụ #3 + #6). Field area_resolution_basis legacy có thể
  // còn `manual_override` (đặt qua PriorityOverrideDialog OUTPUT bypass) hoặc
  // `permanent_address_special` (legacy stale từ commit trước radio bị xoá);
  // truyền nó vào preview = ép engine đi nhánh cũ → engine fail-closed sai.
  // `useWatch`, KHÔNG `form.watch()`: bản dựng production giữ giá trị cũ (xem AcademicHistoryTab) ⇒ đổi
  // trình độ hay tick đối tượng mà phần tính thử và thẻ minh chứng đứng yên tới khi lưu.
  const cultural = useWatch({ control: form.control, name: "cultural_education_level" })
  const vocational = useWatch({ control: form.control, name: "vocational_qualification" })
  const communeCode = useWatch({ control: form.control, name: "permanent_commune_code" })
  const academicHistory = useWatch({ control: form.control, name: "academic_history" })
  const utCodes = useWatch({ control: form.control, name: "priority_object_codes" })

  // Live preview (debounced 500ms internally). P1 fix (PR-3 Step D audit):
  // gate enabled by status==='draft' — preview is a DRAFT-only feature.
  // Post-submit profiles → snapshot is frozen contract authoritative;
  // preview query không fire để tránh race với snapshot semantics.
  const isDraft = profile.status === "draft"
  // Yêu cầu để trống trình độ nghĩa là "dùng giá trị ĐÃ LƯU" ⇒ ô trống thì chỉ hỏi được khi bản đã lưu cũng trống. Lúc ấy
  // vẫn phải hỏi: ngành sơ cấp không đòi trình độ, khu vực ấn định tay cũng không.
  const canPreview = isDraft && (!!cultural || !profile.cultural_education_level)
  const { data: previewData, isError: previewFailed, isRefreshing } = usePreviewPriorityKv(
    profile.id,
    {
      cultural_education_level: cultural ?? null,
      // Ô đang trống thì gửi chuỗi rỗng. Gửi null là máy chủ lấy giá trị ĐÃ LƯU: xoá xã trên form mà ba thẻ vẫn hiện
      // khu vực và điểm của xã cũ.
      vocational_qualification: vocational ?? "",
      // area_resolution_basis intentionally omitted (null) — auto-basis ở BE
      area_resolution_basis: null,
      permanent_commune_code: communeCode ?? "",
      academic_history:
        (academicHistory as PreviewPriorityKvRequest["academic_history"]) ?? null,
      priority_object_codes: utCodes ?? null,
    },
    canPreview,
  )

  // Không hỏi được thì kết quả còn trong bộ nhớ đệm không phải của lựa chọn đang có.
  const preview = canPreview ? (previewData ?? null) : null

  // Hồ sơ nháp: các thẻ xét trình độ ĐANG CHỌN, không phải giá trị đã lưu. Không thì hồ sơ chưa lưu trình độ vẫn báo
  // "Thiếu thông tin trình độ" dù máy chủ đã tính ra khu vực. Khu vực trong ảnh chụp là của dữ liệu trước khi hồ sơ về
  // nháp nên cũng bỏ; chỉ giữ nhóm đối tượng đã duyệt, thứ không phụ thuộc trình độ, trường hay xã.
  const shownProfile = isDraft
    ? {
        ...profile,
        cultural_education_level: cultural ?? null,
        priority_resolution_snapshot: { ut_verified_bucket: profile.priority_resolution_snapshot?.ut_verified_bucket },
      }
    : profile
  // Hỏi được mà chưa có kết quả cho đúng dữ liệu đang chọn ⇒ ba thẻ nói thẳng là chưa có.
  const previewGap: PreviewGap | null = !canPreview || preview ? null : previewFailed ? "unavailable" : "calculating"

  const canOverride = Boolean(profile.permissions?.override_priority_kv)
  const canVerify = Boolean(profile.permissions?.verify_priority_object)

  const handleCodesChange = (newCodes: string[]) => {
    form.setValue("priority_object_codes", newCodes, {
      shouldDirty: true,
      shouldValidate: true,
    })
  }

  // Hộp ấn định tay khoá nút khi khu vực chọn trùng khu vực đang có. Hồ sơ nháp: khu vực đang có là kết quả tính thử.
  const currentKv = (isDraft ? preview?.kv_resolved : profile.priority_resolution_snapshot?.kv_resolved) ?? null

  return (
    // `data-refreshing`: ba thẻ kết quả tự làm mờ, giữ nguyên chiều cao để các ô bên dưới không nhảy.
    <div className="group/priority space-y-4" data-testid="priority-tab-workbench" data-refreshing={isRefreshing}>
      {/* Compact header — 1-dòng "Tạm tính KV + UT = +X,XXđ" with state badge */}
      <PriorityHeaderBanner profile={shownProfile} preview={preview} previewGap={previewGap} />

      {/* V3 — thông tư áp dụng + nguồn + ngày nộp đầu + cảnh báo danh mục KV tạm */}
      <ApplicableCircularCard profile={profile} />

      {/* § 1 Inputs — cultural + vocational + special-case + commune */}
      <PriorityInputsSection form={form} isEditable={isEditable} />

      {/* § 2 Engine result — 5 KV states + law citation + override disclosure */}
      <EngineResultCard
        profile={shownProfile}
        preview={preview}
        previewGap={previewGap}
        canOverride={canOverride}
        onOpenOverride={() => setOverrideDialogOpen(true)}
        onNavigateToAcademic={onNavigateToAcademic}
      />

      {/* § 3 UT evidence — verify/reject/untick per code + missing warning.
          formCodes (RHF watch) ưu tiên hơn profile snapshot để tick thêm
          UT thấy ngay, không chờ save+refetch. */}
      <UtEvidenceCards
        profile={profile}
        canVerify={canVerify}
        isEditable={isEditable}
        onNavigateToDocuments={onNavigateToDocuments}
        onCodesChange={handleCodesChange}
        formCodes={utCodes}
      />

      {/* § 4 Summary — tổng + audit disclosure + law disclosure (no actions) */}
      <PrioritySummaryPanel profile={shownProfile} preview={preview} previewGap={previewGap} />

      {/* Override dialog — version guard + currentKv state lives here */}
      <PriorityOverrideDialog
        open={overrideDialogOpen}
        onOpenChange={setOverrideDialogOpen}
        profileId={profile.id}
        profileVersion={profile.version ?? 0}
        profileStatus={profile.status}
        currentKv={currentKv}
        mode={overrideMode === "none" ? "officer" : overrideMode}
      />
    </div>
  )
}
