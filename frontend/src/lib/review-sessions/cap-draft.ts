/**
 * Bản soạn "số em theo Quyết định": hàm thuần dựng dòng, kiểm ô và gom thân `PUT …/caps` (thay TOÀN BỘ).
 *
 * Bản soạn chỉ giữ THỨ NGƯỜI DÙNG ĐÃ SỬA; ô và dòng chưa đụng tới đọc từ bản `caps` mới nhất. Nhờ vậy số người khác vừa thêm vẫn
 * hiện ra sau khi tải lại và được gửi lại nguyên, không bị xoá lặng lẽ.
 *
 * Số của một ngành đi theo MÃ học vụ chứ không theo chỗ nó đang nằm: ngành bị xoá khỏi danh mục thì số hiện ở dòng ghi theo tên, khôi
 * phục thì về lại ô của ngành. Số đã gõ, số đã bỏ ở chỗ này phải còn nguyên khi ngành chuyển sang chỗ kia. Thân gửi luôn kèm mã ấy: thiếu
 * nó thì lưu xong số chỉ còn là một dòng theo tên, và người đang soạn số của chính ngành ấy gửi thành hai số.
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

/** Dòng theo tên của riêng bản soạn: dòng thêm mới, hoặc dòng của một ngành đã được người dùng đổi tên. */
export interface OwnPaperRow extends PaperText {
  /** `PaperDraftRow.id` */
  id: string
  /** ngành mà dòng này tách ra, kèm tên trước khi đổi; `null` = dòng thêm mới */
  from: { majorId: number; label: string } | null
}

export interface CapDraft {
  draftId: number
  /** `session_version` của bản `caps` lúc mở bản soạn — gửi đúng số này, người khác sửa xen vào thì máy chủ từ chối */
  baseVersion: number
  /** số người dùng đã gõ cho từng ngành, theo `offering_academic_info_id`, ở ô của ngành hay ở dòng theo tên cũng vậy */
  typed: Readonly<Record<number, string>>
  /** tên ngành (kèm trình độ) của từng số đã gõ, để còn gọi được tên khi ngành đã rời danh mục */
  names: Readonly<Record<number, string>>
  /** ngành người dùng đã bỏ số: xoá trống ô, xoá dòng, hoặc đổi tên dòng */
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

/** Tên chưa dòng nào dùng: trùng thì thêm " (2)", " (3)"… ở cuối như máy chủ, vẫn trong độ dài máy chủ nhận. */
function freeLabel(name: string, taken: ReadonlySet<string>): string {
  const base = [...tidyLabel(name)]
  let label = tidyLabel(base.slice(0, CAP_LABEL_MAX_LENGTH).join(""))
  for (let n = 2; taken.has(normalizeLabel(label)); n += 1) {
    const tail = ` (${n})`
    label = tidyLabel(base.slice(0, CAP_LABEL_MAX_LENGTH - tail.length).join("") + tail)
  }
  return label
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
    /** số của một ngành không còn trong danh mục; người dùng chưa đặt tên nên tên do phần mềm điền */
    | { kind: "major"; majorId: number }
    | { kind: "own" }
  /** ngành mà số ở dòng này thuộc về, gửi kèm khi lưu; `null` = dòng chỉ ghi theo tên */
  majorId: number | null
  fromRemovedMajor: boolean
}

const hasOldName = (own: OwnPaperRow) => own.from !== null && normalizeLabel(own.label) === normalizeLabel(own.from.label)

/**
 * Dòng đã đổi tên rồi gõ lại đúng tên cũ thì số lại thuộc về ngành ấy, trừ khi người dùng đã nhập số khác cho ngành. Mỗi ngành chỉ một
 * dòng: hai dòng cùng mang một mã thì máy chủ từ chối cả bản.
 */
function majorOfOwnRow(draft: CapDraft, own: OwnPaperRow): number | null {
  if (own.from === null || !draft.dropped.includes(own.from.majorId)) return null
  const id = own.from.majorId
  return draft.paperOwn.find((r) => r.from?.majorId === id && hasOldName(r))?.id === own.id ? id : null
}

const catalogIds = (caps: ReviewCaps) =>
  new Set([...caps.rows, ...caps.other_majors].map((m) => m.offering_academic_info_id))

/** Khoá của dòng đang gắn với ngành. Dòng đã đổi tên giữ khoá cũ của nó, nên dòng sau của cùng ngành phải lấy khoá khác. */
function majorRowId(draft: CapDraft, majorId: number): string {
  let id = `bo:${majorId}`
  for (let n = 2; draft.paperOwn.some((r) => r.id === id); n += 1) id = `bo:${majorId}:${n}`
  return id
}

export function paperDraftRows(caps: ReviewCaps, draft: CapDraft): PaperDraftRow[] {
  const inCatalog = catalogIds(caps)
  const rows: PaperDraftRow[] = []
  const placed = new Set<number>()
  const placeOwn = (own: OwnPaperRow) =>
    rows.push({
      id: own.id,
      source: { kind: "own" },
      label: own.label,
      count: own.count,
      majorId: majorOfOwnRow(draft, own),
      fromRemovedMajor: own.from !== null && !inCatalog.has(own.from.majorId),
    })
  /** Mọi dòng của một ngành đứng liền nhau: đổi tên một dòng thì nó ở nguyên chỗ đang gõ. */
  const placeMajor = (majorId: number, label: string, count: string | undefined) => {
    placed.add(majorId)
    for (const own of draft.paperOwn) if (own.from?.majorId === majorId) placeOwn(own)
    if (count === undefined || draft.dropped.includes(majorId)) return
    rows.push({ id: majorRowId(draft, majorId), source: { kind: "major", majorId }, label, count, majorId, fromRemovedMajor: true })
  }

  const savedLabels = new Set<string>()
  for (const p of caps.paper_only) {
    const majorId = p.offering_academic_info_id
    if (majorId !== null) {
      placeMajor(majorId, p.major_label, draft.typed[majorId] ?? String(p.max_admissions))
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
      majorId: null,
      fromRemovedMajor: p.from_removed_major,
    })
  }
  // Dòng đã sửa mà người khác vừa xoá: giữ chữ đã gõ.
  for (const [key, own] of Object.entries(draft.paperEdits)) {
    if (savedLabels.has(key)) continue
    rows.push({ id: `luu:${key}`, source: { kind: "saved", key }, ...own, majorId: null, fromRemovedMajor: false })
  }
  // Ngành không có dòng ở máy chủ: số đã gõ mà ngành đã rời danh mục, và dòng đã đổi tên.
  const rest = [...Object.keys(draft.typed).map(Number), ...draft.paperOwn.flatMap((r) => (r.from === null ? [] : [r.from.majorId]))]
  for (const majorId of [...new Set(rest)].filter((id) => !placed.has(id)).sort((x, y) => x - y)) {
    placeMajor(majorId, draft.names[majorId] ?? `#${majorId}`, inCatalog.has(majorId) ? undefined : draft.typed[majorId])
  }
  for (const own of draft.paperOwn) if (own.from === null) placeOwn(own)

  // Tên phần mềm điền phải tránh mọi tên đã có, kể cả tên người khác vừa thêm: trùng là khoá Lưu cả bản.
  const taken = new Set(rows.filter((r) => r.source.kind !== "major").map((r) => normalizeLabel(r.label)))
  return rows.map((r) => {
    if (r.source.kind !== "major") return r
    const label = freeLabel(r.label, taken)
    taken.add(normalizeLabel(label))
    return { ...r, label }
  })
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
    paperOwn: [...draft.paperOwn, { id: `moi:${draft.nextKey}`, label: "", count: "", from: null }],
    nextKey: draft.nextKey + 1,
  }
}

export function setPaperRow(draft: CapDraft, row: PaperDraftRow, patch: Partial<PaperText>): CapDraft {
  const text: PaperText = { label: patch.label ?? row.label, count: patch.count ?? row.count }
  const source = row.source
  if (source.kind === "saved") return { ...draft, paperEdits: { ...draft.paperEdits, [source.key]: text } }
  if (source.kind === "own") {
    return { ...draft, paperOwn: draft.paperOwn.map((r) => (r.id === row.id ? { ...r, ...text } : r)) }
  }
  const id = source.majorId
  // Chỉ sửa số: số vẫn là của ngành, tên vẫn do phần mềm điền. Đổi tên mới tách thành dòng riêng.
  if (text.label === row.label) return typeMajor(draft, id, text.count, draft.names[id] ?? row.label)
  return {
    ...dropMajor(draft, id),
    paperOwn: [...draft.paperOwn, { id: row.id, ...text, from: { majorId: id, label: row.label } }],
  }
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
    const label = tidyLabel(r.label)
    if (v.kind === "invalid") paperErrors[r.id] = "count_invalid"
    else if (key === "") paperErrors[r.id] = "label_missing"
    else if (codePointLength(label) > CAP_LABEL_MAX_LENGTH) paperErrors[r.id] = "label_too_long"
    else if (v.kind === "empty") paperErrors[r.id] = "count_missing"
    else if ((seen.get(key) ?? 0) > 1) paperErrors[r.id] = "duplicate"
    else paper.push({ major_label: label, max_admissions: v.value, offering_academic_info_id: r.majorId })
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
  /** chữ đang soạn: trống = ô bỏ trống, `null` = đã xoá dòng */
  mine: string | null
  /** số vừa lưu; `null` = chưa nhập hoặc không còn dòng */
  saved: number | null
}

const paperText = (r: PaperText) => `${r.label}: ${r.count}`

/** Số người dùng đã gõ hoặc đã bỏ của từng ngành, đặt cạnh số đang lưu của chính ngành ấy, dù số nằm ở ô của ngành hay ở dòng theo tên. */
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
  for (const r of paperDraftRows(caps, draft)) if (r.source.kind === "major") labels.set(r.source.majorId, r.label)

  const touched = new Set([...Object.keys(draft.typed).map(Number), ...draft.dropped])
  const inOrder = [...catalog.keys()].filter((id) => touched.has(id))
  const rest = [...touched].filter((id) => !catalog.has(id)).sort((x, y) => x - y)
  return [...inOrder, ...rest].flatMap((id) => {
    const before = saved.get(id) ?? null
    const major = catalog.get(id)
    const renamed = draft.paperOwn.filter((r) => r.from?.majorId === id)
    const label = labels.get(id) ?? renamed[0]?.from?.label ?? draft.names[id] ?? `#${id}`
    const row = { id: `nganh:${id}`, target: major ?? label, saved: before }
    const asSaved = (count: string) => {
      const v = parseCap(count)
      return (v.kind === "ok" && v.value === before) || (v.kind === "empty" && before === null)
    }
    if (draft.dropped.includes(id)) {
      if (renamed.length === 1 && majorOfOwnRow(draft, renamed[0]) === id && asSaved(renamed[0].count)) return []
      // Dòng đã đổi tên: số của ngành nay nằm ở dòng ấy.
      if (renamed.length > 0) return [{ ...row, mine: renamed.map(paperText).join("; ") }]
      return before === null ? [] : [{ ...row, mine: major === undefined ? null : "" }]
    }
    const count = draft.typed[id] ?? ""
    if (asSaved(count)) return []
    return [{ ...row, mine: major === undefined ? paperText({ label, count }) : count }]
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
  // Dòng của riêng bản soạn. Dòng tách từ một ngành đang bỏ số thì đã nằm trong dòng của ngành ấy.
  const own = draft.paperOwn.filter((r) => r.from === null || !draft.dropped.includes(r.from.majorId))
  const savedByName = new Map([...saved].map(([label, count]) => [normalizeLabel(label), count]))
  for (const r of own) {
    const name = normalizeLabel(r.label)
    if (name === "") continue // chưa có tên thì chưa gửi được, lỗi hiện ngay ở dòng
    const before = savedByName.get(name) ?? null
    const v = parseCap(r.count)
    if (v.kind === "ok" && v.value === before) continue
    out.push({ id: `dong:${r.id}`, target: tidyLabel(r.label), mine: paperText(r), saved: before })
  }
  const ownNames = new Set(own.map((r) => normalizeLabel(r.label)))
  for (const label of draft.paperRemoved) {
    const before = saved.get(label)
    // Xoá rồi thêm lại đúng tên ấy ⇒ dòng ở trên đã nêu.
    if (before === undefined || ownNames.has(normalizeLabel(label))) continue
    out.push({ id: `ten:${label}`, target: label, mine: null, saved: before })
  }
  return out
}
