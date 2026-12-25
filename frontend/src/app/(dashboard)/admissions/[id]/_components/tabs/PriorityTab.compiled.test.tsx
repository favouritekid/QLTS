/**
 * Tab "Trình độ & Ưu tiên" chạy QUA React Compiler như bản dựng production (project `react-compiler` ở
 * vitest.config.ts). Lỗi đã gặp: đổi trình độ hay tick đối tượng ưu tiên mà phần tính thử khu vực và thẻ minh
 * chứng đứng yên tới khi lưu. `PriorityTab.test.tsx` chạy mã chưa biên dịch nên không thấy.
 *
 * Dải đầu trang và thẻ khu vực là mã THẬT: chúng từng xét trình độ ĐÃ LƯU trước khi xem kết quả tính thử, nên
 * tab gửi đúng giá trị mới mà màn hình vẫn báo "Thiếu thông tin trình độ".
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
vi.mock("../priority/PrioritySummaryPanel", () => ({ PrioritySummaryPanel: () => null }))
vi.mock("../PriorityOverrideDialog", () => ({ PriorityOverrideDialog: () => null }))
vi.mock("../priority/UtEvidenceCards", () => ({
  UtEvidenceCards: ({ formCodes }: { formCodes?: string[] | null }) => (
    <output data-testid="ut-codes">{(formCodes ?? []).join(",")}</output>
  ),
}))
vi.mock("@/lib/hooks/use-preview-priority-kv", () => ({
  usePreviewPriorityKv: (_profileId: number, body: PreviewPriorityKvRequest) => {
    previewBodies.push(body)
    return { data: previewData, isError: previewFailed }
  },
}))

const previewBodies: PreviewPriorityKvRequest[] = []
const lastPreview = () => previewBodies[previewBodies.length - 1]
let previewData: PreviewPriorityKvResponse | undefined
let previewFailed = false
const KV1 = { kv_resolved: "KV1", requires_manual_override: false, reason: null, area_bonus: 0.75 } as PreviewPriorityKvResponse

const cardStates = () =>
  ["priority-header-banner", "engine-result-card"].map((id) => screen.getByTestId(id).getAttribute("data-state"))

let form: UseFormReturn<AdmissionProfileUpdateInput>

// Trang cha không được biên dịch, như AdmissionDetailClient (xem AcademicHistoryTab.compiled.test.tsx).
function ProfilePage({ savedLevel = "graduated_thcs" }: { savedLevel?: string | null }) {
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
    const { rerender } = render(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["missing", "missing"])
    act(() => {
      form.setValue("cultural_education_level", "graduated_thpt", { shouldDirty: true })
    })
    // Máy chủ chưa trả lời: giữ nguyên, không nháy sang "Cần xác minh thủ công".
    expect(cardStates()).toEqual(["missing", "missing"])

    previewData = KV1
    rerender(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["happy", "happy"])
    expect(screen.getByTestId("engine-result-card")).toHaveTextContent("KV1")
  })

  it("hồ sơ chưa lưu trình độ: vừa chọn mà lượt tính thử hỏng ⇒ không báo thiếu trình độ đã chọn", () => {
    const { rerender } = render(<ProfilePage savedLevel={null} />)
    act(() => {
      form.setValue("cultural_education_level", "graduated_thpt", { shouldDirty: true })
    })
    expect(cardStates()).toEqual(["missing", "missing"])

    previewFailed = true
    rerender(<ProfilePage savedLevel={null} />)
    expect(cardStates()).toEqual(["ambiguous", "ambiguous"])
  })

  it.each([
    ["phần tính thử còn giữ kết quả cũ", KV1, "happy"],
    ["phần tính thử chưa có kết quả", undefined, "ambiguous"],
  ])("bỏ trình độ đã lưu, %s ⇒ hai thẻ báo thiếu ngay", (_case, preview, before) => {
    previewData = preview
    render(<ProfilePage />)
    expect(cardStates()).toEqual([before, before])
    act(() => {
      form.setValue("cultural_education_level", null, { shouldDirty: true })
    })
    expect(cardStates()).toEqual(["missing", "missing"])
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
