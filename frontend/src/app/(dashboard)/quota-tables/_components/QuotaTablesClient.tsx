"use client"

/**
 * GĐ2-F1 — trang "Bảng chỉ tiêu năm". Máy chủ là chốt, không kiểm vai ở đây: GĐ2-C C2 mở GET cho Ban thư ký (Admin + Quản lý / Cán bộ
 * được gán Thư ký Hội đồng); người chưa được gán ⇒ 404 thân chung của cổng ⇒ trang báo lỗi. Năm chưa có bảng ⇒ 404 mang mã riêng
 * `quota_table_not_found` (rà hợp nhất 23-11 H4 — không suy từ mã HTTP) ⇒ báo "chưa có bảng"; nút tạo (PUT `version` 0) CHỈ khi
 * thân 404 có `available_actions` chứa `create`. Nút Sửa / Khoá / Mở khoá theo `available_actions` của bảng.
 */
import { useMemo, useState } from "react"

import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { readApiError } from "@/lib/error-handler"
import { useQuotaTableAccess } from "@/hooks/useQuotaTableAccess"
import { useSessionIdentity } from "@/hooks/useSessionIdentity"
import { useQuotaTable } from "@/lib/hooks/use-quota-tables"
import { draftFromTable, memberLabel } from "@/lib/quota-tables/draft"
import { chooseInitialYear, yearWindow } from "@/lib/quota-tables/initial-year"
import { describeQuotaTableError, isQuotaTableNotFound, serverAllows } from "@/lib/quota-tables/messages"
import { parseYearAcademicInfos, type QuotaYearAcademicInfo } from "@/lib/zod/quota-tables"

import { QuotaTableEditor, type MemberOption } from "./QuotaTableEditor"
import { QuotaTableView } from "./QuotaTableView"

/**
 * Danh sách "thêm ngành" + giá trị điền sẵn — CHỈ từ học vụ máy chủ trả KÈM dấu chỉ tiêu (GET bảng; năm chưa có bảng: thân 404),
 * cùng một lần đọc với dấu (Codex lượt 3, rà độc lập). Không lấy từ danh mục học vụ (`["academic-infos"]`): bộ đệm ấy có thể cũ
 * hơn dấu ⇒ điền chỉ tiêu cũ rồi lưu với dấu mới ⇒ máy chủ nhận ⇒ ghi đè im lặng chỉ tiêu người khác vừa sửa. Chỉ lọc để hiển thị
 * (bỏ học vụ đã xoá mềm) — không quyết định ai được vào bảng (máy chủ kiểm).
 */
export function buildMemberOptions(infos: QuotaYearAcademicInfo[]): MemberOption[] {
  return infos
    .filter((i) => !i.is_deleted)
    .map((i) => ({
      offering_academic_info_id: i.offering_academic_info_id,
      label: memberLabel(i),
      annual_admission_quota: i.annual_admission_quota,
    }))
    .sort((a, b) => a.label.localeCompare(b.label, "vi"))
}

/**
 * Lượt L2 §2.12: năm mở mặc định theo năm MÁY CHỦ đang xét (`useQuotaTableAccess`), quyết ở MỘT hàm thuần
 * `chooseInitialYear`. Chưa có câu trả lời ⇒ khung chờ, KHÔNG dựng phần bảng ⇒ không request `…/quota-tables/<năm>` nào
 * (tránh hỏi năm trình duyệt rồi đổi). Năm đã chọn được GIỮ cho người hiện hành (làm mới nền của API năm lỗi về sau không
 * nhảy năm, không mất bản đang sửa); đổi người ⇒ chọn lại. Người = danh tính DUY NHẤT `useSessionIdentity` (cùng người với
 * menu + API năm — Codex L2 lượt 1 Q1); trước cổng hydrate chưa chọn (không dựng bảng dưới người rỗng rồi dựng lại).
 */
export function QuotaTablesClient({ initialYear }: { initialYear?: number }) {
  const access = useQuotaTableAccess({ enabled: initialYear === undefined })
  const {
    hydrated,
    keyPart: [who, role],
  } = useSessionIdentity()
  const person = `${who ?? ""}|${role ?? ""}`
  const [browserYear] = useState(() => new Date().getFullYear())
  const [chosen, setChosen] = useState<{ person: string; year: number; windowBase: number } | null>(null)

  let current = chosen !== null && chosen.person === person ? chosen : null
  if (current === null && hydrated) {
    const choice = chooseInitialYear(initialYear, access, browserYear)
    if (choice.kind === "year") {
      current = { person, year: choice.year, windowBase: choice.windowBase }
      setChosen(current)
    }
  }

  if (current === null) {
    return (
      <div className="container mx-auto space-y-6 p-6">
        <h1 className="text-2xl font-semibold">Bảng chỉ tiêu năm</h1>
        <p role="status" className="text-sm text-muted-foreground" data-testid="cho-nam-bang-chi-tieu">
          Đang tải bảng chỉ tiêu…
        </p>
      </div>
    )
  }
  return (
    <QuotaTablesForYear
      key={`${current.person}#${current.year}`}
      startYear={current.year}
      windowBase={current.windowBase}
    />
  )
}

/** Dấu chỉ tiêu + học vụ của thân 404 LÚC MỞ soạn bảng mới. */
interface CreateSnapshot {
  fingerprint: string
  infos: QuotaYearAcademicInfo[]
}

function QuotaTablesForYear({ startYear, windowBase }: { startYear: number; windowBase: number }) {
  const [year, setYear] = useState<number>(startYear)
  const [mode, setMode] = useState<"view" | "edit">("view")
  // Đang soạn bảng MỚI: giữ ảnh thân 404 lúc mở. Truy vấn chưa có dữ liệu mà tải lại (lưu bị từ chối, vừa có mạng lại) thì
  // React Query xoá lỗi 404 trong lúc chờ ⇒ nếu dựa vào `canCreate`, trình soạn bị tháo, mất bản nháp lẫn khung lỗi.
  const [creating, setCreating] = useState<CreateSnapshot | null>(null)
  const closeEditor = () => {
    setMode("view")
    setCreating(null)
  }
  const yearOptions = yearWindow(windowBase)
  const table = useQuotaTable(year)

  const err = table.error ? readApiError(table.error) : null
  // 404 "năm chưa có bảng" = mã riêng của máy chủ; 404 của cổng Thư ký (chưa được gán) KHÔNG có mã ấy ⇒ rơi vào khối lỗi.
  const noTable = isQuotaTableNotFound(err)
  // Nút "Tạo bảng" theo cờ máy chủ trong thân 404 — người xem không ghi được (Thư ký) ⇒ không nút.
  const canCreate = noTable && serverAllows(err?.data?.available_actions, "create")
  const data = table.data ?? null
  // GĐ2-F1: năm chưa có bảng — máy chủ vẫn trả dấu chỉ tiêu trong thân 404 để tạo bảng (version 0) không đè chỉ tiêu ai vừa sửa.
  const noTableFingerprint =
    noTable && typeof err?.data?.quota_fingerprint === "string" ? err.data.quota_fingerprint : ""
  // Học vụ của năm CÙNG ảnh với dấu: bảng có (200) ⇒ `academic_infos` của bảng; năm chưa có bảng ⇒ `academic_infos` trong thân 404.
  const noTableInfos = noTable ? err?.data?.academic_infos : undefined
  const snapshotInfos = useMemo(
    () => creating?.infos ?? (data ? data.academic_infos : parseYearAcademicInfos(noTableInfos)),
    [creating, data, noTableInfos],
  )

  const options = useMemo(() => buildMemberOptions(snapshotInfos), [snapshotInfos])
  const labels = useMemo(() => {
    const m = new Map<number, string>()
    for (const o of options) m.set(o.offering_academic_info_id, o.label)
    for (const g of data?.groups ?? []) for (const x of g.members) m.set(x.offering_academic_info_id, memberLabel(x))
    return m
  }, [options, data])
  const labelOf = (id: number) => labels.get(id) ?? `Học vụ #${id}`

  return (
    <div className="container mx-auto space-y-6 p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Bảng chỉ tiêu năm</h1>
          <p className="text-sm text-muted-foreground">
            Nhóm ngành, trần chỉ tiêu nhóm và chỉ tiêu năm của từng ngành. Khoá bảng trước khi xét tuyển; mở khoá phải có
            lý do.
          </p>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="nam-bang-chi-tieu" className="text-xs text-muted-foreground">
            Năm tuyển sinh
          </label>
          <Select
            value={String(year)}
            onValueChange={(v) => {
              setYear(Number(v))
              closeEditor()
            }}
            disabled={mode === "edit"}
          >
            <SelectTrigger id="nam-bang-chi-tieu" className="w-[120px]">
              <SelectValue placeholder="Năm" />
            </SelectTrigger>
            <SelectContent>
              {yearOptions.map((y) => (
                <SelectItem key={y} value={String(y)}>
                  {y}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {table.isLoading && <p className="text-sm text-muted-foreground">Đang tải bảng chỉ tiêu…</p>}

      {err && !noTable && (
        <p role="alert" className="text-sm text-destructive" data-testid="loi-tai-bang">
          {describeQuotaTableError(table.error, { action: "view", year, labelOf })}
        </p>
      )}

      {mode === "edit" && (creating || data) && (
        <QuotaTableEditor
          year={year}
          version={creating ? 0 : (data?.version ?? 0)}
          quotaFingerprint={creating?.fingerprint ?? data?.quota_fingerprint ?? ""}
          initialGroups={creating ? [] : draftFromTable(data)}
          options={options}
          labelOf={labelOf}
          onCancel={closeEditor}
          onSaved={closeEditor}
        />
      )}

      {mode === "view" && noTable && (
        <div className="space-y-3 rounded-md border border-dashed p-4" data-testid="chua-co-bang">
          <p className="text-sm">Năm {year} chưa có bảng chỉ tiêu.</p>
          {canCreate && (
            <Button
              onClick={() => {
                // Dấu và học vụ PHẢI từ cùng một thân 404, không từ bảng còn trong cache.
                setCreating({ fingerprint: noTableFingerprint, infos: parseYearAcademicInfos(noTableInfos) })
                setMode("edit")
              }}
              data-testid="nut-tao-bang"
            >
              Tạo bảng chỉ tiêu năm {year}
            </Button>
          )}
        </div>
      )}

      {mode === "view" && data && <QuotaTableView table={data} labelOf={labelOf} onEdit={() => setMode("edit")} />}
    </div>
  )
}
