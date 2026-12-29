/**
 * Chạy thử lượt áp ghép trường THCS: hồ sơ đang giữ chỗ ở một lần xét đã khoá bị bỏ qua, màn nói rõ số ấy (số của máy chủ). Máy chủ
 * bản trước không trả khoá này ⇒ không hiện câu, không in "undefined". Dữ liệu giả.
 */
import { afterEach, describe, expect, it } from "vitest"
import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"

import { API, renderWithClient } from "@/components/document-review/test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import { thcsMappingApplyResultSchema } from "@/lib/zod/thcs-school-mapping"

import { ApplyMappingPanel } from "./ApplyMappingPanel"

chanRequestRo()

const KET_QUA = {
  dry_run: true,
  apply_enabled: false,
  applied: false,
  eligible_statuses: ["draft"],
  academic_year: 2026,
  rows_to_change: 2,
  profiles_to_change: 2,
  draft_rows_to_change: 0,
  draft_profiles_to_change: 0,
  same_year_rows: 0,
  same_year_profiles: 0,
  skipped_manual_kv_override_profiles: 0,
  skipped_manual_kv_override_rows: 0,
  skipped_manual_kv_override_profile_ids: [],
  skipped_status_profiles: 0,
  skipped_status_rows: 0,
  skipped_year_profiles: 0,
  skipped_year_rows: 0,
  skipped_decision_profiles: 5,
  unmapped_rows: 0,
  unusable_mappings: 0,
}

async function chayThu(ketQua: Record<string, unknown>) {
  server.use(http.post(`${API}/api/v2/admissions/thcs-school-mapping/apply`, () => HttpResponse.json(ketQua)))
  const u = userEvent.setup()
  renderWithClient(<ApplyMappingPanel />)
  await u.click(screen.getByTestId("thcs-apply-preview"))
  return screen.findByText(/Bỏ qua vì gắn Quyết định: 5 hồ sơ/)
}

afterEach(() => server.resetHandlers())

describe("ApplyMappingPanel — hồ sơ đang giữ chỗ", () => {
  it("máy chủ trả số ⇒ nói rõ bao nhiêu hồ sơ bị bỏ qua vì đang giữ chỗ (kể cả 0)", async () => {
    expect(thcsMappingApplyResultSchema.safeParse({ ...KET_QUA, skipped_held_profiles: 3 }).success).toBe(true)
    expect(await chayThu({ ...KET_QUA, skipped_held_profiles: 3 })).toHaveTextContent(
      "Bỏ qua vì đang giữ chỗ ở lần xét đã khoá: 3 hồ sơ.",
    )
  })

  it("máy chủ bản trước (không có số ấy) ⇒ không hiện câu", async () => {
    expect(thcsMappingApplyResultSchema.safeParse(KET_QUA).success).toBe(true)
    const dong = await chayThu(KET_QUA)
    expect(dong).not.toHaveTextContent(/giữ chỗ|undefined/)
  })
})
