/**
 * Khoá máy chủ giả MẶC ĐỊNH của lượt L2 (`src/test/mocks/handlers/navigation.ts`). Dữ liệu giả.
 *
 * Vì sao: tệp ấy được `src/test/setup.ts` nạp trước mọi tệp test. CI 06-12 (`ci/l2-5fc13036`): nó import tĩnh
 * `@/lib/api/council-documents` ⇒ kéo `@/lib/api/client` vào lúc setup ⇒ `vi.mock("axios")` của
 * `client.interceptor.test.ts` không còn tác dụng (đỏ 35/35) và `vi.mock("@/lib/api/client")` của
 * `client.realtime-suspended.test.ts` cũng vậy (đỏ 1). Hai tệp ấy là phép kiểm HÀNH VI; ca dưới đây là khoá TĨNH để lỗi bị
 * chỉ đúng chỗ, cộng khoá các hằng số mà máy chủ giả buộc phải viết thẳng.
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"
import { COUNCIL_DOCUMENTS_PREFIX_GIA, MENU_API_URL } from "@/test/mocks/handlers/navigation"
import { MOI_HREF_BAN_KE } from "@/test/navigation-test-helpers"

const TEP = path.resolve(__dirname, "../../test/mocks/handlers/navigation.ts")

describe("máy chủ giả mặc định L2", () => {
  it("chỉ import TĨNH `msw` — mọi module ứng dụng phải nạp động trong handler", () => {
    const nguon = fs.readFileSync(TEP, "utf8")
    // Mọi câu import / export tĩnh có `from` (kể cả `import type`, nhiều dòng): lấy chuỗi nguồn sau `from`.
    const coFrom = [...nguon.matchAll(/^\s*(?:import|export)\b[^;"'`]*?\bfrom\s*["']([^"']+)["']/gm)].map((m) => m[1])
    // `import "x"` trần (chỉ chạy tác dụng phụ).
    const tran = [...nguon.matchAll(/^\s*import\s*["']([^"']+)["']/gm)].map((m) => m[1])
    expect([...coFrom, ...tran]).toEqual(["msw"])
  })

  it("đường API hội đồng viết thẳng = hằng số của ứng dụng", () => {
    expect(COUNCIL_DOCUMENTS_PREFIX_GIA).toBe(COUNCIL_DOCUMENTS_PREFIX)
  })

  it("API menu mặc định trả ĐỦ bản kê + đúng hợp đồng", async () => {
    const r = await fetch(MENU_API_URL)
    expect(r.status).toBe(200)
    expect(await r.json()).toEqual({ hrefs: [...MOI_HREF_BAN_KE], contract: REQUIRED_NAV_CONTRACT })
  })

  it("API quyền hội đồng mặc định trả đúng bộ cờ TẮT của ứng dụng", async () => {
    const r = await fetch(MENU_API_URL.replace("/api/me/navigation", `${COUNCIL_DOCUMENTS_PREFIX}/quyen`))
    expect(r.status).toBe(200)
    expect(await r.json()).toEqual({ permissions: { ...NO_COUNCIL_PERMISSIONS } })
  })
})
