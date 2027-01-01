/**
 * Bản soạn "số em theo Quyết định": hàm thuần dựng dòng, kiểm ô và gom thân `PUT …/caps` (thay TOÀN BỘ).
 *
 * Bản soạn chỉ giữ THỨ NGƯỜI DÙNG ĐÃ SỬA; ô và dòng chưa đụng tới đọc từ bản `caps` mới nhất. Nhờ vậy số người khác vừa thêm vẫn
 * hiện ra sau khi tải lại và được gửi lại nguyên, không bị xoá lặng lẽ.
 *
 * Số của một ngành đi theo MÃ học vụ chứ không theo chỗ nó đang nằm: ngành rời danh mục thì số hiện ở phần "ngành khác trên giấy", khôi
 * phục thì về lại ô của ngành. Số đã gõ, số đã bỏ ở chỗ này phải còn nguyên khi ngành chuyển sang chỗ kia. Nằm ở đâu thì cũng gửi trong
 * `caps`. Dòng ấy chỉ sửa được số hoặc bỏ cả dòng; dòng ghi theo tên thì không bao giờ mang mã. Một dòng không thể nói hai ngành khác nhau.
 */
import { newDraftId } from "@/lib/review-sessions/draft-id"
import type { WriteError } from "@/lib/review-sessions/member-messages"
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

/** Dòng theo tên người dùng vừa thêm. */
export interface OwnPaperRow extends PaperText {
  /** `PaperDraftRow.id` */
  id: string
}

export interface CapDraft {
  draftId: number
  /** `session_version` của bản `caps` lúc mở bản soạn — gửi đúng số này, người khác sửa xen vào thì máy chủ từ chối */
  baseVersion: number
  /** số người dùng đã gõ cho từng ngành, theo `offering_academic_info_id`, ở ô của ngành hay ở phần "ngành khác trên giấy" cũng vậy */
  typed: Readonly<Record<number, string>>
  /** tên ngành (kèm trình độ) của từng số đã gõ, để còn gọi được tên khi ngành đã rời danh mục */
  names: Readonly<Record<number, string>>
  /** ngành người dùng đã bỏ số: xoá trống ô, hoặc xoá dòng */
  dropped: readonly number[]
  /** ngành thêm tay từ `other_majors` */
  added: readonly number[]
  /** dòng theo tên đang lưu mà người dùng đã sửa, khoá = tên đang lưu */
  paperEdits: Readonly<Record<string, PaperText>>
  /** tên các dòng đang lưu mà người dùng đã xoá */
  paperRemoved: readonly string[]
  paperOwn: readonly OwnPaperRow[]
  nextKey: number
  /** vừa bị từ chối vì lần xét đã được sửa ở nơi khác */
  staleConflict: boolean
  /** câu từ chối của lần lưu gần nhất */
  writeError: WriteError | null
}

export function newCapDraft(version: number): CapDraft {
  return {
    draftId: newDraftId(),
    baseVersion: version,
    typed: {},
    names: {},
    dropped: [],
    added: [],
    paperEdits: {},
    paperRemoved: [],
    paperOwn: [],
    nextKey: 1,
    staleConflict: false,
    writeError: null,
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

/** Tên như máy chủ lưu: gộp khoảng trắng. */
const tidyLabel = (label: string) => label.normalize("NFC").trim().replace(/\s+/g, " ")

/** Cách so tên: thêm không phân biệt hoa thường (máy chủ vẫn là chốt). */
export function normalizeLabel(label: string): string {
  return tidyLabel(label).toLocaleLowerCase("vi")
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
  const rows: CapDraftRow[] = caps.rows.map((r) => {
    const id = r.offering_academic_info_id
    const saved = r.max_admissions === null || draft.dropped.includes(id) ? "" : String(r.max_admissions)
    return {
      major: r,
      text: draft.typed[id] ?? saved,
      counts: { inList: r.in_list, removed: r.removed_counted },
      removable: false,
    }
  })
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
  /** khoá ổn định của dòng trên màn, giữ nguyên khi người dùng sửa tên */
  id: string
  source:
    | { kind: "saved"; key: string }
    /** số của một ngành đã rời danh mục: tên chỉ để đọc, số gửi theo mã. `saved`: lần xét đang lưu số của ngành ấy */
    | { kind: "major"; majorId: number; saved: boolean }
    | { kind: "own" }
}

export function paperDraftRows(caps: ReviewCaps, draft: CapDraft): PaperDraftRow[] {
  const rows: PaperDraftRow[] = []
  /** ngành đã có chỗ trên màn: ô của ngành, hoặc dòng máy chủ đang lưu */
  const placed = new Set([...caps.rows, ...caps.other_majors].map((m) => m.offering_academic_info_id))
  const placeMajor = (majorId: number, label: string, count: string, saved: boolean) => {
    placed.add(majorId)
    if (draft.dropped.includes(majorId)) return
    rows.push({ id: `bo:${majorId}`, source: { kind: "major", majorId, saved }, label, count })
  }

  const savedLabels = new Set<string>()
  for (const p of caps.paper_only) {
    const majorId = p.offering_academic_info_id
    if (majorId !== null) {
      placeMajor(majorId, p.major_label, draft.typed[majorId] ?? String(p.max_admissions), true)
      continue
    }
    const key = p.major_label
    savedLabels.add(key)
    if (draft.paperRemoved.includes(key)) continue
    const own = draft.paperEdits[key]
    rows.push({
      id: `luu:${key}`,
      source: { kind: "saved", key },
      label: own?.label ?? key,
      count: own?.count ?? String(p.max_admissions),
    })
  }
  // Dòng đã sửa mà người khác vừa xoá: giữ chữ đã gõ.
  for (const [key, own] of Object.entries(draft.paperEdits)) {
    if (savedLabels.has(key)) continue
    rows.push({ id: `luu:${key}`, source: { kind: "saved", key }, ...own })
  }
  // Số đã gõ mà ngành rời danh mục khi máy chủ chưa lưu số nào cho nó.
  for (const majorId of Object.keys(draft.typed).map(Number)) {
    if (!placed.has(majorId)) placeMajor(majorId, draft.names[majorId] ?? `#${majorId}`, draft.typed[majorId], false)
  }
  for (const own of draft.paperOwn) rows.push({ ...own, source: { kind: "own" } })
  return rows
}

// ───────────────────────────── sửa bản soạn ─────────────────────────────
/** Quên mọi điều người dùng đã làm với số của một ngành ⇒ lại đọc số đang lưu. */
function forgetMajor(draft: CapDraft, id: number): CapDraft {
  const typed = { ...draft.typed }
  const names = { ...draft.names }
  delete typed[id]
  delete names[id]
  return { ...draft, typed, names, dropped: draft.dropped.filter((x) => x !== id) }
}

/** Bỏ số của một ngành ⇒ ngành nằm ở đâu cũng không lấy lại số đang lưu. */
function dropMajor(draft: CapDraft, id: number): CapDraft {
  const next = forgetMajor(draft, id)
  return { ...next, dropped: [...next.dropped, id] }
}

function typeMajor(draft: CapDraft, id: number, text: string, name: string): CapDraft {
  return { ...draft, typed: { ...draft.typed, [id]: text }, names: { ...draft.names, [id]: name } }
}

export function setCapText(draft: CapDraft, id: number, text: string, name: string): CapDraft {
  return typeMajor(text.trim() === "" ? dropMajor(draft, id) : forgetMajor(draft, id), id, text, name)
}

export function addMajor(draft: CapDraft, id: number): CapDraft {
  if (draft.added.includes(id)) return draft
  return { ...draft, added: [...draft.added, id], dropped: draft.dropped.filter((x) => x !== id) }
}

export function removeMajor(draft: CapDraft, id: number): CapDraft {
  return { ...forgetMajor(draft, id), added: draft.added.filter((x) => x !== id) }
}

export function addPaperRow(draft: CapDraft): CapDraft {
  return {
    ...draft,
    paperOwn: [...draft.paperOwn, { id: `moi:${draft.nextKey}`, label: "", count: "" }],
    nextKey: draft.nextKey + 1,
  }
}

/** Dòng của một ngành chỉ đổi được số. */
export function setPaperRow(draft: CapDraft, row: PaperDraftRow, patch: Partial<PaperText>): CapDraft {
  const text: PaperText = { label: patch.label ?? row.label, count: patch.count ?? row.count }
  const source = row.source
  if (source.kind === "major") return typeMajor(draft, source.majorId, text.count, draft.names[source.majorId] ?? row.label)
  if (source.kind === "saved") return { ...draft, paperEdits: { ...draft.paperEdits, [source.key]: text } }
  return { ...draft, paperOwn: draft.paperOwn.map((r) => (r.id === row.id ? { ...r, ...text } : r)) }
}

export function removePaperRow(draft: CapDraft, row: PaperDraftRow): CapDraft {
  const source = row.source
  if (source.kind === "major") return dropMajor(draft, source.majorId)
  if (source.kind === "own") return { ...draft, paperOwn: draft.paperOwn.filter((r) => r.id !== row.id) }
  const paperEdits = { ...draft.paperEdits }
  delete paperEdits[source.key]
  return { ...draft, paperEdits, paperRemoved: [...draft.paperRemoved, source.key] }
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

  const paper: PaperOnlyIn[] = []
  const paperErrors: Record<string, PaperError> = {}
  const rows = paperDraftRows(caps, draft)
  const seen = new Map<string, number>()
  for (const r of rows) {
    const key = normalizeLabel(r.label)
    // Tên ngành không được gửi đi, nên không tính là trùng với tên người dùng gõ.
    if (key !== "" && r.source.kind !== "major") seen.set(key, (seen.get(key) ?? 0) + 1)
  }
  for (const r of rows) {
    const v = parseCap(r.count)
    if (r.source.kind === "major") {
      if (v.kind === "ok") list.push({ offering_academic_info_id: r.source.majorId, max_admissions: v.value })
      else paperErrors[r.id] = v.kind === "empty" ? "count_missing" : "count_invalid"
      continue
    }
    const key = normalizeLabel(r.label)
    if (key === "" && v.kind === "empty") continue // dòng vừa thêm, chưa gõ gì
    const label = tidyLabel(r.label)
    if (v.kind === "invalid") paperErrors[r.id] = "count_invalid"
    else if (key === "") paperErrors[r.id] = "label_missing"
    else if (codePointLength(label) > CAP_LABEL_MAX_LENGTH) paperErrors[r.id] = "label_too_long"
    else if (v.kind === "empty") paperErrors[r.id] = "count_missing"
    else if ((seen.get(key) ?? 0) > 1) paperErrors[r.id] = "duplicate"
    else paper.push({ major_label: label, max_admissions: v.value })
  }
  list.sort((a, b) => a.offering_academic_info_id - b.offering_academic_info_id)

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
  /** chữ đang soạn: trống = ô bỏ trống, `null` = đã xoá dòng */
  mine: string | null
  /** số vừa lưu; `null` = chưa nhập hoặc không còn dòng */
  saved: number | null
}

const paperText = (r: PaperText) => `${r.label}: ${r.count}`

/** Số người dùng đã gõ hoặc đã bỏ của từng ngành, đặt cạnh số đang lưu của chính ngành ấy, dù ngành còn hay đã rời danh mục. */
function majorConflicts(caps: ReviewCaps, draft: CapDraft): CapConflict[] {
  const catalog = new Map<number, MajorRef>()
  for (const m of [...caps.rows, ...caps.other_majors]) catalog.set(m.offering_academic_info_id, m)
  const saved = new Map(caps.rows.map((r) => [r.offering_academic_info_id, r.max_admissions]))
  const labels = new Map<number, string>()
  for (const p of caps.paper_only) {
    if (p.offering_academic_info_id === null) continue
    saved.set(p.offering_academic_info_id, p.max_admissions)
    labels.set(p.offering_academic_info_id, p.major_label)
  }

  const touched = new Set([...Object.keys(draft.typed).map(Number), ...draft.dropped])
  const inOrder = [...catalog.keys()].filter((id) => touched.has(id))
  const rest = [...touched].filter((id) => !catalog.has(id)).sort((x, y) => x - y)
  return [...inOrder, ...rest].flatMap((id) => {
    const before = saved.get(id) ?? null
    const major = catalog.get(id)
    const row = { id: `nganh:${id}`, target: major ?? labels.get(id) ?? draft.names[id] ?? `#${id}`, saved: before }
    if (draft.dropped.includes(id)) return before === null ? [] : [{ ...row, mine: major === undefined ? null : "" }]
    const count = draft.typed[id] ?? ""
    const v = parseCap(count)
    if ((v.kind === "ok" && v.value === before) || (v.kind === "empty" && before === null)) return []
    return [{ ...row, mine: count }]
  })
}

/** Những chỗ NGƯỜI DÙNG ĐÃ SỬA mà khác bản đang lưu. */
export function capDraftConflicts(caps: ReviewCaps, draft: CapDraft): CapConflict[] {
  const out = majorConflicts(caps, draft)
  const saved = new Map<string, number>()
  for (const p of caps.paper_only) if (p.offering_academic_info_id === null) saved.set(p.major_label, p.max_admissions)
  for (const [label, own] of Object.entries(draft.paperEdits)) {
    const before = saved.get(label) ?? null
    const v = parseCap(own.count)
    if (own.label === label && v.kind === "ok" && v.value === before) continue
    out.push({ id: `ten:${label}`, target: label, mine: paperText(own), saved: before })
  }
  const savedByName = new Map([...saved].map(([label, count]) => [normalizeLabel(label), count]))
  for (const r of draft.paperOwn) {
    const name = normalizeLabel(r.label)
    if (name === "") continue // chưa có tên thì chưa gửi được, lỗi hiện ngay ở dòng
    const before = savedByName.get(name) ?? null
    const v = parseCap(r.count)
    if (v.kind === "ok" && v.value === before) continue
    out.push({ id: `dong:${r.id}`, target: tidyLabel(r.label), mine: paperText(r), saved: before })
  }
  const ownNames = new Set(draft.paperOwn.map((r) => normalizeLabel(r.label)))
  for (const label of draft.paperRemoved) {
    const before = saved.get(label)
    // Xoá rồi thêm lại đúng tên ấy ⇒ dòng ở trên đã nêu.
    if (before === undefined || ownNames.has(normalizeLabel(label))) continue
    out.push({ id: `ten:${label}`, target: label, mine: null, saved: before })
  }
  return out
}
