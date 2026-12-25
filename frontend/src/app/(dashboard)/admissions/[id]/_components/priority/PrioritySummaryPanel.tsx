/**
 * Q9 #07 Phase E.4 — § 4 Summary panel.
 *
 * Per adjustment #5 (PR-3 audit cycle 2026-05-20): KHÔNG render
 * [Lưu thay đổi] / [Tiếp tục →] buttons — global AdmissionActions already
 * provides these. Panel chỉ hiển thị tóm tắt + audit disclosure.
 *
 * Sections:
 *   - Tổng tạm tính: KV bonus + UT verified bonus + pending notes
 *   - Audit log disclosure (mount existing PriorityAuditTimeline)
 *   - Căn cứ pháp lý disclosure (static — TT 05/2021)
 */
"use client"

import { useState } from "react"
import { ChevronDown, ChevronUp, FileText, History } from "lucide-react"
import { Button } from "@/components/ui/button"
import { PriorityAuditTimeline } from "./PriorityAuditTimeline"
import { getEvidence } from "@/lib/utils/priority-evidence-helpers"
import type { PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"
import { PREVIEW_GAP_TEXT, type PreviewGap } from "./engineDisplay"

export interface PrioritySummaryPanelProps {
  profile: AdmissionProfileResponse
  /** Live preview (post §1 edit) — fallback snapshot if null. */
  preview: PreviewPriorityKvResponse | null
  /** Hồ sơ nháp chưa có kết quả cho dữ liệu đang chọn ⇒ không hiện tổng, không đọc ảnh chụp. */
  previewGap?: PreviewGap | null
}

/** Resolved summary display fields — exported shape cho unit tests. */
export interface SummaryDisplay {
  kv: string | null
  areaBonus: number
  verifiedBucket: { code: string; rate: number } | null
}

/**
 * Pure helper — exported cho regression tests.
 *
 * Precedence (mirror PriorityHeaderBanner P1 contract):
 *   - draft + preview present → preview only; KHÔNG fallback snapshot stale
 *   - post-submit hoặc no preview → snapshot authoritative
 *
 * `verifiedBucket` reads preview.ut_breakdown.applied_code_verified +
 * preview.object_bonus_verified live engine result; fallback snapshot
 * ut_verified_bucket chỉ post-submit hoặc preview unavailable.
 */
export function resolveSummaryDisplay(
  profile: Pick<
    AdmissionProfileResponse,
    "status" | "priority_resolution_snapshot"
  >,
  preview: PreviewPriorityKvResponse | null,
): SummaryDisplay {
  const snapshot = profile.priority_resolution_snapshot ?? {}
  const isPostDraft = profile.status !== "draft"

  // Post-submit: snapshot AUTHORITATIVE (frozen contract); preview ignored.
  // Draft: preview live wins; snapshot defensive fallback when preview null.
  const kv = (() => {
    if (isPostDraft) return snapshot.kv_resolved ?? null
    if (preview) return preview.kv_resolved ?? null
    return snapshot.kv_resolved ?? null
  })()

  const areaBonus = (() => {
    if (isPostDraft) {
      const breakdown = snapshot.breakdown
      if (breakdown && typeof breakdown === "object" && "area_bonus" in breakdown) {
        const v = (breakdown as Record<string, unknown>).area_bonus
        return typeof v === "number" ? v : 0
      }
      return 0
    }
    if (typeof preview?.area_bonus === "number") return preview.area_bonus
    if (!preview) {
      const breakdown = snapshot.breakdown
      if (breakdown && typeof breakdown === "object" && "area_bonus" in breakdown) {
        const v = (breakdown as Record<string, unknown>).area_bonus
        return typeof v === "number" ? v : 0
      }
    }
    return 0
  })()

  const verifiedBucket = (() => {
    if (isPostDraft) {
      const bucket = snapshot.ut_verified_bucket
      if (bucket && typeof bucket === "object") {
        const b = bucket as {
          applied_code?: string | null
          applied_rate?: number | null
        }
        if (b.applied_code && typeof b.applied_rate === "number") {
          return { code: b.applied_code, rate: b.applied_rate }
        }
      }
      return null
    }
    const previewCode = preview?.ut_breakdown?.applied_code_verified ?? null
    const previewRate = preview?.object_bonus_verified
    if (previewCode && typeof previewRate === "number") {
      return { code: previewCode, rate: previewRate }
    }
    if (!preview) {
      const bucket = snapshot.ut_verified_bucket
      if (bucket && typeof bucket === "object") {
        const b = bucket as {
          applied_code?: string | null
          applied_rate?: number | null
        }
        if (b.applied_code && typeof b.applied_rate === "number") {
          return { code: b.applied_code, rate: b.applied_rate }
        }
      }
    }
    return null
  })()

  return { kv: kv ?? null, areaBonus, verifiedBucket }
}

/**
 * Cap resolver — extracted helper P2-3 anchor 2026-05-22.
 *
 * Source-of-truth precedence cho `path_bonus_rule.max_total_bonus`:
 *   - Post-draft (frozen): `snapshot.path_bonus_rule` (immutable sau submit/override)
 *   - Draft (live): `preview.path_bonus_rule` (BE eager-load best-effort)
 *
 * Trước fix Code review 2026-05-22: preview KHÔNG trả `path_bonus_rule`
 * → UX inconsistency (draft hiển thị "+3.50đ" full, sau submit cap còn
 * "+2.50đ"). Phase 3 PR-3C ship preview field denorm → cap consistent
 * giữa draft và frozen.
 */
export interface CapResolution {
  maxTotalBonus: number | null
  isCapped: boolean
  appliedBonus: number
}

export function resolveCap(
  profile: Pick<AdmissionProfileResponse, "status" | "priority_resolution_snapshot">,
  preview: Pick<PreviewPriorityKvResponse, "path_bonus_rule"> | null,
  totalBonus: number,
): CapResolution {
  const isPostDraft = profile.status !== "draft"
  const snapshot = (profile.priority_resolution_snapshot ?? {}) as Record<string, unknown>
  const snapshotRule =
    snapshot.path_bonus_rule && typeof snapshot.path_bonus_rule === "object"
      ? (snapshot.path_bonus_rule as { max_total_bonus?: number | null }).max_total_bonus ?? null
      : null
  const previewRule =
    preview?.path_bonus_rule && typeof preview.path_bonus_rule === "object"
      ? preview.path_bonus_rule.max_total_bonus ?? null
      : null
  const maxTotalBonus = isPostDraft ? snapshotRule : previewRule
  const isCapped = typeof maxTotalBonus === "number" && totalBonus > maxTotalBonus
  const appliedBonus = isCapped ? (maxTotalBonus as number) : totalBonus
  return { maxTotalBonus, isCapped, appliedBonus }
}

export function PrioritySummaryPanel({ profile, preview, previewGap }: PrioritySummaryPanelProps) {
  const [auditOpen, setAuditOpen] = useState(false)
  const [lawOpen, setLawOpen] = useState(false)
  // V3 — căn cứ theo thông tư ÁP DỤNG do backend tính (lưu, hoặc dự kiến cho hồ sơ chưa nộp).
  // Thiếu trường (dữ liệu cũ) ⇒ TT 05, khớp mặc định của zod schema.
  const thongTu = profile.applicable_circular_effective ?? "TT05_2021"

  const { kv, areaBonus, verifiedBucket } = resolveSummaryDisplay(profile, preview)

  const evidence = getEvidence(profile)
  const pendingCodes = (profile.priority_object_codes ?? [])
    .filter((code) => evidence[code]?.status === "pending")

  const totalBonus = (areaBonus ?? 0) + (verifiedBucket?.rate ?? 0)

  const { maxTotalBonus, isCapped, appliedBonus } = resolveCap(
    profile, preview, totalBonus,
  )

  return (
    <section
      data-testid="priority-summary-panel"
      className="space-y-3 rounded-lg border border-border bg-card p-4"
    >
      <h3 className="text-base font-semibold">Tóm tắt điểm ưu tiên</h3>

      {/* Tổng tạm tính */}
      <div
        className="space-y-1 text-sm transition-opacity group-data-[refreshing=true]/priority:opacity-60"
        data-testid="priority-summary-total"
        data-state={previewGap ?? undefined}
      >
        {previewGap ? (
          <p className="italic text-muted-foreground">{PREVIEW_GAP_TEXT[previewGap]}</p>
        ) : (
          <p className="flex items-baseline gap-2">
            <span>Tổng tạm tính:</span>
            {kv && (
              <span>
                {kv}{" "}
                <span className="tabular-nums">
                  +{(areaBonus ?? 0).toFixed(2)}đ
                </span>
              </span>
            )}
            {verifiedBucket && (
              <>
                <span className="opacity-60">+</span>
                <span>
                  UT{verifiedBucket.code}{" "}
                  <span className="tabular-nums">+{verifiedBucket.rate.toFixed(2)}đ</span>
                </span>
              </>
            )}
            <span className="opacity-60">=</span>
            <span className="tabular-nums font-bold" data-testid="priority-summary-amount">
              +{totalBonus.toFixed(2)}đ
            </span>
          </p>
        )}
        {pendingCodes.length > 0 && (
          <p className="text-xs text-muted-foreground" data-testid="priority-summary-pending-note">
            ({pendingCodes.map((c) => `UT${c}`).join(", ")} chờ duyệt → chưa cộng)
          </p>
        )}

        {typeof maxTotalBonus === "number" && (
          <div
            className="flex flex-col gap-1 pt-1 mt-1 border-t border-dashed border-border"
            data-testid="priority-summary-cap"
          >
            <p className="text-xs text-muted-foreground flex items-baseline gap-2">
              <span>Cap tối đa của ngành:</span>
              <span className="tabular-nums">+{maxTotalBonus.toFixed(2)}đ</span>
            </p>
            <p className="flex items-baseline gap-2">
              <span>Áp dụng cuối:</span>
              <span
                className="tabular-nums font-bold"
                data-testid="priority-summary-applied"
              >
                +{appliedBonus.toFixed(2)}đ
              </span>
              {isCapped && (
                <span
                  className="rounded-full bg-warning-100 text-warning-800 text-xs px-2 py-0.5"
                  data-testid="priority-summary-cap-badge"
                >
                  Bị cap
                </span>
              )}
            </p>
          </div>
        )}
      </div>

      {/* Audit log disclosure */}
      <div className="border-t border-border pt-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setAuditOpen(!auditOpen)}
          className="w-full justify-between text-sm"
          data-testid="priority-summary-audit-toggle"
        >
          <span className="flex items-center gap-2">
            <History className="h-4 w-4" />
            Audit log (
            {(profile.priority_audit_log ?? []).length} thao tác)
          </span>
          {auditOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </Button>
        {auditOpen && (
          <div className="mt-2" data-testid="priority-summary-audit-content">
            <PriorityAuditTimeline entries={profile.priority_audit_log ?? []} />
          </div>
        )}
      </div>

      {/* Law citation disclosure */}
      <div className="border-t border-border pt-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setLawOpen(!lawOpen)}
          className="w-full justify-between text-sm"
          data-testid="priority-summary-law-toggle"
        >
          <span className="flex items-center gap-2">
            <FileText className="h-4 w-4" />
            Căn cứ pháp lý
          </span>
          {lawOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </Button>
        {lawOpen && (
          <div
            className="mt-2 space-y-2 rounded-md border border-border bg-muted/40 p-3 text-xs"
            data-testid="priority-summary-law-content"
          >
            {thongTu === "TT76_2026" ? (
              <>
                <p>
                  <strong>Thông tư 76/2026/TT-BGDĐT</strong> — hồ sơ áp dụng thông tư này
                  (theo ngày nộp lần đầu hoặc đặt tay).
                </p>
                <ul className="list-disc space-y-1 pl-5">
                  <li data-testid="can-cu-phan-loai-kv">
                    <strong>Phân loại khu vực, đối tượng ưu tiên:</strong> theo Phụ lục I của
                    Thông tư 76/2026/TT-BGDĐT. Số mục cụ thể chưa được đối chiếu nguyên văn.
                  </li>
                  <li data-testid="can-cu-muc-diem">
                    <strong>Mức điểm cộng:</strong> dùng chung bảng mức hiện hành, theo quyết định
                    của nhà trường — chưa có số văn bản.
                  </li>
                  <li>
                    <strong>Ấn định khu vực thủ công:</strong> thao tác xác nhận nội bộ
                    của nhà trường (bắt buộc lý do, có nhật ký) — không thuộc mục nào
                    của thông tư.
                  </li>
                </ul>
              </>
            ) : (
              <>
                <p>
                  <strong>Thông tư 05/2021/TT-BLĐTBXH</strong> Phụ lục 01 — Các chính
                  sách ưu tiên.
                </p>
                <ul className="list-disc space-y-1 pl-5">
                  <li>
                    <strong>Mục 5.a:</strong> học liên tục và tốt nghiệp ở khu vực nào
                    thì hưởng khu vực đó; chuyển trường thì theo khu vực học lâu hơn;
                    mỗi năm một trường hoặc nửa thời gian mỗi trường thì theo khu vực
                    nơi tốt nghiệp.
                  </li>
                  <li>
                    <strong>Mục 5.b:</strong> các trường hợp hưởng khu vực theo hộ khẩu
                    thường trú (phổ thông dân tộc nội trú, dự bị, lớp tạo nguồn, hộ khẩu
                    trên 18 tháng ở xã khó khăn theo quy định, quân nhân/công an).
                  </li>
                  <li>
                    <strong>Mục 5.c:</strong> danh sách khu vực KV1, KV2-NT, KV2, KV3.
                  </li>
                  <li>
                    <strong>Mục 6:</strong> khung điểm ưu tiên — chênh lệch 1,0 điểm giữa
                    hai nhóm đối tượng kế tiếp, 0,25 điểm giữa hai khu vực kế tiếp (thang
                    điểm 10).
                  </li>
                  <li>
                    <strong>Ấn định khu vực thủ công:</strong> thao tác xác nhận nội bộ
                    của nhà trường (bắt buộc lý do, có nhật ký) — không thuộc mục nào
                    của thông tư.
                  </li>
                </ul>
              </>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
