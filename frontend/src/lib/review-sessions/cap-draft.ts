/**
 * Bản soạn "số em theo Quyết định": hàm thuần dựng dòng, kiểm ô và gom thân `PUT …/caps` (thay TOÀN BỘ).
 *
 * Bản soạn chỉ giữ THỨ NGƯỜI DÙNG ĐÃ SỬA; ô và dòng chưa đụng tới đọc từ bản `caps` mới nhất. Nhờ vậy số người khác vừa thêm vẫn
 * hiện ra sau khi tải lại và được gửi lại nguyên, không bị xoá lặng lẽ.
 */
import { codePointLength } from "@/lib/zod/review-common"
import {
  CAP_LABEL_MAX_LENGTH,
  CAP_MAX,
  type CapIn,
  type CapsPutBody,
  type PaperOnlyIn,
  type ReviewCaps,
} from "@/lib/zod/review-outcome"
import type { MajorRef } from "@/lib/zod/review-decision"

export interface PaperText {
  label: string
  count: string
}

export interface CapDraft {
  /** `session_version` của bản `caps` lúc mở bản soạn — gửi đúng số này, người khác sửa xen vào thì máy chủ từ chối */
  baseVersion: number
  /** ô số người dùng đã gõ, theo `offering_academic_info_id` */
  typed: Readonly<Record<number, string>>
  /** ngành thêm tay từ `other_majors` */
  added: readonly number[]
  /** dòng theo tên đang có mà người dùng đã sửa, khoá = tên đang lưu */
  paperEdits: Readonly<Record<string, PaperText>>
  /** tên các dòng theo tên người dùng đã xoá */
  paperRemoved: readonly string[]
  /** dòng theo tên người dùng thêm mới */
  paperAdded: readonly (PaperText & { key: number })[]
  nextKey: number
  /** vừa bị từ chối vì lần xét đã được sửa ở nơi khác */
  staleConflict: boolean
}

export function newCapDraft(version: number): CapDraft {
  return {
    baseVersion: version,
    typed: {},
    added: [],
    paperEdits: {},
    paperRemoved: [],
    paperAdded: [],
    nextKey: 1,
    staleConflict: false,
  }
}

// ───────────────────────────── kiểm ô ─────────────────────────────
export type CapInput = { kind: "empty" } | { kind: "ok"; value: number } | { kind: "invalid" }

export function parseCap(raw: string): CapInput {
  const s = raw.trim()
  if (s === "") return { kind: "empty" }
  if (!/^[0-9]+$/.test(s)) return { kind: "invalid" }
  const value = Number(s)
  return value <= CAP_MAX ? { kind: "ok", value } : { kind: "invalid" }
}

/** Cách so tên: gộp khoảng trắng, không phân biệt hoa thường (máy chủ vẫn là chốt). */
export function normalizeLabel(label: string): string {
  return label.normalize("NFC").trim().replace(/\s+/g, " ").toLocaleLowerCase("vi")
}

// ───────────────────────────── dòng hiển thị ─────────────────────────────
export interface CapDraftRow {
  major: MajorRef
  text: string
  /** `null` = ngành thêm tay, chưa có dòng ở máy chủ */
  counts: { inList: number; removed: number } | null
  /** gỡ được (ngành thêm tay) */
  removable: boolean
}

export function capDraftRows(caps: ReviewCaps, draft: CapDraft): CapDraftRow[] {
  const rows: CapDraftRow[] = caps.rows.map((r) => ({
    major: r,
    text: draft.typed[r.offering_academic_info_id] ?? (r.max_admissions === null ? "" : String(r.max_admissions)),
    counts: { inList: r.in_list, removed: r.removed_counted },
    removable: false,
  }))
  for (const m of caps.other_majors) {
    const id = m.offering_academic_info_id
    if (!draft.added.includes(id) && draft.typed[id] === undefined) continue
    rows.push({ major: m, text: draft.typed[id] ?? "", counts: null, removable: true })
  }
  return rows
}

/** Ngành còn chọn thêm được. */
export function addableMajors(caps: ReviewCaps, draft: CapDraft): MajorRef[] {
  const shown = new Set(capDraftRows(caps, draft).map((r) => r.major.offering_academic_info_id))
  return caps.other_majors.filter((m) => !shown.has(m.offering_academic_info_id))
}

export interface PaperDraftRow extends PaperText {
  /** khoá ổn định của dòng trên màn */
  id: string
  source: { kind: "saved"; name: string } | { kind: "new"; key: number }
  fromRemovedMajor: boolean
}

export function paperDraftRows(caps: ReviewCaps, draft: CapDraft): PaperDraftRow[] {
  const rows: PaperDraftRow[] = []
  const saved = new Set<string>()
  for (const p of caps.paper_only) {
    saved.add(p.major_label)
    if (draft.paperRemoved.includes(p.major_label)) continue
    const own = draft.paperEdits[p.major_label]
    rows.push({
      id: `luu:${p.major_label}`,
      source: { kind: "saved", name: p.major_label },
      label: own?.label ?? p.major_label,
      count: own?.count ?? String(p.max_admissions),
      fromRemovedMajor: p.from_removed_major,
    })
  }
  // Dòng đã sửa mà người khác vừa xoá: giữ chữ đã gõ.
  for (const [name, own] of Object.entries(draft.paperEdits)) {
    if (saved.has(name) || draft.paperRemoved.includes(name)) continue
    rows.push({ id: `luu:${name}`, source: { kind: "saved", name }, ...own, fromRemovedMajor: false })
  }
  for (const a of draft.paperAdded) {
    rows.push({ id: `moi:${a.key}`, source: { kind: "new", key: a.key }, label: a.label, count: a.count, fromRemovedMajor: false })
  }
  return rows
}

// ───────────────────────────── sửa bản soạn ─────────────────────────────
export function setCapText(draft: CapDraft, id: number, text: string): CapDraft {
  return { ...draft, typed: { ...draft.typed, [id]: text } }
}

export function addMajor(draft: CapDraft, id: number): CapDraft {
  return draft.added.includes(id) ? draft : { ...draft, added: [...draft.added, id] }
}

export function removeMajor(draft: CapDraft, id: number): CapDraft {
  const typed = { ...draft.typed }
  delete typed[id]
  return { ...draft, typed, added: draft.added.filter((x) => x !== id) }
}

export function addPaperRow(draft: CapDraft): CapDraft {
  return {
    ...draft,
    paperAdded: [...draft.paperAdded, { key: draft.nextKey, label: "", count: "" }],
    nextKey: draft.nextKey + 1,
  }
}

export function setPaperRow(draft: CapDraft, row: PaperDraftRow, patch: Partial<PaperText>): CapDraft {
  const text: PaperText = { label: patch.label ?? row.label, count: patch.count ?? row.count }
  const source = row.source
  if (source.kind === "saved") return { ...draft, paperEdits: { ...draft.paperEdits, [source.name]: text } }
  return { ...draft, paperAdded: draft.paperAdded.map((a) => (a.key === source.key ? { key: a.key, ...text } : a)) }
}

export function removePaperRow(draft: CapDraft, row: PaperDraftRow): CapDraft {
  const source = row.source
  if (source.kind === "new") return { ...draft, paperAdded: draft.paperAdded.filter((a) => a.key !== source.key) }
  const paperEdits = { ...draft.paperEdits }
  delete paperEdits[source.name]
  return { ...draft, paperEdits, paperRemoved: [...draft.paperRemoved, source.name] }
}

// ───────────────────────────── kiểm + thân gửi ─────────────────────────────
export type PaperError = "label_missing" | "label_too_long" | "count_missing" | "count_invalid" | "duplicate"

export interface CapsPlan {
  body: CapsPutBody
  invalidMajorIds: number[]
  /** theo `PaperDraftRow.id` */
  paperErrors: Record<string, PaperError>
  valid: boolean
}

export function buildCapsPlan(caps: ReviewCaps, draft: CapDraft, version: number): CapsPlan {
  const list: CapIn[] = []
  const invalidMajorIds: number[] = []
  for (const row of capDraftRows(caps, draft)) {
    const id = row.major.offering_academic_info_id
    const v = parseCap(row.text)
    if (v.kind === "invalid") invalidMajorIds.push(id)
    else if (v.kind === "ok") list.push({ offering_academic_info_id: id, max_admissions: v.value })
  }
  list.sort((a, b) => a.offering_academic_info_id - b.offering_academic_info_id)

  const paper: PaperOnlyIn[] = []
  const paperErrors: Record<string, PaperError> = {}
  const rows = paperDraftRows(caps, draft)
  const seen = new Map<string, number>()
  for (const r of rows) {
    const key = normalizeLabel(r.label)
    if (key !== "") seen.set(key, (seen.get(key) ?? 0) + 1)
  }
  for (const r of rows) {
    const key = normalizeLabel(r.label)
    const v = parseCap(r.count)
    if (key === "" && v.kind === "empty") continue // dòng vừa thêm, chưa gõ gì
    const label = r.label.normalize("NFC").trim().replace(/\s+/g, " ")
    if (v.kind === "invalid") paperErrors[r.id] = "count_invalid"
    else if (key === "") paperErrors[r.id] = "label_missing"
    else if (codePointLength(label) > CAP_LABEL_MAX_LENGTH) paperErrors[r.id] = "label_too_long"
    else if (v.kind === "empty") paperErrors[r.id] = "count_missing"
    else if ((seen.get(key) ?? 0) > 1) paperErrors[r.id] = "duplicate"
    else paper.push({ major_label: label, max_admissions: v.value })
  }

  return {
    body: { version, caps: list, paper_only: paper },
    invalidMajorIds,
    paperErrors,
    valid: invalidMajorIds.length === 0 && Object.keys(paperErrors).length === 0,
  }
}

// ───────────────────────────── so với bản vừa lưu ─────────────────────────────
export interface CapConflict {
  id: string
  /** ngành, hoặc tên của dòng ghi theo tên */
  target: MajorRef | string
  /** chữ đang soạn; `null` = đã xoá dòng */
  mine: string | null
  /** số vừa lưu; `null` = chưa nhập hoặc không còn dòng */
  saved: number | null
}

/** Những chỗ NGƯỜI DÙNG ĐÃ SỬA mà khác bản đang lưu. */
export function capDraftConflicts(caps: ReviewCaps, draft: CapDraft): CapConflict[] {
  const out: CapConflict[] = []
  const savedCaps = new Map(caps.rows.map((r) => [r.offering_academic_info_id, r.max_admissions]))
  for (const row of capDraftRows(caps, draft)) {
    const id = row.major.offering_academic_info_id
    const mine: string | undefined = draft.typed[id]
    if (mine === undefined) continue
    const saved = savedCaps.get(id) ?? null
    const v = parseCap(mine)
    if (v.kind === "ok" && v.value === saved) continue
    if (v.kind === "empty" && saved === null) continue
    out.push({ id: `nganh:${id}`, target: row.major, mine, saved })
  }
  const savedPaper = new Map(caps.paper_only.map((p) => [p.major_label, p.max_admissions]))
  for (const [name, own] of Object.entries(draft.paperEdits)) {
    const saved = savedPaper.get(name) ?? null
    const v = parseCap(own.count)
    if (own.label === name && v.kind === "ok" && v.value === saved) continue
    out.push({ id: `ten:${name}`, target: name, mine: `${own.label}: ${own.count}`, saved })
  }
  for (const name of draft.paperRemoved) {
    const saved = savedPaper.get(name)
    if (saved !== undefined) out.push({ id: `ten:${name}`, target: name, mine: null, saved })
  }
  return out
}
