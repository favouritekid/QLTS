"use client"

import { useState, type ReactNode } from "react"
import { AlertTriangle, Download, Loader2, RefreshCw } from "lucide-react"

import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { downloadReviewMembers, type ReviewMemberFilterParams } from "@/lib/api/review-sessions"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useReviewMembers } from "@/lib/hooks/use-review-sessions"
import {
  COUNT_BOXES,
  EXPORT_ALL,
  EXPORT_FILTERED,
  EXPORT_IGNORES_SEARCH,
  LIST_FREEZE_FIRST_NOTE,
  LIST_MEMBERS_EMPTY,
  LIST_MEMBERS_EMPTY_READONLY,
  LIST_NO_SEAT_NOTE,
  LIST_NOT_ADMITTED_NOTE,
  looksLikePersonalNumber,
  RESULT_FILTERS,
  SEARCH_FROZEN,
  SEARCH_PERSONAL_NUMBER,
} from "@/lib/review-sessions/member-messages"
import { decisionSourceLabel } from "@/lib/review-selections/messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import { downloadBlob } from "@/lib/utils/download-blob"
import { MEMBER_PAGE_SIZE_DEFAULT, MEMBER_QUERY_MAX_LENGTH, type ReviewMember } from "@/lib/zod/review-sessions"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

const SELECT_CLASS = "h-10 w-full rounded-md border border-border bg-card px-2 text-sm md:h-9"

/** Bộ lọc của bảng — do màn cha giữ (sống qua lúc trang tải lại lỗi). Không lên URL (`q` có thể là họ tên). */
export interface MemberFilters {
  result: string
  /** nhóm xử lý đang chọn: giữ cả nhãn máy chủ để ô chọn không trống trong lúc tải */
  ownerGroup: { code: string; label: string } | null
  q: string
  page: number
}

export const EMPTY_MEMBER_FILTERS: MemberFilters = { result: "", ownerGroup: null, q: "", page: 1 }

/** Hai ô lọc đi trên URL (M1, M3) — chữ tìm KHÔNG nằm ở đây. */
function filterParams(f: MemberFilters): ReviewMemberFilterParams {
  return { result: f.result || undefined, owner_group: f.ownerGroup?.code }
}

/** Nhãn nhóm xử lý của một em — mỗi nhóm một lần, theo thứ tự mục máy chủ trả. */
function ownerLabels(m: ReviewMember): string[] {
  return Array.from(new Set([...m.issues, ...m.warnings].map((i) => i.owner_group_label)))
}

/**
 * S1 — bảng kiểm của lần xét `list` (M1 + tải M3), theo phác thảo owner: số đạt / tổng, bốn ô đếm bấm để lọc, bảng "Hồ sơ · Kết quả ·
 * Kết quả cuối · Còn thiếu gì · Ai xử lý · Chi tiết" (màn hẹp: "Kết quả cuối" gộp vào "Kết quả", "Ai xử lý" vào "Còn thiếu gì"), tìm, lọc, phân trang.
 *
 * Thin client: mọi số (`passed_total`, `counts`, `member_count` của nhóm), câu, băng `notice`, `can_export` là của máy chủ. Tải lỗi
 * ⇒ hiện LỖI, không vẽ số / dòng cũ. Thanh lọc luôn ở trên màn (đổi bộ lọc = đổi khoá truy vấn ⇒ "đang tải" chỉ ở phần dữ liệu).
 */
export function MemberListSection({
  sessionId,
  filters,
  onFiltersChange,
  canAdd,
  busy,
  onOpenMember,
}: {
  sessionId: number
  filters: MemberFilters
  onFiltersChange: (next: MemberFilters) => void
  /** máy chủ có cho `edit_members` không ⇒ có nút thêm em (câu khi danh sách rỗng) và có việc "chốt danh sách trước" để dặn */
  canAdd: boolean
  /** lần xét đang tải lại ⇒ nút "Dán danh sách" khoá tạm ⇒ câu khi danh sách rỗng không bảo bấm nó */
  busy: boolean
  onOpenMember: (memberId: number) => void
}) {
  const [search, setSearch] = useState(filters.q)
  const [searchBlocked, setSearchBlocked] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)
  const q = useReviewMembers(sessionId, {
    ...filterParams(filters),
    q: filters.q || undefined,
    page: filters.page,
    page_size: MEMBER_PAGE_SIZE_DEFAULT,
  })
  const data = q.isError ? undefined : q.data
  const filtered = filters.result !== "" || filters.ownerGroup !== null
  const setFilter = (patch: Partial<MemberFilters>) => onFiltersChange({ ...filters, ...patch, page: patch.page ?? 1 })

  /** `button`: chữ trên nút vừa bấm */
  const download = async (button: string, params: ReviewMemberFilterParams) => {
    setExporting(true)
    setExportError(null)
    try {
      const file = await downloadReviewMembers(sessionId, params)
      downloadBlob(file.blob, file.filename)
    } catch (error) {
      setExportError(describeReviewSessionError(error, "read", button).message)
    } finally {
      setExporting(false)
    }
  }

  const groups: { code: string; label: string; member_count: number | null }[] =
    data?.owner_groups ?? (filters.ownerGroup ? [{ ...filters.ownerGroup, member_count: null }] : [])

  let body: ReactNode
  if (q.isError) {
    const error = describeReviewSessionError(q.error, "read")
    const message = error.kind === "frozen" && filters.q !== "" ? SEARCH_FROZEN : error.message
    body = <ReviewErrorAlert testId="ds-em-loi" message={message} />
  } else if (!data) {
    body = (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="ds-em-dang-tai">
        <Loader2 className="h-4 w-4 animate-spin" /> Đang tải danh sách hồ sơ…
      </p>
    )
  } else if (data.member_count === 0) {
    body = (
      <p className="text-sm text-muted-foreground" data-testid="ds-em-rong">
        {canAdd && !busy ? LIST_MEMBERS_EMPTY : LIST_MEMBERS_EMPTY_READONLY}
      </p>
    )
  } else if (data.items.length === 0) {
    body = (
      <div className="space-y-2 text-sm" data-testid="ds-em-khong-dong">
        <p>Không có hồ sơ nào khớp bộ lọc ở trang này.</p>
        {filters.page > 1 && data.total_pages > 0 ? (
          <Button variant="outline" size="sm" onClick={() => setFilter({ page: data.total_pages })}>
            Về trang cuối
          </Button>
        ) : null}
      </div>
    )
  } else {
    body = (
      <Table data-testid="ds-em">
        <TableHeader>
          <TableRow>
            <TableHead>Hồ sơ</TableHead>
            <TableHead>Kết quả</TableHead>
            <TableHead className="hidden md:table-cell">Kết quả cuối</TableHead>
            <TableHead>Còn thiếu gì</TableHead>
            <TableHead className="hidden md:table-cell">Ai xử lý</TableHead>
            <TableHead>Chi tiết</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.items.map((m) => {
            const owners = ownerLabels(m)
            const source = decisionSourceLabel(m.decision_source)
            return (
              <TableRow key={m.member_id} data-testid={`em-${m.member_id}`}>
                <TableCell>
                  <span className="block font-medium">{m.full_name}</span>
                  <span className="block text-xs text-muted-foreground">{m.profile_code}</span>
                </TableCell>
                <TableCell data-testid={`em-${m.member_id}-ket-qua`}>
                  <Badge variant="outline">{m.result_label}</Badge>
                  <span className="mt-1 block text-xs text-muted-foreground md:hidden">
                    Kết quả cuối: {m.outcome_label ?? "—"}
                    {source !== null ? ` · ${source}` : ""}
                  </span>
                </TableCell>
                <TableCell className="hidden md:table-cell" data-testid={`em-${m.member_id}-cuoi`}>
                  <span className="block">{m.outcome_label ?? "—"}</span>
                  {source !== null ? <span className="block text-xs text-muted-foreground">{source}</span> : null}
                </TableCell>
                <TableCell data-testid={`em-${m.member_id}-thieu`}>
                  {m.issues.length === 0 && m.warnings.length === 0 ? (
                    "—"
                  ) : (
                    <ul className="space-y-1">
                      {m.issues.map((i, n) => (
                        <li key={`i-${i.code}-${n}`}>
                          {i.text}
                          {i.detail !== null ? <span className="block text-xs text-muted-foreground">{i.detail}</span> : null}
                        </li>
                      ))}
                      {m.warnings.map((w, n) => (
                        <li key={`w-${w.code}-${n}`}>
                          <span className="font-medium">Cảnh báo:</span> {w.text}
                          {w.detail !== null ? <span className="block text-xs text-muted-foreground">{w.detail}</span> : null}
                        </li>
                      ))}
                    </ul>
                  )}
                  {owners.length ? (
                    <span className="mt-1 block text-xs text-muted-foreground md:hidden">Xử lý: {owners.join(", ")}</span>
                  ) : null}
                </TableCell>
                <TableCell className="hidden md:table-cell" data-testid={`em-${m.member_id}-nhom`}>
                  {owners.length ? owners.join(", ") : "—"}
                </TableCell>
                <TableCell>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => onOpenMember(m.member_id)}
                    aria-label={`Chi tiết hồ sơ ${m.profile_code} — ${m.full_name}`}
                    data-testid={`em-${m.member_id}-chi-tiet`}
                  >
                    Xem
                  </Button>
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    )
  }

  return (
    <section className="space-y-3 rounded-md border p-4" aria-labelledby="ds-em-tieu-de" data-testid="bang-kiem-danh-sach">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="ds-em-tieu-de" className="text-lg font-semibold">
            Danh sách hồ sơ
          </h2>
          {data ? (
            <p className="text-sm text-muted-foreground" data-testid="ds-em-luot">
              {data.run ? `Kiểm lúc ${formatDateTimeVN(data.run.finished_at)} (lượt #${data.run.id})` : "Chưa kiểm"} ·{" "}
              {data.member_count}/{data.member_limit} hồ sơ · đã bỏ {data.removed_count}
            </p>
          ) : null}
        </div>
        {data ? (
          <div className="min-w-48 space-y-1 text-sm">
            <p>
              Đạt bước kiểm hồ sơ:{" "}
              <strong data-testid="so-dat">
                {data.passed_total === null ? "—" : `${data.passed_total} / ${data.member_count}`}
              </strong>
            </p>
            {data.passed_total !== null && data.member_count > 0 ? (
              <progress
                className="h-2 w-full"
                value={data.passed_total}
                max={data.member_count}
                aria-label="Số hồ sơ đạt bước kiểm"
              />
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="text-sm text-muted-foreground">
        <p>{LIST_NO_SEAT_NOTE}</p>
        <p>{LIST_NOT_ADMITTED_NOTE}</p>
        {canAdd ? <p>{LIST_FREEZE_FIRST_NOTE}</p> : null}
      </div>

      {data?.notice ? (
        <Alert data-testid="ds-em-thong-bao">
          <AlertTriangle className="h-4 w-4" />
          <AlertDescription>{data.notice}</AlertDescription>
        </Alert>
      ) : null}

      <div className="grid grid-cols-2 gap-2 md:grid-cols-4" role="group" aria-label="Lọc theo kết quả">
        {COUNT_BOXES.map((box) => {
          const pressed = filters.result === box.value
          return (
            <Button
              key={box.value}
              type="button"
              variant={pressed ? "default" : "outline"}
              aria-pressed={pressed}
              className="h-auto flex-col items-start py-2"
              onClick={() => setFilter({ result: pressed ? "" : box.value })}
              data-testid={`o-dem-${box.value}`}
            >
              <span className="text-xs">{box.label}</span>
              <span className="text-xl font-semibold">{data ? data.counts[box.value] : "…"}</span>
            </Button>
          )
        })}
      </div>

      <form
        className="flex flex-wrap items-end gap-3"
        role="search"
        aria-label="Lọc hồ sơ"
        onSubmit={(e) => {
          e.preventDefault()
          const text = search.trim()
          const blocked = looksLikePersonalNumber(text)
          setSearchBlocked(blocked)
          if (!blocked) setFilter({ q: text })
        }}
      >
        <div className="w-full space-y-1 sm:w-64">
          <Label htmlFor="em-tim">Tìm tên hoặc mã hồ sơ</Label>
          <Input
            id="em-tim"
            data-testid="em-tim"
            value={search}
            maxLength={MEMBER_QUERY_MAX_LENGTH}
            autoComplete="off"
            aria-invalid={searchBlocked}
            aria-describedby={searchBlocked ? "em-tim-loi" : undefined}
            onChange={(e) => {
              setSearch(e.target.value)
              setSearchBlocked(false)
            }}
          />
        </div>
        <Button type="submit" variant="outline" data-testid="em-tim-nut">
          Tìm
        </Button>
        {/* Dòng riêng, KHÔNG nằm trong cột ô tìm: hàng canh đáy nên câu dài trong cột đẩy ô nhập lệch khỏi nút. Màn hẹp: ngay dưới
            nút; từ `sm`: xuống cuối, dưới cả hàng lọc. */}
        {searchBlocked ? (
          <p
            id="em-tim-loi"
            role="alert"
            className="w-full text-sm text-destructive sm:order-last"
            data-testid="em-tim-loi"
          >
            {SEARCH_PERSONAL_NUMBER}
          </p>
        ) : null}
        <div className="w-full space-y-1 sm:w-48">
          <Label htmlFor="em-loc-ket-qua">Kết quả</Label>
          <select
            id="em-loc-ket-qua"
            data-testid="em-loc-ket-qua"
            className={SELECT_CLASS}
            value={filters.result}
            onChange={(e) => setFilter({ result: e.target.value })}
          >
            <option value="">Tất cả kết quả</option>
            {RESULT_FILTERS.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </div>
        <div className="w-full space-y-1 sm:w-56">
          <Label htmlFor="em-loc-nhom">Ai xử lý</Label>
          <select
            id="em-loc-nhom"
            data-testid="em-loc-nhom"
            className={SELECT_CLASS}
            value={filters.ownerGroup?.code ?? ""}
            onChange={(e) => {
              const g = groups.find((x) => x.code === e.target.value)
              setFilter({ ownerGroup: g ? { code: g.code, label: g.label } : null })
            }}
          >
            <option value="">Tất cả nhóm xử lý</option>
            {groups.map((g) => (
              <option key={g.code} value={g.code}>
                {g.member_count === null ? g.label : `${g.label} (${g.member_count})`}
              </option>
            ))}
          </select>
        </div>
        <Button type="button" variant="ghost" onClick={() => void q.refetch()} disabled={q.isFetching} data-testid="ds-em-tai-lai">
          <RefreshCw className="mr-1 h-4 w-4" />
          Tải lại
        </Button>
      </form>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={!data?.can_export || exporting}
          onClick={() => void download(EXPORT_ALL, {})}
          data-testid="tai-toan-bo"
        >
          <Download className="mr-1 h-4 w-4" />
          {EXPORT_ALL}
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={!data?.can_export || exporting || !filtered}
          onClick={() => void download(EXPORT_FILTERED, filterParams(filters))}
          data-testid="tai-theo-loc"
        >
          <Download className="mr-1 h-4 w-4" />
          {EXPORT_FILTERED}
        </Button>
        {exporting ? <Loader2 className="h-4 w-4 animate-spin" aria-label="Đang tải tệp" /> : null}
        {data && !data.can_export && data.export_blocked_text !== null ? (
          <span className="text-sm text-muted-foreground" data-testid="tai-bi-khoa">
            {data.export_blocked_text}
          </span>
        ) : null}
        {data?.can_export && filters.q !== "" ? (
          <span className="text-sm text-muted-foreground" data-testid="tai-khong-theo-tim">
            {EXPORT_IGNORES_SEARCH}
          </span>
        ) : null}
      </div>
      {exportError !== null ? <ReviewErrorAlert testId="tai-loi" message={exportError} /> : null}

      {body}

      {data && data.total_pages > 1 ? (
        <div className="flex flex-wrap items-center justify-end gap-2 text-sm" data-testid="ds-em-phan-trang">
          <span>{data.total} hồ sơ khớp</span>
          <Button
            variant="outline"
            size="sm"
            disabled={filters.page <= 1}
            onClick={() => setFilter({ page: filters.page - 1 })}
            data-testid="em-trang-truoc"
          >
            Trang trước
          </Button>
          <span data-testid="em-trang-hien-tai">
            Trang {data.page} / {data.total_pages}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={filters.page >= data.total_pages}
            onClick={() => setFilter({ page: filters.page + 1 })}
            data-testid="em-trang-sau"
          >
            Trang sau
          </Button>
        </div>
      ) : null}
    </section>
  )
}
