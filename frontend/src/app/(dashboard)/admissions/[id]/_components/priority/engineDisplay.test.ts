/**
 * engineDisplay — pure helper anchor tests (Commit 8 followup).
 *
 * Pin precedence rules cho 4 derived display values theo frozen snapshot
 * vs draft preview semantics.
 */

import { describe, it, expect } from "vitest"
import type { PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"

import { resolveEngineDisplay, deriveLawCitationFallback, isEducationLevelMissing } from "./engineDisplay"

const HAPPY_PREVIEW: PreviewPriorityKvResponse = {
  kv_resolved: "KV1",
  pathway: "thpt_multi_school",
  rule_applied: "longest_duration",
  requires_manual_override: false,
  reason: "Tốt nghiệp THPT 2024, trường KV1",
  breakdown: null,
  area_bonus: 0.75,
  object_bonus_potential: null,
  object_bonus_verified: null,
  ut_breakdown: null,
  total_bonus_potential: 0.75,
  rule_law_citation: "TT 05/2021 Phụ lục 01 Mục 5.a (preview)",
  path_bonus_rule: null,
}

type SnapshotInput = AdmissionProfileResponse["priority_resolution_snapshot"]
type ProfileInput = Pick<AdmissionProfileResponse, "status" | "priority_resolution_snapshot">

function buildProfile(status: string, snapshot: SnapshotInput = {} as SnapshotInput): ProfileInput {
  return {
    status,
    priority_resolution_snapshot: snapshot,
  } as ProfileInput
}

describe("isEducationLevelMissing", () => {
  it("hồ sơ đã nộp ⇒ bỏ qua kết quả tính thử, chỉ nhìn trình độ của hồ sơ", () => {
    expect(isEducationLevelMissing({ status: "submitted", cultural_education_level: null }, HAPPY_PREVIEW)).toBe(true)
  })
})

describe("deriveLawCitationFallback", () => {
  // Số mục đối chiếu nguyên văn TT 05/2021 Phụ lục 01 (11-10-2026): luật học nhiều
  // trường ở 5.a; mục 4 là tuyển thẳng; mục 6 là khung điểm — không phải căn cứ
  // ấn định tay. Bảng BE (app/constants/priority_law_citation.py) khoá bảng này
  // từ phía pytest; ở đây khoá câu chữ người dùng thấy.
  it("returns mapped citation cho 4 rule_applied chuẩn", () => {
    expect(deriveLawCitationFallback("longest_duration")).toBe("TT 05/2021 Phụ lục 01 Mục 5.a")
    expect(deriveLawCitationFallback("tiebreak_graduation_school")).toBe("TT 05/2021 Phụ lục 01 Mục 5.a")
    expect(deriveLawCitationFallback("commune_lookup")).toBe("TT 05/2021 Phụ lục 01 Mục 5")
  })

  it("manual_override là xác nhận nội bộ, KHÔNG gán sang một mục thông tư", () => {
    const c = deriveLawCitationFallback("manual_override")
    expect(c).toMatch(/xác nhận nội bộ/)
    expect(c).not.toMatch(/Mục \d/)
  })

  it("returns null cho 'ambiguous_requires_manual'", () => {
    expect(deriveLawCitationFallback("ambiguous_requires_manual")).toBeNull()
  })

  it("returns null cho rule_applied unknown", () => {
    expect(deriveLawCitationFallback("foo_unknown_rule")).toBeNull()
  })

  // V3 — câu theo thông tư áp dụng; TT 76 chỉ trích tới cấp phụ lục (chưa đối
  // chiếu số mục nguyên văn).
  it("TT 76: trích Phụ lục I, không nêu số mục", () => {
    expect(deriveLawCitationFallback("longest_duration", "TT76_2026")).toBe("TT 76/2026/TT-BGDĐT Phụ lục I")
    expect(deriveLawCitationFallback("commune_lookup", "TT76_2026")).not.toMatch(/Mục/)
  })

  it("thông tư lạ ⇒ null, không đoán câu của văn bản khác", () => {
    expect(deriveLawCitationFallback("longest_duration", "TT99_2030")).toBeNull()
  })

  it("thiếu thông tư ⇒ bảng TT 05 (giữ hành vi cũ)", () => {
    expect(deriveLawCitationFallback("longest_duration", null)).toBe("TT 05/2021 Phụ lục 01 Mục 5.a")
  })
})

describe("resolveEngineDisplay — post-draft (frozen snapshot)", () => {
  it("ưu tiên snapshot.rule_law_citation hơn fallback", () => {
    const profile = buildProfile("submitted", {
      kv_resolved: "KV1",
      rule_applied: "longest_duration",
      rule_law_citation: "BE-canonical citation",
      basis_reason: "BE reason",
      breakdown: { area_bonus: 0.75 },
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, null)
    expect(r.kv).toBe("KV1")
    expect(r.lawCitation).toBe("BE-canonical citation")
    expect(r.reason).toBe("BE reason")
    expect(r.areaBonus).toBe(0.75)
  })

  it("fallback deriveLawCitationFallback khi rule_law_citation thiếu (legacy snapshot)", () => {
    const profile = buildProfile("submitted", {
      kv_resolved: "KV1",
      rule_applied: "longest_duration",
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, null)
    expect(r.lawCitation).toBe("TT 05/2021 Phụ lục 01 Mục 5.a")
  })

  it("ignore preview khi post-draft (defensive)", () => {
    const profile = buildProfile("submitted", {
      kv_resolved: "KV2-NT",
      basis_reason: "snapshot reason",
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, HAPPY_PREVIEW)
    expect(r.kv).toBe("KV2-NT")
    expect(r.reason).toBe("snapshot reason")
    expect(r.lawCitation).toBeNull() // không fall sang preview
  })

  // Đoàn 3c (owner 25-11, QUYET-DINH-OWNER-DOAN-3C-CAU-KV câu 2): ca này trước đây KHÔNG có `kv_resolved` mà vẫn mong
  // `basis_reason` — luật mới: chỉ khi ĐÃ có KV thì căn cứ mới đứng trước ⇒ thêm `kv_resolved` để ca giữ đúng ý cũ.
  it("đã có KV: basis_reason chiếm ưu thế snapshot.reason", () => {
    const profile = buildProfile("submitted", {
      kv_resolved: "KV1",
      basis_reason: "BE canonical",
      reason: "legacy error fallback",
    } as SnapshotInput)
    expect(resolveEngineDisplay(profile, null).reason).toBe("BE canonical")
  })

  it("đã nộp, CHƯA có KV: reason (việc cần làm) chiếm ưu thế basis_reason", () => {
    const profile = buildProfile("submitted", {
      kv_resolved: null,
      basis_reason: "tc_chinh_quy_post_thpt_uses_school_history",
      reason: "history_entries_inconsistent",
    } as SnapshotInput)
    expect(resolveEngineDisplay(profile, null).reason).toBe("history_entries_inconsistent")
  })

  it("đã nộp, CHƯA có KV, không có reason: rơi về basis_reason", () => {
    const profile = buildProfile("submitted", {
      basis_reason: "tc_chinh_quy_post_thpt_uses_school_history",
    } as SnapshotInput)
    expect(resolveEngineDisplay(profile, null).reason).toBe("tc_chinh_quy_post_thpt_uses_school_history")
  })

  it("fallback snapshot.reason khi basis_reason missing", () => {
    const profile = buildProfile("submitted", {
      reason: "legacy error fallback",
    } as SnapshotInput)
    expect(resolveEngineDisplay(profile, null).reason).toBe("legacy error fallback")
  })

  it("areaBonus đọc snapshot.breakdown.area_bonus, fallback 0", () => {
    const r1 = resolveEngineDisplay(buildProfile("submitted", { breakdown: { area_bonus: 1.5 } } as SnapshotInput), null)
    expect(r1.areaBonus).toBe(1.5)
    const r2 = resolveEngineDisplay(buildProfile("submitted", {} as SnapshotInput), null)
    expect(r2.areaBonus).toBe(0)
    const r3 = resolveEngineDisplay(buildProfile("submitted", { breakdown: {} } as SnapshotInput), null)
    expect(r3.areaBonus).toBe(0)
  })
})

describe("resolveEngineDisplay — draft + preview", () => {
  it("preview chiếm ưu thế snapshot stale", () => {
    const profile = buildProfile("draft", {
      kv_resolved: "STALE_KV",
      basis_reason: "stale snapshot",
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, HAPPY_PREVIEW)
    expect(r.kv).toBe("KV1")
    expect(r.lawCitation).toBe(HAPPY_PREVIEW.rule_law_citation)
    expect(r.reason).toBe(HAPPY_PREVIEW.reason)
    expect(r.areaBonus).toBe(0.75)
  })

  it("draft + preview.kv null: trả null thay vì fallback stale snapshot", () => {
    const ambiguousPreview: PreviewPriorityKvResponse = {
      ...HAPPY_PREVIEW,
      kv_resolved: null,
      area_bonus: null,
      rule_law_citation: null,
      reason: "ambiguous_requires_manual",
    }
    const profile = buildProfile("draft", {
      kv_resolved: "STALE_KV", // KHÔNG được dùng
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, ambiguousPreview)
    expect(r.kv).toBeNull()
    expect(r.areaBonus).toBe(0)
  })
})

describe("resolveEngineDisplay — draft no preview", () => {
  it("fallback snapshot cho kv/lawCitation/reason (initial load defensive)", () => {
    const profile = buildProfile("draft", {
      kv_resolved: "KV1",
      rule_law_citation: "TT cached",
      basis_reason: "cached reason",
      breakdown: { area_bonus: 0.5 },
    } as SnapshotInput)
    const r = resolveEngineDisplay(profile, null)
    expect(r.kv).toBe("KV1")
    expect(r.lawCitation).toBe("TT cached")
    expect(r.reason).toBe("cached reason")
    // Original behavior: areaBonus draft+no preview = 0 (KHÔNG fallback
    // snapshot.breakdown). Logic kế thừa từ EngineResultCard original
    // — preview là source-of-truth cho bonus trong draft mode.
    expect(r.areaBonus).toBe(0)
  })
})
