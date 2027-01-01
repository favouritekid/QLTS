/**
 * GĐ2-B F0 — schema lần xét nháp (HĐ4 bản 4 §3, §9; thiết kế giao diện GĐ2-B §6.1, §6.2 F0):
 *  - đọc đúng các ví dụ HĐ4 §9 (E5 đã huỷ + ba dòng E9);
 *  - trường lạ bị BỎ QUA (thêm trường là thay đổi "không phá", HĐ4 §1.8);
 *  - tab / trạng thái / mã / hành động lạ KHÔNG làm hỏng parse (GĐ2-C thêm giá trị);
 *  - điểm GIỮ chuỗi ("18.50" không thành 18.5), điểm dạng số ⇒ lỗi hợp đồng (HĐ3); `null` giữ nguyên `null`;
 *  - thân gửi đi `.strict()` (máy chủ `extra = "forbid"`), lý do huỷ đếm theo KÝ TỰ như `len()` của máy chủ.
 * Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import { thieuTungKhoa } from "@/test/schema-keys"
import {
  E9_BANG_DIEM_CHO_CUOI,
  E9_MAT_CAU_HINH_GIAY,
  E9_THIEU_GIAY,
  decisionGia,
  floorCandidateGia,
  floorCandidatesGia,
  floorGia,
  listItemGia,
  memberDetailGia,
  memberGia,
  memberPageGia,
  pageGia,
  runDanhSachGia,
  runGia,
  runSummaryGia,
  sessionDaHuyGia,
  sessionDaKhoaGia,
  sessionDanhSachGia,
  sessionGia,
  truocS1Gia,
  truocS2Gia,
} from "@/test/mocks/review-sessions-data"

import {
  floorCandidatesSchema,
  memberDetailSchema,
  memberPageSchema,
  reviewFloorsPutBodySchema,
  reviewMemberRemoveBodySchema,
  reviewMemberSearchBodySchema,
  reviewRunCreateBodySchema,
  reviewSessionCancelBodySchema,
  reviewSessionCreateBodySchema,
  rowPageSchema,
  rowSchema,
  runPageSchema,
  runSchema,
  sessionPageSchema,
  sessionSchema,
} from "./review-sessions"

describe("HĐ4 §9 — đọc đúng ví dụ của hợp đồng", () => {
  it("E5 đã huỷ: floors rỗng, available_actions rỗng, lý do + người huỷ giữ nguyên", () => {
    const s = sessionSchema.parse(sessionDaHuyGia())
    expect(s.status).toBe("cancelled")
    expect(s.floors).toEqual([])
    expect(s.available_actions).toEqual([])
    expect(s.cancel_reason).toBe("<lý do>")
    expect(s.cancelled_by_user_id).toBe(1)
    expect(s.latest_done_run_id).toBe(11)
  })

  it("E9 dòng mất cấu hình giấy: document_gaps null, mọi trường không áp dụng là null (không thành 0 / rỗng)", () => {
    const r = rowSchema.parse(E9_MAT_CAU_HINH_GIAY)
    expect(r.reason_codes).toEqual(["document_config_missing"])
    expect(r.document_gaps).toBeNull()
    expect(r.review_total).toBeNull()
    expect(r.rank_in_major).toBeNull()
    expect(r.within_seats).toBeNull()
    expect(r.ethnic_priority_state).toBeNull()
    expect(r.considered_choice).toBeNull()
  })

  it("E9 dòng thiếu giấy: document_gaps giữ đúng hai danh sách mã", () => {
    const r = rowSchema.parse(E9_THIEU_GIAY)
    expect(r.document_gaps).toEqual({ missing: ["hoc_ba_thpt"], not_verified: ["giay_khai_sinh"] })
  })

  it("E9 dòng needs_decision: điểm là CHUỖI giữ nguyên, per_choice giữ thứ tự máy chủ", () => {
    const r = rowSchema.parse(E9_BANG_DIEM_CHO_CUOI)
    expect(r.review_total).toBe("18.50")
    expect(typeof r.review_total).toBe("string")
    expect(r.score_parts).toEqual({ subject_total: "17.00", area: "0.50", object: "1.00", priority_total: "1.50" })
    expect(r.floor_score).toBe("15.00")
    expect(r.per_choice.map((c) => c.choice_id)).toEqual([5001, 5002])
    expect(r.per_choice[1].review_total).toBeNull()
  })

  it("E8 lượt đã xong: remaining_after_auto ÂM giữ nguyên (không tự tính lại)", () => {
    const run = runSchema.parse(runGia())
    expect(run.quota_view?.groups[0].remaining_after_auto).toBe(-2)
    expect(run.inputs.floors).toEqual([{ offering_academic_info_id: 41, floor_score: "15.00" }])
  })
})

describe("R20 — cờ rule_outdated của lượt (máy chủ 676432fa)", () => {
  it("false / true giữ nguyên (vắng khoá: xem nhóm máy chủ trước S1) — ở RunOut, RunSummaryOut và SessionOut.latest_run", () => {
    expect(runSchema.parse(runGia()).rule_outdated).toBe(false)
    expect(runSchema.parse(runGia({ rule_outdated: true })).rule_outdated).toBe(true)
    expect(sessionSchema.parse(sessionGia()).latest_run?.rule_outdated).toBe(false)
    const s = sessionSchema.parse(sessionGia({ latest_run: { ...(sessionGia().latest_run as object), rule_outdated: true } }))
    expect(s.latest_run?.rule_outdated).toBe(true)
  })
})

describe("HĐ4 §1.8 — trường lạ bị bỏ qua, giá trị lạ không làm hỏng parse", () => {
  it("trường lạ ở SessionOut, ở dòng E9 và ở trang ⇒ parse được, trường lạ bị bỏ", () => {
    const s = sessionSchema.parse({ ...sessionGia(), truong_moi_cua_gd2c: 1 }) as Record<string, unknown>
    expect(s).not.toHaveProperty("truong_moi_cua_gd2c")
    const r = rowSchema.parse({ ...E9_BANG_DIEM_CHO_CUOI, truong_moi_cua_dong: "<giá trị>", effective_selection: null }) as Record<string, unknown>
    // `unit_name` từng là ví dụ trường lạ ở đây — nay là trường THẬT (S7, phụ lục S3/S7) nên đổi sang tên lạ khác.
    expect(r).not.toHaveProperty("truong_moi_cua_dong")
    const p = sessionPageSchema.parse({ ...pageGia([listItemGia()]), them: true }) as Record<string, unknown>
    expect(p).not.toHaveProperty("them")
  })

  it("trạng thái / hành động lạ (GĐ2-C `locked`, `lock`) ⇒ parse được, giữ nguyên chữ máy chủ", () => {
    const s = sessionSchema.parse(sessionGia({ status: "trang_thai_moi", available_actions: ["cancel", "lock"] }))
    expect(s.status).toBe("trang_thai_moi")
    expect(s.available_actions).toEqual(["cancel", "lock"])
  })

  it("tab / mã lý do / cờ / gợi ý lạ (GĐ2-C `excluded`) ⇒ parse được", () => {
    const r = rowSchema.parse({
      ...E9_MAT_CAU_HINH_GIAY,
      tab: "excluded",
      reason_codes: ["ma_ly_do_moi"],
      flags: ["co_moi"],
      decision_hints: ["goi_y_moi"],
      ethnic_priority_state: "gia_tri_moi",
    })
    expect(r.tab).toBe("excluded")
    expect(r.reason_codes).toEqual(["ma_ly_do_moi"])
    const page = rowPageSchema.parse({ ...pageGia([]), tab_counts: { auto: 0, excluded: 3 } })
    expect(page.tab_counts).toEqual({ auto: 0, excluded: 3 })
  })
})

describe("S1 — giao diện mới đọc được máy chủ TRƯỚC S1 (Codex S2: hai ảnh lệch phiên bản lúc triển khai / lùi)", () => {
  const cu = (o: unknown): unknown => truocS1Gia(o)

  it("E3: thiếu cả bốn trường ⇒ lần xét toàn năm, xem được lượt, kết quả không bị coi là cũ", () => {
    const s = sessionSchema.parse(cu(sessionGia()))
    expect([s.scope_kind, s.old_decision, s.member_count, s.can_view_runs]).toEqual(["year", null, null, true])
    expect(s.latest_run?.input_outdated).toBe(false)
  })

  it("E2: thiếu trường ở trang và ở dòng ⇒ vẫn tạo được lần xét toàn năm, KHÔNG có phạm vi danh sách", () => {
    const p = sessionPageSchema.parse(cu(pageGia([listItemGia()])))
    expect([p.can_create, p.supports_list_scope]).toEqual([true, false])
    expect([p.items[0].scope_kind, p.items[0].old_decision, p.items[0].member_count]).toEqual(["year", null, null])
  })

  it("E2 rỗng của máy chủ cũ ⇒ như trên (không có dòng nào để nhận dạng)", () => {
    const p = sessionPageSchema.parse(cu(pageGia([])))
    expect([p.can_create, p.supports_list_scope]).toEqual([true, false])
  })

  it("E7, E8: không khoá S1 nào ⇒ lượt toàn năm, chưa cũ", () => {
    const r = runSchema.parse(cu(runGia()))
    expect([r.scope_kind, r.input_outdated]).toEqual(["year", false])
    const p = runPageSchema.parse(cu(pageGia([sessionGia().latest_run as Record<string, unknown>])))
    expect([p.items[0].scope_kind, p.items[0].input_outdated]).toEqual(["year", false])
    expect([p.scope_kind, p.supports_list_scope]).toEqual(["year", false])
  })

  it("E7 rỗng của máy chủ cũ ⇒ trang toàn năm (không có lượt nào để nhận dạng)", () => {
    const p = runPageSchema.parse(cu(pageGia([])))
    expect([p.scope_kind, p.supports_list_scope]).toEqual(["year", false])
  })

  it("rule_outdated của máy chủ cũ được giữ; máy chủ cũ hơn nữa chưa có khoá ấy ⇒ false", () => {
    expect(runSchema.parse(cu(runGia({ rule_outdated: true }))).rule_outdated).toBe(true)
    expect(runSchema.parse(truocS1Gia(runGia(), ["rule_outdated"])).rule_outdated).toBe(false)
  })

  it.each([
    ["can_view_runs", null],
    ["member_count", "2"],
    ["old_decision", { number: "1" }],
  ])("CÓ khoá %s mà sai kiểu ⇒ vẫn là lỗi hợp đồng (mặc định chỉ cho khoá vắng)", (khoa, gia) => {
    expect(sessionSchema.safeParse(sessionGia({ [khoa]: gia })).success).toBe(false)
  })

  describe("máy chủ CÓ S1 mà thiếu một khoá ⇒ lỗi hợp đồng, không đoán là được phép (Codex lần 2, R3)", () => {
    const thieu = (o: Record<string, unknown>, khoa: string) => {
      const ra = { ...o }
      delete ra[khoa]
      return ra
    }

    it("đối chứng: đủ khoá ⇒ đọc được, có phạm vi danh sách", () => {
      expect(sessionPageSchema.parse(pageGia([listItemGia()])).supports_list_scope).toBe(true)
      expect(sessionPageSchema.parse(pageGia([], { can_create: false })).can_create).toBe(false)
      expect(sessionSchema.safeParse(sessionGia()).success).toBe(true)
    })

    // Mất ĐÚNG MỘT khoá, kể cả khoá mà bộ nhận dạng dựa vào (Codex lần 3, V2). Ban thư ký: `can_view_runs: false` không được thành `true`.
    const THU_KY = {
      scope_kind: "list",
      old_decision: null,
      member_count: 2,
      can_view_runs: false,
      latest_run: runSummaryGia({ scope_kind: "list" }),
    }
    const KHOA_LAN_XET = ["scope_kind", "old_decision", "member_count", "can_view_runs"]
    const luotGanNhat = () => sessionGia().latest_run as Record<string, unknown>

    it.each(KHOA_LAN_XET)("E3: thiếu %s", (khoa) => {
      expect(sessionSchema.safeParse(sessionGia(THU_KY)).success).toBe(true)
      expect(sessionSchema.safeParse(thieu(sessionGia(THU_KY), khoa)).success).toBe(false)
      expect(sessionSchema.safeParse(thieu(sessionGia({ ...THU_KY, latest_run: null }), khoa)).success).toBe(false)
    })

    it("E3: mất cả bốn khoá của lần xét, chỉ lượt gần nhất còn khoá S1", () => {
      const hong = KHOA_LAN_XET.reduce(thieu, sessionGia())
      expect(sessionSchema.safeParse(hong).success).toBe(false)
    })

    it.each(["can_create", "supports_list_scope"])("E2: trang thiếu %s, có dòng hay rỗng", (khoa) => {
      expect(sessionPageSchema.safeParse(thieu(pageGia([listItemGia()]), khoa)).success).toBe(false)
      expect(sessionPageSchema.safeParse(thieu(pageGia([]), khoa)).success).toBe(false)
    })

    it.each(["scope_kind", "old_decision", "member_count"])("E2: một dòng thiếu %s", (khoa) => {
      expect(sessionPageSchema.safeParse(pageGia([listItemGia(), thieu(listItemGia(), khoa)])).success).toBe(false)
    })

    it("E2: một dòng không mang khoá S1 nào trong trang của máy chủ có S1", () => {
      const dong = cu(listItemGia()) as Record<string, unknown>
      expect(sessionPageSchema.safeParse(pageGia([dong])).success).toBe(false)
    })

    it.each(["scope_kind", "input_outdated", "rule_outdated"])("E2, E3, E7: lượt thiếu %s", (khoa) => {
      const run = thieu(luotGanNhat(), khoa)
      expect(sessionSchema.safeParse(sessionGia({ latest_run: run })).success).toBe(false)
      expect(sessionPageSchema.safeParse(pageGia([listItemGia({ latest_run: run })])).success).toBe(false)
      expect(runPageSchema.safeParse(pageGia([run])).success).toBe(false)
    })

    it("E3, E7: một lượt không mang khoá S1 nào trong phản hồi của máy chủ có S1", () => {
      expect(sessionSchema.safeParse(sessionGia({ latest_run: cu(luotGanNhat()) })).success).toBe(false)
      const dong = cu(luotGanNhat()) as Record<string, unknown>
      expect(runPageSchema.safeParse(pageGia([luotGanNhat(), dong])).success).toBe(false)
    })

    it.each(["scope_kind", "input_outdated", "rule_outdated"])("E8: lượt toàn năm thiếu %s", (khoa) => {
      expect(runSchema.safeParse(runGia()).success).toBe(true)
      expect(runSchema.safeParse(thieu(runGia(), khoa)).success).toBe(false)
    })

    it("E8: lượt theo danh sách mất cả hai khoá S1 của lượt, chỉ còn phạm vi trong đầu vào", () => {
      expect(runSchema.safeParse(runDanhSachGia()).success).toBe(true)
      expect(runSchema.safeParse(["scope_kind", "input_outdated"].reduce(thieu, runDanhSachGia())).success).toBe(false)
    })

    // Codex lần 4 W2: trang chỉ có MỘT lượt thì không còn lượt nào khác để nhận ra máy chủ mới ⇒ khoá của chính trang.
    it("E7: trang có đúng một lượt, lượt ấy mất cả hai khoá S1", () => {
      expect(runPageSchema.safeParse(pageGia([luotGanNhat()])).success).toBe(true)
      const dong = cu(luotGanNhat()) as Record<string, unknown>
      expect(runPageSchema.safeParse(pageGia([dong])).success).toBe(false)
    })

    // Codex lần 5 X2: trang rỗng của lần xét theo danh sách mất `scope_kind` từng được đọc thành trang toàn năm.
    it.each(["scope_kind", "supports_list_scope"])("E7: trang thiếu %s, có lượt hay rỗng", (khoa) => {
      expect(runPageSchema.safeParse(pageGia([], { scope_kind: "list" })).success).toBe(true)
      expect(runPageSchema.safeParse(thieu(pageGia([], { scope_kind: "list" }), khoa)).success).toBe(false)
      expect(runPageSchema.safeParse(thieu(pageGia([luotGanNhat()]), khoa)).success).toBe(false)
    })

    // Codex lần 6 Y2: máy chủ có S1 chỉ gửi `true`; `false` là giá trị giao diện tự bù cho máy chủ cũ, không được nhận từ dây.
    it.each([false, null, "true"])("E2, E7: supports_list_scope = %s từ máy chủ", (gia) => {
      const over = { supports_list_scope: gia }
      expect(sessionPageSchema.safeParse(pageGia([listItemGia()], over)).success).toBe(false)
      expect(sessionPageSchema.safeParse(pageGia([], over)).success).toBe(false)
      expect(runPageSchema.safeParse(pageGia([luotGanNhat()], over)).success).toBe(false)
      expect(runPageSchema.safeParse(pageGia([], { ...over, scope_kind: "list" })).success).toBe(false)
    })

    it("E7: trang mất khoá phạm vi mà lượt còn khoá S1", () => {
      expect(runPageSchema.safeParse(thieu(pageGia([luotGanNhat()]), "scope_kind")).success).toBe(false)
    })

    const KHOA_DAU_VAO = ["scope_kind", "member_count", "member_set_sha256"]
    it.each(KHOA_DAU_VAO)("E8: lượt theo danh sách thiếu %s trong đầu vào", (khoa) => {
      const inputs = thieu(runDanhSachGia().inputs as Record<string, unknown>, khoa)
      expect(runSchema.safeParse(runDanhSachGia({ inputs })).success).toBe(false)
    })

    it.each(KHOA_DAU_VAO)("E8: mất cả hai khoá của lượt, đầu vào chỉ còn %s", (khoa) => {
      const day_du = runDanhSachGia().inputs as Record<string, unknown>
      const inputs = { ...(runGia().inputs as object), [khoa]: day_du[khoa] }
      expect(runSchema.safeParse(["scope_kind", "input_outdated"].reduce(thieu, runGia({ inputs }))).success).toBe(false)
    })
  })

  describe("hai chỗ trong một phản hồi nói khác nhau về phạm vi ⇒ lỗi hợp đồng", () => {
    const LUOT_DS = runSummaryGia({ scope_kind: "list" })

    it("đối chứng: cùng nói theo danh sách ⇒ đọc được", () => {
      expect(sessionSchema.safeParse(sessionDanhSachGia()).success).toBe(true)
      expect(runPageSchema.safeParse(pageGia([LUOT_DS], { scope_kind: "list" })).success).toBe(true)
      const dong = listItemGia({ scope_kind: "list", member_count: 0, latest_run: LUOT_DS })
      expect(sessionPageSchema.safeParse(pageGia([dong])).success).toBe(true)
    })

    it("E3, E2: lần xét và lượt gần nhất", () => {
      expect(sessionSchema.safeParse(sessionGia({ latest_run: LUOT_DS })).success).toBe(false)
      expect(sessionSchema.safeParse(sessionDanhSachGia({ latest_run: runSummaryGia() })).success).toBe(false)
      expect(sessionPageSchema.safeParse(pageGia([listItemGia({ latest_run: LUOT_DS })])).success).toBe(false)
    })

    it("E3, E2: số em có giá trị đúng khi lần xét theo danh sách", () => {
      expect(sessionSchema.safeParse(sessionDanhSachGia({ member_count: null })).success).toBe(false)
      expect(sessionSchema.safeParse(sessionGia({ member_count: 2 })).success).toBe(false)
      expect(sessionPageSchema.safeParse(pageGia([listItemGia({ member_count: 2 })])).success).toBe(false)
    })

    it("E3, E2: Quyết định cũ chỉ có ở lần xét theo danh sách", () => {
      const over = { old_decision: { number: "1786", signed_on: "2026-08-12" } }
      expect(sessionSchema.safeParse(sessionDanhSachGia(over)).success).toBe(true)
      expect(sessionSchema.safeParse(sessionGia(over)).success).toBe(false)
      expect(sessionPageSchema.safeParse(pageGia([listItemGia(over)])).success).toBe(false)
    })

    it("E3, E7, E8: 'đầu vào đã đổi' chỉ có ở lượt theo danh sách", () => {
      const over = { input_outdated: true, config_changed_since_run: true }
      expect(runSchema.safeParse(runDanhSachGia(over)).success).toBe(true)
      expect(runSchema.safeParse(runGia(over)).success).toBe(false)
      expect(runPageSchema.safeParse(pageGia([runSummaryGia({ ...over, scope_kind: "list" })], { scope_kind: "list" })).success).toBe(true)
      expect(runPageSchema.safeParse(pageGia([runSummaryGia(over)])).success).toBe(false)
      expect(sessionSchema.safeParse(sessionGia({ latest_run: runSummaryGia(over) })).success).toBe(false)
    })

    // Codex lần 7 Z2: máy chủ tính hai cờ của lượt theo danh sách bằng một vị từ. Lượt toàn năm: cờ cấu hình bật một mình là bình thường.
    it.each([
      [true, true, true],
      [false, false, true],
      [true, false, false],
      [false, true, false],
    ])("E2, E3, E7, E8: lượt theo danh sách có cờ cấu hình = %s, đầu vào đã đổi = %s ⇒ đọc được: %s", (cauHinh, dauVao, docDuoc) => {
      const over = { config_changed_since_run: cauHinh, input_outdated: dauVao }
      const luot = runSummaryGia({ ...over, scope_kind: "list" })
      const dong = listItemGia({ scope_kind: "list", member_count: 2, latest_run: luot })
      expect(runSchema.safeParse(runDanhSachGia(over)).success).toBe(docDuoc)
      expect(sessionSchema.safeParse(sessionDanhSachGia({ latest_run: luot })).success).toBe(docDuoc)
      expect(runPageSchema.safeParse(pageGia([luot], { scope_kind: "list" })).success).toBe(docDuoc)
      expect(sessionPageSchema.safeParse(pageGia([dong])).success).toBe(docDuoc)
    })

    it("lượt toàn năm: cờ cấu hình bật một mình vẫn đọc được", () => {
      const over = { config_changed_since_run: true }
      expect(runSchema.safeParse(runGia(over)).success).toBe(true)
      expect(sessionSchema.safeParse(sessionGia({ latest_run: runSummaryGia(over) })).success).toBe(true)
    })

    it("E7: trang và lượt", () => {
      expect(runPageSchema.safeParse(pageGia([LUOT_DS])).success).toBe(false)
      expect(runPageSchema.safeParse(pageGia([runSummaryGia()], { scope_kind: "list" })).success).toBe(false)
    })

    it("E8: lượt và đầu vào", () => {
      expect(runSchema.safeParse(runDanhSachGia({ scope_kind: "year" })).success).toBe(false)
      expect(runSchema.safeParse(runGia({ scope_kind: "list" })).success).toBe(false)
    })

    it("E6, E8: đầu vào của lượt toàn năm vắng cả ba khoá, kể cả khi khoá ấy nói đúng 'year'", () => {
      const inputs = { ...(runGia().inputs as object), scope_kind: "year" }
      expect(runSchema.safeParse(runGia({ inputs })).success).toBe(false)
    })
  })

  it("phạm vi lạ ⇒ lỗi hợp đồng", () => {
    expect(sessionSchema.safeParse(sessionGia({ scope_kind: "khac" })).success).toBe(false)
  })
})

describe("S2 — giao diện mới đọc được máy chủ TRƯỚC S2 (hai ảnh lệch phiên bản lúc triển khai / lùi)", () => {
  const KHOA = ["locked_by_user_id", "locked_by_full_name", "locked_at", "unlocked_by_user_id", "unlocked_by_full_name", "unlocked_at", "unlock_reason"]

  it("E3: thiếu mọi khoá khoá / mở khoá ⇒ null, không đoán là đã khoá", () => {
    const s = sessionSchema.parse(truocS2Gia(sessionDanhSachGia())) as Record<string, unknown>
    expect(KHOA.map((k) => s[k])).toEqual(KHOA.map(() => null))
    expect(s).toEqual(sessionSchema.parse(sessionDanhSachGia()))
  })

  it("E9: dòng ghi trước S2 ⇒ không có nhóm bằng điểm, năm khoá của từng nguyện vọng là null", () => {
    const r = rowSchema.parse(truocS2Gia(E9_BANG_DIEM_CHO_CUOI))
    expect(r.seat_ties).toEqual([])
    expect([r.considered_choice?.offering_id, r.considered_choice?.admission_path_id]).toEqual([12, 88])
    const c = r.per_choice[0]
    expect([c.offering_id, c.admission_path_id, c.tuition_major_matches, c.offering_inactive, c.major_inactive]).toEqual([
      null, null, null, null, null,
    ])
  })

  it("M1, M2: em chưa có kết quả, không có phần quyết", () => {
    const em = memberPageSchema.parse(truocS2Gia(memberPageGia())).items[0]
    expect([em.outcome, em.outcome_label, em.decision_source]).toEqual([null, null, null])
    expect(memberDetailSchema.parse(truocS2Gia(memberDetailGia())).decision).toBeNull()
  })

  it("E8: lượt chạy trước khi có số tối đa ⇒ hai khoá vẫn vắng, không thành rỗng", () => {
    const inputs = runSchema.parse(truocS2Gia(runDanhSachGia())).inputs
    expect([inputs.session_caps, inputs.session_caps_unmatched]).toEqual([undefined, undefined])
  })

  it("máy chủ có S2: giữ nguyên mọi giá trị", () => {
    const khoa = sessionSchema.parse(sessionDaKhoaGia())
    expect([khoa.status, khoa.locked_by_user_id, khoa.locked_at, khoa.available_actions]).toEqual(["locked", 1, "2026-12-29T03:00:00Z", []])
    const mo = sessionSchema.parse(sessionDanhSachGia({ unlocked_by_user_id: 1, unlocked_by_full_name: "<họ tên>", unlocked_at: "2026-12-29T04:00:00Z", unlock_reason: "<lý do>" }))
    expect([mo.unlocked_by_user_id, mo.unlocked_by_full_name, mo.unlock_reason]).toEqual([1, "<họ tên>", "<lý do>"])
    expect(rowSchema.parse(E9_BANG_DIEM_CHO_CUOI)).toEqual(E9_BANG_DIEM_CHO_CUOI)
    const chi_tiet = memberDetailGia({ item: memberGia({ outcome: "admitted", outcome_label: "Trúng", decision_source: "machine" }), row: E9_BANG_DIEM_CHO_CUOI, decision: decisionGia() })
    expect(memberDetailSchema.parse(chi_tiet)).toEqual(chi_tiet)
    expect(runSchema.parse(runDanhSachGia()).inputs.session_caps).toEqual([{ offering_academic_info_id: 41, max_admissions: 3 }])
  })

  it.each([
    ["seat_ties", rowSchema, E9_BANG_DIEM_CHO_CUOI, null],
    ["locked_at", sessionSchema, sessionGia(), 5],
    ["decision", memberDetailSchema, memberDetailGia(), {}],
  ])("CÓ khoá %s mà sai kiểu ⇒ vẫn là lỗi hợp đồng (bù chỉ cho khoá vắng)", (khoa, khuon, than, hong) => {
    expect(khuon.safeParse(than).success).toBe(true)
    expect(khuon.safeParse({ ...than, [khoa]: hong }).success).toBe(false)
  })

  it("lượt toàn năm mà mang số tối đa của lần xét ⇒ lỗi hợp đồng", () => {
    for (const khoa of ["session_caps", "session_caps_unmatched"]) {
      expect(runSchema.safeParse(runGia({ inputs: { ...(runGia().inputs as object), [khoa]: [] } })).success).toBe(false)
    }
  })

  it("đọc mềm ĐÚNG các khoá S2: mọi khoá khác của chi tiết một em vẫn bắt buộc", () => {
    const day_du = memberDetailGia({ row: E9_BANG_DIEM_CHO_CUOI, run: { id: 11, finished_at: "2026-11-24T02:12:14Z" } })
    const lot = thieuTungKhoa(day_du).filter(([, o]) => memberDetailSchema.safeParse(o).success).map(([d]) => d)
    expect(lot.sort()).toEqual(
      [
        ...["outcome", "outcome_label", "decision_source"].map((k) => `.item.${k}`),
        ".decision",
        ".row.seat_ties",
        ...["offering_id", "admission_path_id", "tuition_major_matches", "offering_inactive", "major_inactive"].map((k) => `.row.per_choice[0].${k}`),
      ].sort(),
    )
  })
})

describe("HĐ3 — điểm là chuỗi hai chữ số", () => {
  it("điểm dạng SỐ ⇒ lỗi hợp đồng (không lặng lẽ nhận 18.5)", () => {
    expect(rowSchema.safeParse({ ...E9_BANG_DIEM_CHO_CUOI, review_total: 18.5 }).success).toBe(false)
    expect(sessionSchema.safeParse(sessionGia({ floors: [floorGia({ floor_score: 15 })] })).success).toBe(false)
  })

  it("chuỗi điểm sai dạng (một chữ số thập phân) ⇒ lỗi hợp đồng", () => {
    expect(rowSchema.safeParse({ ...E9_BANG_DIEM_CHO_CUOI, floor_score: "15.5" }).success).toBe(false)
  })
})

describe("thân gửi đi `.strict()` (máy chủ extra = forbid)", () => {
  it("E1: khoá lạ ⇒ không gửi", () => {
    expect(reviewSessionCreateBodySchema.safeParse({ academic_year: 2026, admission_round_id: 7 }).success).toBe(true)
    expect(reviewSessionCreateBodySchema.safeParse({ academic_year: 2026, admission_round_id: 7, x: 1 }).success).toBe(false)
  })

  it("E4: khoá lạ ở dòng sàn (kiểu `bypass_quota`) ⇒ không gửi; điểm chuỗi dấu chấm ≤ 2 chữ số thập phân", () => {
    const ok = { version: 2, floors: [{ offering_academic_info_id: 41, floor_score: "15.50" }] }
    expect(reviewFloorsPutBodySchema.safeParse(ok).success).toBe(true)
    expect(
      reviewFloorsPutBodySchema.safeParse({ ...ok, floors: [{ offering_academic_info_id: 41, floor_score: "15.50", bypass_quota: true }] })
        .success,
    ).toBe(false)
    expect(reviewFloorsPutBodySchema.safeParse({ ...ok, floors: [{ offering_academic_info_id: 41, floor_score: "15,5" }] }).success).toBe(
      false,
    )
  })

  it("E5: lý do trắng ⇒ không gửi; đếm theo KÝ TỰ (1000 ký tự có dấu / emoji vẫn hợp lệ, 1001 thì không)", () => {
    expect(reviewSessionCancelBodySchema.safeParse({ version: 2, reason: "   \n " }).success).toBe(false)
    expect(reviewSessionCancelBodySchema.safeParse({ version: 2, reason: "lý do" }).success).toBe(true)
    const emoji = "😀".repeat(1000) // 2000 đơn vị UTF-16, 1000 ký tự — máy chủ (len của Python) nhận
    expect(reviewSessionCancelBodySchema.safeParse({ version: 2, reason: emoji }).success).toBe(true)
    expect(reviewSessionCancelBodySchema.safeParse({ version: 2, reason: "ạ".repeat(1001) }).success).toBe(false)
    expect(reviewSessionCancelBodySchema.safeParse({ version: 2, reason: "x", ghi_chu: "" }).success).toBe(false)
  })

  it("bỏ em: dấu 'đưa nhầm' chỉ có trong thân khi người bấm đánh dấu; khoá lạ ⇒ không gửi", () => {
    const than = { reason: "lý do", version: 2 }
    expect(reviewMemberRemoveBodySchema.parse(than)).toEqual(than)
    expect(reviewMemberRemoveBodySchema.parse({ ...than, as_mistake: true })).toEqual({ ...than, as_mistake: true })
    for (const hong of [{ ...than, as_mistake: "true" }, { ...than, them: 1 }, { ...than, reason: " " }, { ...than, reason: "ạ".repeat(501) }]) {
      expect(reviewMemberRemoveBodySchema.safeParse(hong).success).toBe(false)
    }
  })

  it("tìm trong danh sách: chữ rỗng, quá 100 ký tự hoặc khoá lạ ⇒ không gửi", () => {
    expect(reviewMemberSearchBodySchema.safeParse({ q: "an", result: "passed", page: 1, page_size: 50 }).success).toBe(true)
    for (const hong of [{ q: "" }, { q: "ạ".repeat(101) }, { q: "an", x: 1 }]) {
      expect(reviewMemberSearchBodySchema.safeParse(hong).success).toBe(false)
    }
  })

  it("E6: chỉ `evaluate` + session_version; kind khác hoặc khoá lạ ⇒ không gửi", () => {
    expect(reviewRunCreateBodySchema.safeParse({ kind: "evaluate", session_version: 2 }).success).toBe(true)
    expect(reviewRunCreateBodySchema.safeParse({ kind: "lock", session_version: 2 }).success).toBe(false)
    expect(reviewRunCreateBodySchema.safeParse({ kind: "evaluate", session_version: 2, bypass_floor: true }).success).toBe(false)
  })
})

describe("phụ lục HĐ4 E10 — FloorCandidatesOut (F2)", () => {
  it("đọc đúng ví dụ §1.4: hai cờ máy chủ giữ nguyên; chỉ tiêu 0 ≠ null; điểm giữ CHUỖI; floor_score null giữ null", () => {
    const e = floorCandidatesSchema.parse(
      floorCandidatesGia({
        items: [
          floorCandidateGia(),
          floorCandidateGia({
            offering_academic_info_id: 44,
            offering_id: 13,
            annual_admission_quota: 0,
            group_id: null,
            group_code: null,
            floor_score: null,
            state: "quota_closed",
            floor_applicable: false,
            floor_accepted: true,
          }),
        ],
        state_counts: { ok: 1, quota_closed: 1, quota_not_configured: 0, floor_missing: 0, group_missing: 0, deleted: 0 },
      }),
    )
    expect(e.session_version).toBe(2)
    expect(e.session_status).toBe("draft")
    expect(e.available_actions).toEqual(["edit_floors", "run_evaluate", "cancel"])
    expect(e.items[0].floor_score).toBe("15.00")
    expect(e.items[0].floor_applicable).toBe(true)
    expect(e.items[1].annual_admission_quota).toBe(0)
    expect(e.items[1].floor_score).toBeNull()
    expect(e.items[1].group_code).toBeNull()
    expect(e.items[1].floor_applicable).toBe(false)
    expect(e.items[1].floor_accepted).toBe(true)
    expect(e.state_counts.quota_closed).toBe(1)
  })

  it("state / hành động / trạng thái lạ và trường lạ ⇒ parse được (mở rộng được — HĐ4 §1.8)", () => {
    const e = floorCandidatesSchema.parse(
      floorCandidatesGia({
        session_status: "locked",
        available_actions: ["lock"],
        truong_moi: 1,
        items: [floorCandidateGia({ state: "trang_thai_moi", truong_moi: true })],
      }),
    )
    expect(e.items[0].state).toBe("trang_thai_moi")
    expect(e.available_actions).toEqual(["lock"])
    expect("truong_moi" in e).toBe(false)
  })

  it("điểm dạng SỐ, hoặc thiếu cờ floor_applicable / floor_accepted ⇒ lỗi hợp đồng (không tự bù cờ)", () => {
    expect(floorCandidatesSchema.safeParse(floorCandidatesGia({ items: [floorCandidateGia({ floor_score: 15 })] })).success).toBe(false)
    const thieuCo = (k: string) => {
      const item = floorCandidateGia()
      delete item[k]
      return floorCandidatesSchema.safeParse(floorCandidatesGia({ items: [item] })).success
    }
    expect(thieuCo("floor_applicable")).toBe(false)
    expect(thieuCo("floor_accepted")).toBe(false)
  })
})
