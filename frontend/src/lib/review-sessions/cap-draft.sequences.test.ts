/**
 * Bản soạn số em: chuỗi thao tác sinh theo hạt giống cố định, trộn việc của người dùng (gõ số, đổi tên, xoá, thêm, gỡ) với việc của người
 * khác (xoá ngành khỏi danh mục, khôi phục, sửa số, đổi tên dòng, mở ra rồi lưu cả bản). Sau MỖI bước bốn điều sau phải đúng:
 *  1. số người dùng đã bỏ không được gửi lại;
 *  2. một ngành không gửi thành hai số;
 *  3. bảng so nêu đủ mọi chỗ thân gửi khác bản đang lưu;
 *  4. xoá trống ô sai và xoá dòng lỗi thì lưu được.
 *
 * Biến thể phá: thân gửi không kèm mã ngành ⇒ điều 1 và 2 ĐỎ; bảng so bỏ sót dòng của riêng bản soạn ⇒ điều 3 ĐỎ; nhớ số đã bỏ theo TÊN
 * thay vì theo mã học vụ ⇒ điều 1 ĐỎ.
 */
import { describe, expect, it } from "vitest"

import {
  addMajor,
  addPaperRow,
  addableMajors,
  buildCapsPlan,
  capDraftConflicts,
  capDraftRows,
  newCapDraft,
  paperDraftRows,
  removeMajor,
  removePaperRow,
  setCapText,
  setPaperRow,
  type CapDraft,
} from "@/lib/review-sessions/cap-draft"
import { capRowGia, capsGia, majorRefGia } from "@/test/mocks/review-sessions-data"
import { capsSchema, type CapsPutBody, type ReviewCaps } from "@/lib/zod/review-outcome"

const IDS = [1, 2]
const RUNS = 500
const STEPS = 12
const nameOf = (id: number) => `Ngành ${id}`

interface World {
  /** ngành đã bị xoá khỏi danh mục */
  deleted: Set<number>
  /** số đang lưu theo ngành, và theo tên trên giấy */
  saved: Map<number, number>
  lines: Map<string, number>
  draft: CapDraft
  /** ngành người dùng đã bỏ số */
  gone: Set<number>
}

/** Bản `caps` như máy chủ trả: số của ngành đã xoá chuyển sang dòng theo tên. */
function capsOf(w: World): ReviewCaps {
  const major = (id: number) => ({ offering_academic_info_id: id, major_name: nameOf(id) })
  const live = IDS.filter((id) => !w.deleted.has(id))
  return capsSchema.parse(
    capsGia({
      rows: live.filter((id) => w.saved.has(id)).map((id) => capRowGia({ ...major(id), max_admissions: w.saved.get(id) })),
      other_majors: live.filter((id) => !w.saved.has(id)).map((id) => majorRefGia(major(id))),
      paper_only: [
        ...IDS.filter((id) => w.deleted.has(id) && w.saved.has(id)).map((id) => ({
          major_label: nameOf(id),
          max_admissions: w.saved.get(id),
          from_removed_major: true,
          offering_academic_info_id: id,
        })),
        ...[...w.lines].map(([major_label, max_admissions]) => ({
          major_label,
          max_admissions,
          from_removed_major: false,
          offering_academic_info_id: null,
        })),
      ],
    }),
  )
}

/** Người khác mở bản đang lưu ra rồi bấm Lưu, không sửa gì. Máy chủ lưu theo mã khi dòng có mã, không thì theo tên. */
function otherSavesAll(w: World): void {
  const { caps, paper_only } = buildCapsPlan(capsOf(w), newCapDraft(1), 1).body
  w.saved = new Map(caps.map((c) => [c.offering_academic_info_id, c.max_admissions]))
  w.lines = new Map()
  for (const p of paper_only) {
    if (p.offering_academic_info_id === null) w.lines.set(p.major_label, p.max_admissions)
    else w.saved.set(p.offering_academic_info_id, p.max_admissions)
  }
}

/** Mọi việc làm được ở trạng thái này, kèm lời mô tả để đọc lại chuỗi khi ca đỏ. */
function actionsOf(w: World): [name: string, run: () => void][] {
  const caps = capsOf(w)
  const out: [string, () => void][] = []
  // người khác
  for (const id of IDS) {
    if (w.deleted.has(id)) out.push([`khôi phục ngành ${id}`, () => w.deleted.delete(id)])
    else out.push([`xoá ngành ${id}`, () => w.deleted.add(id)])
    out.push([`người khác lưu ngành ${id} = 20`, () => w.saved.set(id, 20)])
    out.push([`người khác bỏ số ngành ${id}`, () => w.saved.delete(id)])
    if (w.deleted.has(id) && w.saved.has(id)) {
      out.push([`người khác đổi tên dòng của ngành ${id}`, () => void (w.lines.set("Tên D", w.saved.get(id)!), w.saved.delete(id))])
    }
  }
  out.push(["người khác mở ra rồi lưu cả bản", () => otherSavesAll(w)])
  /**
   * Việc của người dùng. `drops`: bỏ số của ngành `id` ở dòng `line`, hoặc ở ô của ngành khi không nêu dòng. Một dòng khác do chính
   * người dùng tách ra mà nay mang số của ngành ấy thì số còn trên màn, chưa phải là đã bỏ.
   */
  const edit = (name: string, next: () => CapDraft, id: number | null, drops: boolean, line?: string) =>
    out.push([
      name,
      () => {
        w.draft = next()
        if (id === null) return
        const kept = paperDraftRows(caps, w.draft).some((r) => r.source.kind === "own" && r.majorId === id && r.id !== line)
        if (drops && !kept) w.gone.add(id)
        else w.gone.delete(id)
      },
    ])
  for (const row of capDraftRows(caps, w.draft)) {
    const id = row.major.offering_academic_info_id
    for (const text of ["", "7", "sai"]) {
      edit(`gõ ô ngành ${id} "${text}"`, () => setCapText(w.draft, id, text, nameOf(id)), id, text === "")
    }
    if (row.removable) edit(`gỡ ngành ${id}`, () => removeMajor(w.draft, id), id, false)
  }
  for (const line of paperDraftRows(caps, w.draft)) {
    const id = line.majorId
    const from = w.draft.paperOwn.find((r) => r.id === line.id)?.from
    if (from && line.label !== from.label) {
      edit(`gõ lại tên cũ dòng ${line.id}`, () => setPaperRow(w.draft, line, { label: from.label }), from.majorId, false)
    }
    for (const count of ["", "8"]) edit(`gõ số dòng ${line.id} "${count}"`, () => setPaperRow(w.draft, line, { count }), null, false)
    for (const label of ["Tên A", "Tên B"].filter((x) => x !== line.label)) {
      edit(`đổi tên dòng ${line.id} "${label}"`, () => setPaperRow(w.draft, line, { label }), id, true, line.id)
    }
    edit(`xoá dòng ${line.id}`, () => removePaperRow(w.draft, line), id, true, line.id)
  }
  for (const m of addableMajors(caps, w.draft)) {
    const id = m.offering_academic_info_id
    edit(`thêm ngành ${id}`, () => addMajor(w.draft, id), id, false)
  }
  edit("thêm dòng", () => addNamed(caps, w.draft), null, false)
  return out
}

function addNamed(caps: ReviewCaps, draft: CapDraft): CapDraft {
  const next = addPaperRow(draft)
  const rows = paperDraftRows(caps, next)
  return setPaperRow(next, rows[rows.length - 1], { label: "Tên C", count: "3" })
}

/** Dãy số giả ngẫu nhiên, cùng hạt giống thì cùng dãy. */
function diceOf(seed: number): (n: number) => number {
  let x = seed
  return (n) => {
    x = (x * 48271) % 2147483647
    return x % n
  }
}

/** Mọi số của một ngành trong bản sắp gửi, dù kèm mã, hay chỉ còn mang tên ngành ở một dòng mà máy chủ đang lưu theo tên. */
function sentFor(w: World, id: number): string[] {
  const { caps, paper_only } = buildCapsPlan(capsOf(w), w.draft, 1).body
  const named = (label: string) => w.lines.has(label) && (label === nameOf(id) || label.startsWith(`${nameOf(id)} (`))
  return [
    ...caps.filter((c) => c.offering_academic_info_id === id).map((c) => `ô: ${c.max_admissions}`),
    ...paper_only
      .filter((p) => p.offering_academic_info_id === id || named(p.major_label))
      .map((p) => `dòng "${p.major_label}": ${p.max_admissions}`),
  ]
}

const resent = (w: World) =>
  IDS.filter((id) => w.gone.has(id) && sentFor(w, id).length > 0).map((id) => `ngành ${id} đã bỏ số mà vẫn gửi ${sentFor(w, id).join(", ")}`)

const doubled = (w: World) =>
  IDS.filter((id) => sentFor(w, id).length > 1).map((id) => `ngành ${id} gửi thành hai số: ${sentFor(w, id).join(", ")}`)

/** Số của từng ngành sau khi máy chủ lưu thân này: nó lưu theo mã, dù số đi ở ô của ngành hay ở dòng theo tên. */
const majorsOf = ({ caps, paper_only }: CapsPutBody) =>
  new Map([...caps, ...paper_only].map((x) => [x.offering_academic_info_id, x.max_admissions]))

/** Dòng máy chủ chỉ lưu được theo tên. */
const linesOf = ({ paper_only }: CapsPutBody) =>
  paper_only.filter((p) => p.offering_academic_info_id === null).map((p) => `${p.major_label}: ${p.max_admissions}`)

/** Chỗ thân gửi khác bản đang lưu mà bảng so không nêu. Bản soạn trống gửi lại đúng bản đang lưu. */
function hidden(w: World): string[] {
  const caps = capsOf(w)
  const plan = buildCapsPlan(caps, w.draft, 1)
  if (!plan.valid) return []
  const saved = buildCapsPlan(caps, newCapDraft(1), 1).body
  const table = capDraftConflicts(caps, w.draft)
  const [mine, now] = [majorsOf(plan.body), majorsOf(saved)]
  /** Bảng so có dòng của ngành, và đọc được số sắp gửi ở dòng ấy. */
  const shown = (id: number) =>
    table.some(({ id: key, mine: text }) => {
      const count = mine.get(id)
      const numbers = (text ?? "").split("; ").map((t) => t.slice(t.lastIndexOf(" ") + 1))
      return key === `nganh:${id}` && (count === undefined || numbers.includes(String(count)))
    })
  const cells = IDS.filter((id) => mine.get(id) !== now.get(id) && !shown(id))
  const added = linesOf(plan.body).filter((l) => !linesOf(saved).includes(l) && !table.some((x) => x.mine?.split("; ").includes(l)))
  const lost = linesOf(saved).filter((l) => !linesOf(plan.body).includes(l) && !table.some((x) => `${x.target}: ${x.saved}` === l))
  return [...cells.map((id) => `số của ngành ${id}`), ...added.map((l) => `thêm "${l}"`), ...lost.map((l) => `mất "${l}"`)]
}

/** Lỗi còn lại sau khi xoá trống mọi ô sai và xoá mọi dòng lỗi. */
function stuck(w: World): string[] {
  const caps = capsOf(w)
  let draft = w.draft
  for (let i = 0; i < 20; i += 1) {
    const plan = buildCapsPlan(caps, draft, 1)
    if (plan.valid) return []
    for (const id of plan.invalidMajorIds) draft = setCapText(draft, id, "", nameOf(id))
    const bad = paperDraftRows(caps, draft).find((r) => plan.paperErrors[r.id])
    if (bad !== undefined) draft = removePaperRow(draft, bad)
  }
  return ["không gỡ được để lưu"]
}

describe("chuỗi thao tác trên bản soạn số em", () => {
  it.each([
    ["số đã bỏ không được gửi lại", resent],
    ["một ngành không gửi thành hai số", doubled],
    ["bảng so nêu đủ mọi chỗ khác bản đang lưu", hidden],
    ["luôn gỡ được để lưu", stuck],
  ])("%s", (_name, problems) => {
    for (let run = 1; run <= RUNS; run += 1) {
      const dice = diceOf(run * 7919)
      const w: World = {
        deleted: new Set(),
        saved: new Map(IDS.filter(() => dice(3) > 0).map((id) => [id, 10 + id])),
        lines: new Map(dice(2) ? [["Tên A", 5]] : []),
        draft: newCapDraft(1),
        gone: new Set(),
      }
      const log = [`đang lưu ${JSON.stringify([...w.saved, ...w.lines])}`]
      for (let i = 0; i < STEPS; i += 1) {
        const actions = actionsOf(w)
        const [name, act] = actions[dice(actions.length)]
        act()
        log.push(name)
        const found = problems(w)
        if (found.length > 0) expect.fail(`${found.join("; ")}\n${log.join("\n")}`)
      }
    }
  })
})
