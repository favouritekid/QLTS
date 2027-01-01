/**
 * S2 — khuôn bảng tổng của lần xét, số em trên Quyết định cũ, và hai thân gửi đi (máy chủ: `app/schemas/admission_review_outcome.py`,
 * `MemberRemovalMarkIn`). Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import { thieuTungKhoa } from "@/test/schema-keys"
import { blockerGia, capsGia, majorRefGia, outcomeGia } from "@/test/mocks/review-sessions-data"

import { capsPutBodySchema, capsSchema, outcomeSchema, removalMarkBodySchema } from "./review-outcome"

const duoc = (s: { safeParse: (x: unknown) => { success: boolean } }, o: unknown) => s.safeParse(o).success
const KHAC = { paper_total: 2, in_list: 1, removed_counted: 0, differs: true }

describe("bảng tổng của lần xét", () => {
  const DAY_DU = outcomeGia({ other_on_paper: KHAC, blockers: [blockerGia({ major: majorRefGia(), group_id: 5, cause: "keys_conflict" })] })

  it("giữ nguyên mọi giá trị máy chủ trả, trừ hai khoá chưa mở", () => {
    const { proposal, lock, ...con } = DAY_DU
    expect([proposal, lock]).toEqual([null, null])
    expect(outcomeSchema.parse(DAY_DU)).toEqual(con)
  })

  it("thiếu bất kỳ khoá nào, ở bất kỳ tầng nào ⇒ lỗi hợp đồng", () => {
    const thieu = thieuTungKhoa(DAY_DU).filter(([d]) => d !== ".proposal" && d !== ".lock")
    expect(thieu.length).toBeGreaterThan(70)
    expect(thieu.filter(([, o]) => duoc(outcomeSchema, o)).map(([d]) => d)).toEqual([])
  })

  it("điều vướng mang mã lạ ⇒ vẫn đọc được: màn hiện câu của máy chủ, không tra theo mã", () => {
    const la = blockerGia({ code: "ma_moi", question: "cau_moi", cause: "ly_do_moi", owner_group: "nhom_moi" })
    expect(outcomeSchema.parse(outcomeGia({ blockers: [la] })).blockers).toEqual([la])
  })

  it("chưa kiểm hồ sơ: không có lượt, mọi em chưa có kết quả", () => {
    const o = outcomeSchema.parse(outcomeGia({ run: null, run_usable: false, admitted: 0, undecided: 2 }))
    expect([o.run, o.run_usable, o.undecided]).toEqual([null, false, 2])
  })
})

describe("số em trên Quyết định cũ", () => {
  const DAY_DU = capsGia({ other_on_paper: KHAC, paper_only: [{ major_label: "<ngành cũ>", max_admissions: 2, from_removed_major: true, offering_academic_info_id: 41 }] })

  it("giữ nguyên mọi giá trị; chưa nhập là null, khác 0", () => {
    expect(capsSchema.parse(DAY_DU)).toEqual(DAY_DU)
    const rows = [{ ...majorRefGia(), max_admissions: null, in_list: 1, removed_counted: 0, differs: true }]
    expect(capsSchema.parse(capsGia({ rows })).rows[0].max_admissions).toBeNull()
  })

  it("thiếu bất kỳ khoá nào, ở bất kỳ tầng nào ⇒ lỗi hợp đồng", () => {
    const thieu = thieuTungKhoa(DAY_DU)
    expect(thieu.length).toBeGreaterThan(45)
    expect(thieu.filter(([, o]) => duoc(capsSchema, o)).map(([d]) => d)).toEqual([])
  })
})

describe("thân gửi đi", () => {
  const SO = { version: 2, caps: [{ offering_academic_info_id: 41, max_admissions: 3 }], paper_only: [{ major_label: "Kế toán", max_admissions: 0 }] }
  const DAU = { version: 2, as_mistake: true, reason: "lý do" }

  it("đối chứng: thân đúng gửi được; hai danh sách rỗng = xoá hết", () => {
    expect([duoc(capsPutBodySchema, SO), duoc(capsPutBodySchema, { version: 2, caps: [], paper_only: [] }), duoc(removalMarkBodySchema, DAU)]).toEqual(
      [true, true, true],
    )
  })

  it("thiếu khoá hoặc thừa khoá, ở mọi tầng ⇒ không gửi", () => {
    expect(thieuTungKhoa(SO).filter(([, o]) => duoc(capsPutBodySchema, o)).map(([d]) => d)).toEqual([])
    expect(thieuTungKhoa(DAU).filter(([, o]) => duoc(removalMarkBodySchema, o)).map(([d]) => d)).toEqual([])
    expect([
      duoc(capsPutBodySchema, { ...SO, them: 1 }),
      duoc(capsPutBodySchema, { ...SO, caps: [{ ...SO.caps[0], them: 1 }] }),
      duoc(capsPutBodySchema, { ...SO, paper_only: [{ ...SO.paper_only[0], them: 1 }] }),
      duoc(removalMarkBodySchema, { ...DAU, them: 1 }),
    ]).toEqual([false, false, false, false])
  })

  it.each<[number, boolean]>([[-1, false], [0, true], [9999, true], [10000, false], [1.5, false]])("số em %s ⇒ gửi được: %s", (so, mong) => {
    expect(duoc(capsPutBodySchema, { ...SO, caps: [{ offering_academic_info_id: 41, max_admissions: so }] })).toBe(mong)
    expect(duoc(capsPutBodySchema, { ...SO, paper_only: [{ ...SO.paper_only[0], max_admissions: so }] })).toBe(mong)
  })

  it.each(["caps", "paper_only"] as const)("%s: 1000 dòng thì gửi được, 1001 dòng thì không", (ten) => {
    const dong = (n: number) => duoc(capsPutBodySchema, { ...SO, [ten]: Array.from({ length: n }, () => SO[ten][0]) })
    expect([dong(1000), dong(1001)]).toEqual([true, false])
  })

  it("tên ngành đếm sau khi gộp khoảng trắng, như máy chủ", () => {
    const ten = (major_label: string) => duoc(capsPutBodySchema, { ...SO, paper_only: [{ ...SO.paper_only[0], major_label }] })
    expect([ten("   "), ten("ạ".repeat(255)), ten("ạ".repeat(256)), ten(`  ${"a".repeat(200)}${" ".repeat(100)}b  `)]).toEqual([false, true, false, true])
  })

  it("dòng theo tên không mang được mã ngành, kể cả null: số của ngành chỉ đi ở `caps`", () => {
    const goc = (offering_academic_info_id: unknown) =>
      duoc(capsPutBodySchema, { ...SO, paper_only: [{ ...SO.paper_only[0], offering_academic_info_id }] })
    expect([goc(null), goc(41)]).toEqual([false, false])
  })

  it("lý do sửa dấu: 1 tới 500 ký tự sau khi cắt khoảng trắng", () => {
    const ly_do = (reason: string) => duoc(removalMarkBodySchema, { ...DAU, reason })
    expect([ly_do(" \n "), ly_do("x"), ly_do("😀".repeat(500)), ly_do("ạ".repeat(501))]).toEqual([false, true, true, false])
  })
})
