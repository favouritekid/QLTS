/**
 * Pure helper resolveEngineDisplay — extract từ EngineResultCard.
 *
 * Tính 4 derived display values cho engine card:
 *   - kv          : KV resolved (frozen snapshot post-draft, preview trong draft)
 *   - lawCitation : BE-first `snapshot.rule_law_citation` → fallback FE
 *                   `deriveLawCitationFallback(rule_applied)` cho legacy snapshot
 *   - reason      : post-draft ĐÃ có KV ⇒ `snapshot.basis_reason` → fallback `snapshot.reason`;
 *                   post-draft CHƯA có KV ⇒ `snapshot.reason` (việc cần làm) → fallback `basis_reason`
 *                   (owner 25-11). Trong draft → đọc `preview.reason`.
 *   - areaBonus   : `snapshot.breakdown.area_bonus` post-draft; `preview.area_bonus`
 *                   trong draft.
 *
 * Frozen contract — snapshot AUTHORITATIVE post-submit; preview chỉ consulted
 * trong draft. Defensive vs preview accidentally fired post-submit (PriorityTab
 * gates query, nhưng helper cũng defensive).
 *
 * BE source-of-truth: priority_service.py:836-866 + resolve_law_citation()
 * (line 843).
 */

import type { PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"

export interface EngineDisplay {
  kv: string | null
  lawCitation: string | null
  reason: string | null
  areaBonus: number
}

/**
 * Hồ sơ nháp CHƯA có câu trả lời của máy chủ cho đúng dữ liệu đang chọn: đang tính, hoặc tính không được. Thẻ phải nói
 * thẳng như vậy, không lùi về ảnh chụp đã lưu: ảnh ấy chốt theo lựa chọn trước.
 */
export type PreviewGap = "calculating" | "unavailable"

export const PREVIEW_GAP_TEXT: Record<PreviewGap, string> = {
  calculating: "Đang tính khu vực ưu tiên…",
  unavailable: "Chưa tính được khu vực ưu tiên",
}

/**
 * Chưa có khu vực VÌ thiếu trình độ văn hóa. Hồ sơ nháp đã có câu trả lời thì theo máy chủ, đừng nhìn ô trình độ: ngành
 * sơ cấp không đòi trình độ (khu vực theo xã thường trú), khu vực ấn định tay cũng không.
 */
export function isEducationLevelMissing(
  profile: Pick<AdmissionProfileResponse, "status" | "cultural_education_level">,
  preview: PreviewPriorityKvResponse | null | undefined,
): boolean {
  if (profile.status === "draft" && preview) return preview.reason === "cultural_not_set"
  return !profile.cultural_education_level
}

/**
 * Fallback law citation cho frozen snapshot khi BE chưa trả `rule_law_citation`
 * (legacy snapshot pre-Commit-3 deploy). BE đã tính lại câu cho snapshot đóng
 * băng ở schema response, nên nhánh này hiếm khi chạy — nhưng nếu chạy thì PHẢI
 * nói giống BE. Nguồn: `Backend_FastAPI/app/constants/priority_law_citation.py`
 * (RULE_LAW_CITATION_BY_CIRCULAR). `tests/unit/test_phase_e4_pr4_compliance.py`
 * đọc chính bảng dưới đây và khoá nó bằng bảng BE — sửa câu thì sửa BE trước.
 *
 * V3: câu phụ thuộc THÔNG TƯ ÁP DỤNG của hồ sơ (`applicable_circular_effective`
 * do BE tính). TT 76 chỉ trích tới cấp phụ lục — số mục chưa đối chiếu nguyên văn.
 */
const LAW_CITATION_FALLBACK: Record<string, Record<string, string | null>> = {
  TT05_2021: {
    longest_duration: "TT 05/2021 Phụ lục 01 Mục 5.a",
    tiebreak_graduation_school: "TT 05/2021 Phụ lục 01 Mục 5.a",
    commune_lookup: "TT 05/2021 Phụ lục 01 Mục 5",
    manual_override: "Ấn định thủ công — xác nhận nội bộ của nhà trường, không thuộc mục nào của thông tư",
    ambiguous_requires_manual: null,
  },
  TT76_2026: {
    longest_duration: "TT 76/2026/TT-BGDĐT Phụ lục I",
    tiebreak_graduation_school: "TT 76/2026/TT-BGDĐT Phụ lục I",
    commune_lookup: "TT 76/2026/TT-BGDĐT Phụ lục I",
    manual_override: "Ấn định thủ công — xác nhận nội bộ của nhà trường, không thuộc mục nào của thông tư",
    ambiguous_requires_manual: null,
  },
}

export function deriveLawCitationFallback(
  ruleApplied: string,
  circular: string | null | undefined = "TT05_2021",
): string | null {
  // Thông tư lạ ⇒ null: không đoán câu của một văn bản khác.
  const map = LAW_CITATION_FALLBACK[circular ?? "TT05_2021"]
  if (!map) return null
  return map[ruleApplied] ?? null
}

/**
 * E3 (bug P8) — máy chủ nói gì về KV ấn định tay trong bản XEM TRƯỚC (chỉ hồ sơ nháp):
 *   - "override": ấn định còn hiệu lực (`preview.manual_override`);
 *   - "refused" : hồ sơ khai ấn định tay nhưng máy chủ không công nhận (`manual_override_refused_reason`);
 *   - "none"    : không phải nhánh ấn định tay (cả hai `null`);
 *   - "unknown" : không có bản xem trước / hồ sơ đã nộp / máy chủ cũ chưa có hai khoá ⇒ nơi gọi giữ luật cũ (ảnh chụp).
 * Giao diện KHÔNG tự kiểm hiệu lực ấn định — chỉ đọc kết luận của máy chủ.
 */
export type PreviewOverrideVerdict = "override" | "refused" | "none" | "unknown"

export function previewOverrideVerdict(
  profile: Pick<AdmissionProfileResponse, "status">,
  preview: PreviewPriorityKvResponse | null | undefined,
): PreviewOverrideVerdict {
  if (profile.status !== "draft" || !preview) return "unknown"
  if (preview.manual_override === undefined && preview.manual_override_refused_reason === undefined) return "unknown"
  if (preview.manual_override) return "override"
  if (preview.manual_override_refused_reason) return "refused"
  return "none"
}

/** Có hiện thẻ "đã ấn định KV" không: máy chủ (xem trước) nói rõ thì theo máy chủ; không thì theo ảnh chụp như cũ. */
export function hasEffectiveManualOverride(
  profile: Pick<AdmissionProfileResponse, "status" | "priority_resolution_snapshot">,
  preview: PreviewPriorityKvResponse | null | undefined,
): boolean {
  const verdict = previewOverrideVerdict(profile, preview)
  if (verdict === "unknown") return Boolean((profile.priority_resolution_snapshot ?? {}).manual_override_reason)
  return verdict === "override"
}

export interface ManualOverrideInfo {
  /** Tên người ấn định; thiếu tên ⇒ "#{id}". */
  by: string
  at: string | null
  reason: string
}

/** Ai / lúc nào / lý do của ấn định — bản xem trước (nháp, máy chủ công nhận) trước, rồi ảnh chụp. */
export function resolveManualOverrideInfo(
  profile: Pick<AdmissionProfileResponse, "status" | "priority_resolution_snapshot">,
  preview: PreviewPriorityKvResponse | null | undefined,
): ManualOverrideInfo | null {
  const mo = previewOverrideVerdict(profile, preview) === "override" ? preview?.manual_override : null
  if (mo) {
    return { by: mo.by_name ? mo.by_name : `#${mo.by_user_id}`, at: mo.at ?? null, reason: mo.reason }
  }
  const snapshot = profile.priority_resolution_snapshot ?? {}
  if (!snapshot.manual_override_reason) return null
  const name = snapshot.manual_override_by_name
  return {
    by: typeof name === "string" && name ? name : `#${String(snapshot.manual_override_by)}`,
    at: typeof snapshot.manual_override_at === "string" ? snapshot.manual_override_at : null,
    reason: String(snapshot.manual_override_reason),
  }
}

export function resolveEngineDisplay(
  profile: Pick<AdmissionProfileResponse, "status" | "priority_resolution_snapshot"> &
    Partial<Pick<AdmissionProfileResponse, "applicable_circular_effective">>,
  preview: PreviewPriorityKvResponse | null,
): EngineDisplay {
  const snapshot = profile.priority_resolution_snapshot ?? {}
  const isPostDraft = profile.status !== "draft"

  const kv = (() => {
    if (isPostDraft) return snapshot.kv_resolved ?? null
    if (preview) return preview.kv_resolved ?? null
    return snapshot.kv_resolved ?? null
  })()

  const lawCitation = (() => {
    const snapshotCitation =
      typeof snapshot.rule_law_citation === "string" && snapshot.rule_law_citation
        ? snapshot.rule_law_citation
        : null
    const snapshotFallback =
      snapshot.rule_applied && typeof snapshot.rule_applied === "string"
        ? deriveLawCitationFallback(snapshot.rule_applied as string, profile.applicable_circular_effective)
        : null

    if (isPostDraft) {
      return snapshotCitation ?? snapshotFallback
    }
    if (preview) return preview.rule_law_citation
    return snapshotCitation ?? snapshotFallback
  })()

  const reason = (() => {
    // Owner 25-11 (QUYET-DINH-OWNER-DOAN-3C-CAU-KV câu 2): hồ sơ ĐÃ NỘP mà KV CHƯA tính được ⇒ câu việc cần làm
    // (`reason`) trước; đã có KV ⇒ căn cứ (`basis_reason`) trước. "Đã có KV" = đúng `kv` hiển thị ở trên.
    if (isPostDraft) {
      return kv
        ? (snapshot.basis_reason ?? snapshot.reason ?? null)
        : (snapshot.reason ?? snapshot.basis_reason ?? null)
    }
    if (preview) return preview.reason ?? null
    return snapshot.basis_reason ?? snapshot.reason ?? null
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
    return 0
  })()

  return { kv: kv ?? null, lawCitation, reason, areaBonus }
}
