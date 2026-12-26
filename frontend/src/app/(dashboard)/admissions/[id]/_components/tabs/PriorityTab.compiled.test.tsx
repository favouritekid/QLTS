/**
 * Tab "Trình độ & Ưu tiên" chạy QUA React Compiler như bản dựng production (project `react-compiler` ở
 * vitest.config.ts). Lỗi đã gặp: đổi trình độ hay tick đối tượng ưu tiên mà phần tính thử khu vực và thẻ minh
 * chứng đứng yên tới khi lưu. `PriorityTab.test.tsx` chạy mã chưa biên dịch nên không thấy.
 *
 * Dải đầu trang, thẻ khu vực và thẻ tổng điểm là mã THẬT: chúng từng xét trình độ ĐÃ LƯU, hoặc lùi về ảnh chụp đã
 * lưu, nên tab gửi đúng giá trị mới mà màn hình vẫn nói theo giá trị cũ.
 */
import { beforeEach, describe, expect, it, vi } from "vitest"
import { act, render, screen } from "@testing-library/react"
import { FormProvider, useForm, type UseFormReturn } from "react-hook-form"
import * as React from "react"

import type { PreviewPriorityKvRequest, PreviewPriorityKvResponse } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse, AdmissionProfileUpdateInput } from "@/lib/zod/admissions"
import { PriorityTab } from "./PriorityTab"

vi.mock("../priority/ApplicableCircularCard", () => ({ ApplicableCircularCard: () => null }))
vi.mock("../priority/PriorityInputsSection", () => ({ PriorityInputsSection: () => null }))
vi.mock("../PriorityOverrideDialog", () => ({
  PriorityOverrideDialog: ({ currentKv }: { currentKv?: string | null }) => (
    <output data-testid="dialog-current-kv">{currentKv ?? "chưa có"}</output>
  ),
}))
vi.mock("../priority/UtEvidenceCards", () => ({
  UtEvidenceCards: ({ formCodes }: { formCodes?: string[] | null }) => (
    <output data-testid="ut-codes">{(formCodes ?? []).join(",")}</output>
  ),
}))
vi.mock("@/lib/hooks/use-preview-priority-kv", () => ({
  usePreviewPriorityKv: (_profileId: number, body: PreviewPriorityKvRequest, enabled: boolean) => {
    previewBodies.push(body)
    previewAsked = enabled
    return { data: previewData, isError: previewFailed, isRefreshing: previewRefreshing }
  },
}))

const previewBodies: PreviewPriorityKvRequest[] = []
const lastPreview = () => previewBodies[previewBodies.length - 1]
let previewAsked = false
let previewData: PreviewPriorityKvResponse | undefined
let previewFailed = false
let previewRefreshing = false
const OLD_SNAPSHOT = {
  kv_resolved: "KV2",
  breakdown: { area_bonus: 0.25 },
  manual_override_reason: "Quản lý chọn",
} as unknown as AdmissionProfileResponse["priority_resolution_snapshot"]
const KV1 = { kv_resolved: "KV1", requires_manual_override: false, reason: null, area_bonus: 0.75 } as PreviewPriorityKvResponse
/** Máy chủ trả lời hồ sơ chưa khai trình độ của ngành CẦN trình độ. */
const LEVEL_NOT_SET = { ...KV1, kv_resolved: null, reason: "cultural_not_set", area_bonus: null } as PreviewPriorityKvResponse

/** Dải đầu trang, thẻ khu vực, thẻ tổng điểm (thẻ này chỉ mang trạng thái khi CHƯA có kết quả). */
const cards = () =>
  ["priority-header-banner", "engine-result-card", "priority-summary-total"].map((id) => screen.getByTestId(id))
const cardStates = () => cards().map((card) => card.getAttribute("data-state"))
const all = (state: string) => [state, state, state]

let form: UseFormReturn<AdmissionProfileUpdateInput>

// Trang cha không được biên dịch, như AdmissionDetailClient (xem AcademicHistoryTab.compiled.test.tsx).
function ProfilePage({
  savedLevel = "graduated_thcs",
  saved = {},
}: {
  savedLevel?: string | null
  saved?: Partial<AdmissionProfileResponse>
}) {
  "use no memo"
  const hostForm = useForm<AdmissionProfileUpdateInput>({
    defaultValues: {
      cultural_education_level: savedLevel,
      vocational_qualification: null,
      permanent_commune_code: "001",
      academic_history: [],
      priority_object_codes: [],
    } as unknown as AdmissionProfileUpdateInput,
  })
  React.useEffect(() => {
    form = hostForm
  }, [hostForm])
  const profile = {
    id: 1,
    status: "draft",
    version: 1,
    permissions: {},
    cultural_education_level: savedLevel,
    ...saved,
  } as unknown as AdmissionProfileResponse
  return (
    <FormProvider {...hostForm}>
      <PriorityTab form={hostForm} profile={profile} isEditable onNavigateToDocuments={() => {}} />
    </FormProvider>
  )
}

describe("PriorityTab sau khi biên dịch", () => {
  beforeEach(() => {
    previewBodies.length = 0
    previewData = undefined
    previewFailed = false
    previewRefreshing = false
  })

  it("đổi trình độ văn hoá ⇒ phần tính thử khu vực nhận giá trị mới", () => {
    render(<ProfilePage />)
    expect(lastPreview().cultural_education_level).toBe("graduated_thcs")
    act(() => {
      form.setValue("cultural_education_level", "graduated_thpt", { shouldDirty: true })
    })
    expect(lastPreview().cultural_education_level).toBe("graduated_thpt")
  })

  it("hồ sơ chưa lưu trình độ: vừa chọn và máy chủ tính ra khu vực ⇒ cả hai thẻ hết báo thiếu, không chờ lưu", () => {
    previewData = LEVEL_NOT_SET
    const { rerender } = render(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["missing", "missing", null])
    previewData = undefined
    act(() => {
      form.setValue("cultural_education_level", "graduated_thpt", { shouldDirty: true })
    })
    expect(cardStates()).toEqual(all("calculating"))

    previewData = KV1
    rerender(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["happy", "happy", null])
    expect(screen.getByTestId("engine-result-card")).toHaveTextContent("KV1")
  })

  it("ngành sơ cấp, hồ sơ nháp không có trình độ ⇒ vẫn hỏi máy chủ và hiện khu vực máy chủ tính ra", () => {
    previewData = KV1
    render(<ProfilePage savedLevel={null} />)
    expect(previewAsked).toBe(true)
    expect(cardStates()).toEqual(["happy", "happy", null])
    expect(screen.getByTestId("engine-result-card")).toHaveTextContent("KV1")
    expect(screen.getByTestId("priority-summary-amount")).toHaveTextContent("+0.75đ")
    expect(screen.getByTestId("dialog-current-kv")).toHaveTextContent("KV1")
  })

  it("hồ sơ nháp không có trình độ mà khu vực đã được ấn định tay ⇒ hiện ấn định còn hiệu lực", () => {
    previewData = {
      ...KV1,
      manual_override: { kv_resolved: "KV1", by_user_id: 7, reason: "Lớp tạo nguồn", audit_id: 1 },
      manual_override_refused_reason: null,
    }
    render(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["override", "override", null])
    expect(screen.getByTestId("engine-result-override-reason")).toHaveTextContent("Lớp tạo nguồn")
  })

  it.each([
    ["đang tính", "graduated_thcs", false, "calculating"],
    ["tính hỏng", "graduated_thcs", true, "unavailable"],
    ["chưa có trình độ, đang tính", null, false, "calculating"],
    ["chưa có trình độ, tính hỏng", null, true, "unavailable"],
  ])("hồ sơ nháp có ảnh chụp khu vực cũ, %s ⇒ không thẻ nào còn nói khu vực hay điểm cũ", (_case, level, failed, state) => {
    previewFailed = failed
    render(<ProfilePage savedLevel={level} saved={{ priority_resolution_snapshot: OLD_SNAPSHOT }} />)
    expect(cardStates()).toEqual(all(state))
    expect(screen.getByTestId("priority-tab-workbench")).not.toHaveTextContent(/KV2|0[.,]25|Quản lý chọn/)
  })

  it.each([
    ["máy tính ra", { kv_resolved: "KV2", breakdown: { area_bonus: 0.25 } }],
    ["ấn định tay", OLD_SNAPSHOT],
  ])("bỏ trình độ đã lưu, ảnh chụp cũ có khu vực %s ⇒ báo thiếu ngay dù phần tính thử còn đưa kết quả, đối tượng đã duyệt vẫn hiện", (_case, old) => {
    const snapshot = { ...old, ut_verified_bucket: { applied_code: "04", applied_rate: 1 } }
    previewData = KV1
    render(
      <ProfilePage saved={{ priority_resolution_snapshot: snapshot as AdmissionProfileResponse["priority_resolution_snapshot"] }} />,
    )
    expect(cardStates()).toEqual(["happy", "happy", null])
    act(() => {
      form.setValue("cultural_education_level", null, { shouldDirty: true })
    })
    // Gửi trống thì máy chủ tính theo trình độ ĐÃ LƯU, không phải theo ô vừa bỏ.
    expect(previewAsked).toBe(false)
    expect(cardStates()).toEqual(["missing", "missing", null])
    expect(screen.getByTestId("priority-tab-workbench")).not.toHaveTextContent(/KV[12]|0[.,][27]5|Quản lý chọn/)
    expect(screen.getByTestId("priority-header-banner")).toHaveTextContent("UT04")
    expect(screen.getByTestId("priority-summary-amount")).toHaveTextContent("+1.00đ")
  })

  it("hồ sơ nháp có ảnh chụp cũ ⇒ hộp ấn định tay so với khu vực đang tính thử", () => {
    previewData = KV1
    render(<ProfilePage saved={{ priority_resolution_snapshot: OLD_SNAPSHOT }} />)
    expect(screen.getByTestId("dialog-current-kv")).toHaveTextContent("KV1")
  })

  it("máy chủ đang tính lại ⇒ ba thẻ mờ đi tại chỗ, vẫn hiện kết quả", () => {
    previewData = KV1
    previewRefreshing = true
    render(<ProfilePage />)
    expect(cardStates()).toEqual(["happy", "happy", null])
    expect(screen.getByTestId("priority-tab-workbench")).toHaveAttribute("data-refreshing", "true")
    for (const card of cards()) expect(card).toHaveClass("group-data-[refreshing=true]/priority:opacity-60")
  })

  it("hồ sơ đã nộp ⇒ ba thẻ theo ảnh chụp đã chốt, không chờ phần tính thử", () => {
    render(<ProfilePage saved={{ status: "submitted", priority_resolution_snapshot: OLD_SNAPSHOT }} />)
    expect(cardStates()).toEqual(["override", "override", null])
    expect(screen.getByTestId("priority-summary-total")).toHaveTextContent("KV2")
    expect(screen.getByTestId("dialog-current-kv")).toHaveTextContent("KV2")
  })

  it.each([["graduated_thcs"], [null]])("xoá xã trên form (trình độ đã lưu: %s) ⇒ máy chủ được báo là ô trống, không tính theo xã đã lưu", (level) => {
    render(<ProfilePage savedLevel={level} saved={{ permanent_commune_code: "001" }} />)
    expect(lastPreview().permanent_commune_code).toBe("001")
    act(() => {
      form.setValue("permanent_commune_code", null, { shouldDirty: true })
    })
    expect(previewAsked).toBe(true)
    expect(lastPreview().permanent_commune_code).toBe("")
  })

  it("đổi quá trình học ⇒ phần tính thử nhận dòng mới", () => {
    render(<ProfilePage />)
    act(() => {
      form.setValue(
        "academic_history",
        [{ school_id: 1057, school_name: "Trường THPT Hồng Đức", level: "THPT", year_from: 2017, year_to: 2018, grade_to: 12, gpa: null }],
        { shouldDirty: true },
      )
    })
    expect(lastPreview().academic_history).toHaveLength(1)
  })

  it("tick đối tượng ưu tiên ⇒ thẻ minh chứng nhận mã ngay, không chờ lưu", () => {
    render(<ProfilePage />)
    act(() => {
      form.setValue("priority_object_codes", ["01"], { shouldDirty: true })
    })
    expect(screen.getByTestId("ut-codes")).toHaveTextContent("01")
  })
})
