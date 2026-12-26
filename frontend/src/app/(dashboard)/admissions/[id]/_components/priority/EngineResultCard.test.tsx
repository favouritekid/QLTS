/**
 * Q9 #07 Phase E.4 — EngineResultCard.deriveEngineState pure-function tests.
 *
 * Pins P1 contract (PR-3 Step D audit cycle): preview-precedence rules
 * trong deriveEngineState. Mirror PriorityHeaderBanner contract.
 *
 * Critical regression: draft + preview present + kv_resolved=null +
 * snapshot.kv_resolved !=null → MUST return "ambiguous", NOT fallback
 * stale snapshot.
 */
import { describe, expect, it, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import type { PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"

import { EngineResultCard, deriveEngineState } from "./EngineResultCard"

const HAPPY_PREVIEW: PreviewPriorityKvResponse = {
  kv_resolved: "KV1",
  pathway: "thpt_multi_school",
  rule_applied: "longest_duration",
  requires_manual_override: false,
  reason: null,
  breakdown: null,
  area_bonus: 0.75,
  object_bonus_potential: null,
  object_bonus_verified: null,
  ut_breakdown: null,
  total_bonus_potential: 0.75,
  rule_law_citation: "TT 05/2021 Phụ lục 01 Mục 5.a",
  path_bonus_rule: null,
}

const AMBIGUOUS_PREVIEW: PreviewPriorityKvResponse = {
  ...HAPPY_PREVIEW,
  kv_resolved: null,
  rule_applied: "ambiguous_requires_manual",
  requires_manual_override: true,
  reason: "tied_graduation_year_and_grade",
  area_bonus: null,
  total_bonus_potential: null,
  rule_law_citation: null,
}

describe("deriveEngineState — manual override always wins", () => {
  it("returns 'override' when snapshot.manual_override_reason present", () => {
    const profile = {
      status: "draft" as const,
      cultural_education_level: "graduated_thpt",
      priority_resolution_snapshot: {
        manual_override_reason: "Admin chỉnh KV vì lớp tạo nguồn",
        kv_resolved: "KV1",
      },
    }
    expect(deriveEngineState(profile, HAPPY_PREVIEW)).toBe("override")
    expect(deriveEngineState(profile, null)).toBe("override")
  })
})

describe("deriveEngineState — frozen post-submit", () => {
  it("returns 'frozen' when status='submitted' and snapshot.kv_resolved set", () => {
    const profile = {
      status: "submitted" as const,
      cultural_education_level: "graduated_thpt",
      priority_resolution_snapshot: { kv_resolved: "KV1" },
    }
    expect(deriveEngineState(profile, AMBIGUOUS_PREVIEW)).toBe("frozen")
    expect(deriveEngineState(profile, null)).toBe("frozen")
  })
})

describe("deriveEngineState — missing cultural input", () => {
  const profile = {
    status: "draft" as const,
    cultural_education_level: null,
    priority_resolution_snapshot: {},
  }

  it("returns 'missing' khi chưa hỏi được máy chủ, hoặc máy chủ nói thiếu trình độ", () => {
    const notSet: PreviewPriorityKvResponse = { ...HAPPY_PREVIEW, kv_resolved: null, reason: "cultural_not_set" }
    expect(deriveEngineState(profile, null)).toBe("missing")
    expect(deriveEngineState(profile, notSet)).toBe("missing")
  })

  it("máy chủ tính ra khu vực dù không có trình độ (ngành sơ cấp) ⇒ theo máy chủ", () => {
    expect(deriveEngineState(profile, HAPPY_PREVIEW)).toBe("happy")
    expect(deriveEngineState(profile, AMBIGUOUS_PREVIEW)).toBe("ambiguous")
  })
})

describe("deriveEngineState — draft + preview precedence (P1 fix)", () => {
  const baseProfile = {
    status: "draft" as const,
    cultural_education_level: "graduated_thpt",
  }

  it("draft + preview happy → 'happy'", () => {
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: {},
    }
    expect(deriveEngineState(profile, HAPPY_PREVIEW)).toBe("happy")
  })

  it("draft + preview requires_manual_override → 'ambiguous'", () => {
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: { kv_resolved: "KV1" },
    }
    expect(deriveEngineState(profile, AMBIGUOUS_PREVIEW)).toBe("ambiguous")
  })

  it("draft + preview kv_resolved=null + snapshot.kv stale → 'ambiguous' (NO snapshot fallback)", () => {
    // Critical regression — exact stale-snapshot bug user identified.
    const preview: PreviewPriorityKvResponse = {
      ...HAPPY_PREVIEW,
      kv_resolved: null,
      area_bonus: null,
      requires_manual_override: false,
    }
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: { kv_resolved: "KV1" }, // stale
    }
    expect(deriveEngineState(profile, preview)).toBe("ambiguous")
  })
})

describe("deriveEngineState — draft + no preview (initial load fallback)", () => {
  const baseProfile = {
    status: "draft" as const,
    cultural_education_level: "graduated_thpt",
  }

  it("returns 'happy' when snapshot.kv_resolved exists (no preview yet)", () => {
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: { kv_resolved: "KV1" },
    }
    expect(deriveEngineState(profile, null)).toBe("happy")
  })

  it("returns 'ambiguous' when snapshot.requires_manual_override (no preview)", () => {
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: { requires_manual_override: true },
    }
    expect(deriveEngineState(profile, null)).toBe("ambiguous")
  })

  it("returns 'ambiguous' when snapshot empty + no preview", () => {
    const profile = {
      ...baseProfile,
      priority_resolution_snapshot: {},
    }
    expect(deriveEngineState(profile, null)).toBe("ambiguous")
  })
})

// ---------------------------------------------------------------------------
// Commit 3 — BE-first contract + officer hard-deny CTA (render tests)
// ---------------------------------------------------------------------------

function buildProfile(overrides: Partial<AdmissionProfileResponse> = {}): AdmissionProfileResponse {
  return {
    id: 1,
    lead_id: 1,
    status: "submitted",
    version: 1,
    academic_year: 2026,
    permissions: {},
    eligibility_status: "eligible",
    validation_errors: [],
    available_actions: [],
    completion_percent: 100,
    applied_rules: {},
    family_info: [],
    academic_history: [],
    documents_checklist: [],
    missing_priority_evidence_codes: [],
    priority_resolution_snapshot: {},
    cultural_education_level: "graduated_thpt",
    priority_object_codes: [],
    priority_audit_log: [],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as unknown as AdmissionProfileResponse
}

describe("EngineResultCard — BE-first lawCitation (Commit 3)", () => {
  it("post-draft: ưu tiên snapshot.rule_law_citation nếu BE trả về", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        rule_applied: "longest_duration",
        rule_law_citation: "TT 05/2021 — Phụ lục 01 (BE-canonical)",
      },
    } as Partial<AdmissionProfileResponse>)

    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={false}
        onOpenOverride={vi.fn()}
      />
    )
    // BE citation rendered in disclosure; expand it
    const lawToggle = screen.getByTestId("engine-result-citation-disclosure")
    fireEvent.click(lawToggle)
    expect(screen.getByText(/TT 05\/2021 — Phụ lục 01 \(BE-canonical\)/)).toBeInTheDocument()
  })

  it("post-draft: KHÔNG có rule_law_citation → fallback deriveLawCitationFallback(rule_applied)", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        rule_applied: "longest_duration",
        // rule_law_citation intentionally absent (legacy snapshot)
      },
    } as Partial<AdmissionProfileResponse>)

    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={false}
        onOpenOverride={vi.fn()}
      />
    )
    // Fallback chain should NOT crash — citation toggle still renders
    expect(screen.getByText(/Khu vực ưu tiên \(đã chốt\)/)).toBeInTheDocument()
  })
})

describe("EngineResultCard — BE-first reason (Commit 3)", () => {
  it("post-draft: ưu tiên snapshot.basis_reason hơn snapshot.reason", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        basis_reason: "Tốt nghiệp THPT 2024 tại trường KV1 (BE canonical)",
        reason: "legacy error reason (FE fallback only)",
      },
    } as Partial<AdmissionProfileResponse>)

    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={false}
        onOpenOverride={vi.fn()}
      />
    )
    expect(screen.getByText(/Tốt nghiệp THPT 2024 tại trường KV1 \(BE canonical\)/)).toBeInTheDocument()
    expect(screen.queryByText(/legacy error reason/)).not.toBeInTheDocument()
  })

  it("post-draft: basis_reason missing → fallback reason", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        reason: "Fallback reason chỉ khi basis_reason null",
      },
    } as Partial<AdmissionProfileResponse>)

    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={false}
        onOpenOverride={vi.fn()}
      />
    )
    expect(screen.getByText(/Fallback reason chỉ khi basis_reason null/)).toBeInTheDocument()
  })
})

describe("EngineResultCard — officer hard-deny CTA (Commit 3)", () => {
  it("ambiguous + !canOverride: render hint 'đề nghị quản lý' + link 'Sửa dữ liệu nguồn' nếu onNavigateToAcademic có", () => {
    const profile = buildProfile({
      status: "draft",
      priority_resolution_snapshot: {
        requires_manual_override: true,
      },
    } as Partial<AdmissionProfileResponse>)

    const onNavigate = vi.fn()
    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={false}
        onOpenOverride={vi.fn()}
        onNavigateToAcademic={onNavigate}
      />
    )
    expect(screen.getByTestId("engine-result-officer-deny-cta")).toBeInTheDocument()
    expect(screen.getByText(/đề nghị quản lý/i)).toBeInTheDocument()

    fireEvent.click(screen.getByTestId("engine-result-officer-navigate-academic"))
    expect(onNavigate).toHaveBeenCalled()
  })

  it("ambiguous + canOverride=true: render primary CTA 'Chọn KV thủ công', KHÔNG render officer-deny hint", () => {
    const profile = buildProfile({
      status: "draft",
      priority_resolution_snapshot: {
        requires_manual_override: true,
      },
    } as Partial<AdmissionProfileResponse>)

    const onOpen = vi.fn()
    render(
      <EngineResultCard
        profile={profile}
        preview={null}
        canOverride={true}
        onOpenOverride={onOpen}
      />
    )
    expect(screen.queryByTestId("engine-result-officer-deny-cta")).not.toBeInTheDocument()
    expect(screen.getByTestId("engine-result-ambiguous-cta")).toBeInTheDocument()

    fireEvent.click(screen.getByTestId("engine-result-ambiguous-cta"))
    expect(onOpen).toHaveBeenCalled()
  })

  it.each([
    ["calculating", 0],
    ["unavailable", 1],
  ] as const)("chưa có kết quả tính thử (%s) + canOverride ⇒ số lối ấn định tay = %i", (previewGap, count) => {
    const profile = buildProfile({ status: "draft" } as Partial<AdmissionProfileResponse>)
    render(
      <EngineResultCard profile={profile} preview={null} previewGap={previewGap} canOverride onOpenOverride={vi.fn()} />
    )
    expect(screen.queryAllByTestId("engine-result-override-disclosure")).toHaveLength(count)
  })
})

// ---------------------------------------------------------------------------
// Đoàn 3c (24-11) — Codex L5 NỢ-1: dòng "Lý do" của thẻ KV (thẻ ĐANG gắn ở tab Ưu tiên) hiện câu
// tiếng Việt qua `kv-labels.localizeReason`, không hiện mã thô của máy chủ.
// ---------------------------------------------------------------------------

describe("EngineResultCard — dòng Lý do hiện câu tiếng Việt (đoàn 3c)", () => {
  it("hồ sơ nháp, xem trước dừng vì “Lớp cuối” THPT ngoài 10–12: hiện câu, không hiện mã", () => {
    const profile = buildProfile({ status: "draft" } as Partial<AdmissionProfileResponse>)
    const preview: PreviewPriorityKvResponse = {
      ...HAPPY_PREVIEW,
      kv_resolved: null,
      pathway: "lich_su_thpt",
      rule_applied: "insufficient_data",
      requires_manual_override: false,
      reason: "history_entries_inconsistent",
      area_bonus: null,
      total_bonus_potential: null,
      rule_law_citation: null,
    }
    render(<EngineResultCard profile={profile} preview={preview} canOverride={false} onOpenOverride={vi.fn()} />)
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("“Lớp cuối” không phải 10, 11 hay 12")
    expect(dong.textContent).not.toContain("history_entries_inconsistent")
  })

  it("hồ sơ nháp, hoà thời gian THPT (trạng thái cần xác minh): mã hoà cũng hiện câu", () => {
    const profile = buildProfile({ status: "draft" } as Partial<AdmissionProfileResponse>)
    render(
      <EngineResultCard profile={profile} preview={AMBIGUOUS_PREVIEW} canOverride={true} onOpenOverride={vi.fn()} />,
    )
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("chưa chọn được trường tốt nghiệp")
    expect(dong.textContent).not.toContain("tied_graduation_year_and_grade")
  })

  it("hồ sơ đã nộp (KV đã chốt): căn cứ basis_reason hiện câu, không hiện mã", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        rule_applied: "longest_duration",
        basis_reason: "tc_chinh_quy_post_thpt_uses_school_history",
      },
    } as Partial<AdmissionProfileResponse>)
    render(<EngineResultCard profile={profile} preview={null} canOverride={false} onOpenOverride={vi.fn()} />)
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("Tính theo các trường THPT đã học")
    expect(dong.textContent).not.toContain("tc_chinh_quy_post_thpt_uses_school_history")
  })

  // Owner 25-11 (QUYET-DINH-OWNER-DOAN-3C-CAU-KV câu 2): thứ tự hiển thị của hồ sơ ĐÃ NỘP.
  it("đã nộp, CHƯA có KV (vd T6 chụp lại): thấy câu VIỆC CẦN LÀM, không thấy câu căn cứ", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: null,
        rule_applied: "insufficient_data",
        basis_reason: "tc_chinh_quy_post_thpt_uses_school_history",
        reason: "history_entries_inconsistent",
      },
    } as Partial<AdmissionProfileResponse>)
    render(<EngineResultCard profile={profile} preview={null} canOverride={false} onOpenOverride={vi.fn()} />)
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("“Lớp cuối” không phải 10, 11 hay 12")
    expect(dong.textContent).not.toContain("Tính theo các trường THPT đã học")
  })

  it("đã nộp, ĐÃ có KV: thấy câu CĂN CỨ, không thấy câu việc cần làm", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV1",
        rule_applied: "longest_duration",
        basis_reason: "tc_chinh_quy_post_thpt_uses_school_history",
        reason: "history_entries_inconsistent",
      },
    } as Partial<AdmissionProfileResponse>)
    render(<EngineResultCard profile={profile} preview={null} canOverride={false} onOpenOverride={vi.fn()} />)
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("Tính theo các trường THPT đã học")
    expect(dong.textContent).not.toContain("“Lớp cuối”")
  })

  // Codex 3c C2 (25-11): mã cao đẳng ghép loại hình ngoài chính quy / liên thông và mã lạ không còn in mã trơ trọi.
  it("đã nộp, cao đẳng vừa làm vừa học (mã ghép động): thấy câu căn cứ, không thấy mã", () => {
    const profile = buildProfile({
      status: "submitted",
      priority_resolution_snapshot: {
        kv_resolved: "KV2",
        rule_applied: "longest_duration",
        basis_reason: "cd_vua_lam_vua_hoc_post_thpt_uses_school_history",
      },
    } as Partial<AdmissionProfileResponse>)
    render(<EngineResultCard profile={profile} preview={null} canOverride={false} onOpenOverride={vi.fn()} />)
    const dong = screen.getByTestId("engine-result-reason")
    expect(dong.textContent).toContain("Tính theo các trường THPT đã học")
    expect(dong.textContent).not.toContain("cd_vua_lam_vua_hoc")
  })

  it("hồ sơ nháp, mã lý do máy chủ chưa có câu: thấy “Lý do khác (mã: …)”", () => {
    const profile = buildProfile({ status: "draft" } as Partial<AdmissionProfileResponse>)
    const preview: PreviewPriorityKvResponse = { ...AMBIGUOUS_PREVIEW, reason: "ma_ly_do_tuong_lai" }
    render(<EngineResultCard profile={profile} preview={preview} canOverride={true} onOpenOverride={vi.fn()} />)
    expect(screen.getByTestId("engine-result-reason").textContent).toBe("Lý do: Lý do khác (mã: ma_ly_do_tuong_lai)")
  })
})

describe("E3 / bug P8 — thẻ KV hiện KV ấn định tay theo bản xem trước của máy chủ", () => {
  const MO = {
    kv_resolved: "KV2-NT",
    by_user_id: 7,
    by_name: "Cán bộ Giả",
    at: "2026-11-26T03:00:00Z",
    reason: "Đối chiếu học bạ bản giấy",
    audit_id: 501,
    actor_role: "manager",
    evidence_file_id: null,
  }
  const OVERRIDE_PREVIEW: PreviewPriorityKvResponse = {
    ...HAPPY_PREVIEW,
    kv_resolved: "KV2-NT",
    pathway: "manual",
    rule_applied: "manual_override",
    area_bonus: 0.5,
    rule_law_citation: null,
    manual_override: MO,
    manual_override_refused_reason: null,
  }

  it("nháp + máy chủ công nhận ấn định ⇒ trạng thái 'override', KV + điểm + ai / lý do lấy từ bản xem trước", () => {
    // Biến thể phá: đọc người / lý do chỉ từ ảnh chụp ⇒ ảnh chụp rỗng (đường PUT thường không ghi) ⇒ thiếu khối ấn định ⇒ ĐỎ.
    const profile = buildProfile({ status: "draft", priority_resolution_snapshot: {} } as Partial<AdmissionProfileResponse>)
    expect(deriveEngineState(profile, OVERRIDE_PREVIEW)).toBe("override")
    render(<EngineResultCard profile={profile} preview={OVERRIDE_PREVIEW} canOverride={true} onOpenOverride={vi.fn()} />)
    const card = screen.getByTestId("engine-result-card")
    expect(card).toHaveAttribute("data-state", "override")
    expect(card).toHaveTextContent("KV2-NT")
    expect(card).toHaveTextContent("(+0.50đ)")
    expect(screen.getByTestId("engine-result-override-by")).toHaveTextContent("Cán bộ Giả")
    expect(screen.getByTestId("engine-result-override-at")).toBeInTheDocument()
    expect(screen.getByTestId("engine-result-override-reason")).toHaveTextContent("Đối chiếu học bạ bản giấy")
    expect(card).not.toHaveTextContent("Chưa có KV.")
  })

  it("thiếu tên người ấn định ⇒ '#{id}'", () => {
    const profile = buildProfile({ status: "draft" } as Partial<AdmissionProfileResponse>)
    const p: PreviewPriorityKvResponse = {
      ...OVERRIDE_PREVIEW,
      manual_override: { ...MO, by_name: null },
    }
    render(<EngineResultCard profile={profile} preview={p} canOverride={false} onOpenOverride={vi.fn()} />)
    expect(screen.getByTestId("engine-result-override-by")).toHaveTextContent("#7")
  })

  it("nháp + ảnh chụp còn dấu ấn định nhưng máy chủ TỪ CHỐI (stale_inputs) ⇒ 'ambiguous' + câu chưa xác nhận, KHÔNG hiện như đã ấn định", () => {
    const profile = buildProfile({
      status: "draft",
      priority_resolution_snapshot: {
        manual_override_reason: "Lý do cũ",
        manual_override_by: 7,
        kv_resolved: "KV1",
      },
    } as Partial<AdmissionProfileResponse>)
    const refused: PreviewPriorityKvResponse = {
      ...AMBIGUOUS_PREVIEW,
      rule_applied: "manual_override_unverified",
      reason: "manual_override_unverified:stale_inputs",
      manual_override: null,
      manual_override_refused_reason: "stale_inputs",
    }
    expect(deriveEngineState(profile, refused)).toBe("ambiguous")
    render(<EngineResultCard profile={profile} preview={refused} canOverride={true} onOpenOverride={vi.fn()} />)
    expect(screen.getByTestId("engine-result-override-refused")).toHaveTextContent(
      "Khu vực ấn định thủ công chưa được xác nhận (dữ liệu hồ sơ đã đổi sau lần ấn định, hoặc thiếu bản ghi ấn định) — Quản lý / Admin ấn định lại KV",
    )
    expect(screen.queryByTestId("engine-result-override-info")).toBeNull()
    expect(screen.queryAllByTestId("engine-result-reason")).toHaveLength(0) // không lặp cùng câu hai lần
    expect(screen.getByTestId("engine-result-ambiguous-cta")).toBeInTheDocument()
  })

  it("máy chủ cũ chưa có hai khoá ⇒ giữ luật cũ (ảnh chụp có dấu ấn định ⇒ 'override')", () => {
    const profile = buildProfile({
      status: "draft",
      priority_resolution_snapshot: { manual_override_reason: "Lý do", manual_override_by: 3 },
    } as Partial<AdmissionProfileResponse>)
    expect(deriveEngineState(profile, HAPPY_PREVIEW)).toBe("override")
  })
})
