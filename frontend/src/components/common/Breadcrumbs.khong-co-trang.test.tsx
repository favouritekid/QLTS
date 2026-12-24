/**
 * Breadcrumb tự sinh từ từng đoạn của đường ⇒ bậc không có `page.tsx` (vd. `/review-sessions/2/runs`) từng thành liên kết tới trang 404.
 *
 *  - ca quét: `PATHS_WITHOUT_PAGE` = ĐÚNG tập bậc cha thiếu trang trong `app/(dashboard)`. Thêm trang con mà quên trang cha ⇒ đỏ;
 *    trang cha được dựng mà còn trong danh sách ⇒ đỏ;
 *  - ca vẽ: `Breadcrumbs` + `getBreadcrumbs` THẬT, menu Admin đủ mục ⇒ bậc ấy là chữ thường, bậc có trang vẫn là liên kết.
 */
import fs from "node:fs"
import path from "node:path"

import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { PATHS_WITHOUT_PAGE, getBreadcrumbs } from "@/lib/navigation/routes"

const st = vi.hoisted(() => ({ duong: "/" }))
vi.mock("next/navigation", () => ({
  usePathname: () => st.duong,
  useRouter: () => ({ push: vi.fn(), back: vi.fn() }),
}))
vi.mock("@/hooks/useVisibleNavigation", async () => {
  const { navigationConfig } = await import("@/lib/config/navigation")
  return { useVisibleNavigation: () => ({ navigation: navigationConfig.groups, role: "admin" }) }
})

import { Breadcrumbs } from "./Breadcrumbs"

const GOC = path.resolve(__dirname, "../../app/(dashboard)")

/** Đường (dạng `[id]`) của mọi thư mục có `page.tsx`; nhóm `(…)` không thành đoạn đường. */
function duongCoTrang(thuMuc = GOC, duong = ""): string[] {
  return fs.readdirSync(thuMuc, { withFileTypes: true }).flatMap((muc) => {
    if (!muc.isDirectory()) return muc.name === "page.tsx" ? [duong || "/"] : []
    return duongCoTrang(path.join(thuMuc, muc.name), /^\(.*\)$/.test(muc.name) ? duong : `${duong}/${muc.name}`)
  })
}

function veTai(duong: string) {
  st.duong = duong
  render(<Breadcrumbs />)
}
const lienKet = (nhan: string) => screen.getByText(nhan).closest("a")?.getAttribute("href") ?? null

describe("Breadcrumbs — bậc không có trang", () => {
  it("PATHS_WITHOUT_PAGE = đúng tập bậc cha thiếu page.tsx", () => {
    const co = new Set(duongCoTrang())
    expect(co.size).toBeGreaterThan(50) // neo: quét trúng kho trang
    const thieu = new Set<string>()
    for (const d of co) {
      for (let cha = path.posix.dirname(d); cha !== "/" && cha !== "."; cha = path.posix.dirname(cha)) {
        if (!co.has(cha)) thieu.add(cha)
      }
    }
    expect([...thieu].sort()).toEqual([...PATHS_WITHOUT_PAGE].sort())
  })

  it("trang lượt kiểm: 'Lượt kiểm' là chữ thường, 'Lần xét tuyển' và số lần xét vẫn là liên kết", () => {
    veTai("/review-sessions/12/runs/34")
    expect(lienKet("Lượt kiểm")).toBeNull()
    expect(lienKet("Lần xét tuyển")).toBe("/review-sessions")
    expect(lienKet("12")).toBe("/review-sessions/12")
  })

  it.each([
    ["/dashboard/drilldown/cohorts", "/dashboard/drilldown"],
    ["/admin/notification-rules/5/edit", "/admin/notification-rules/5"],
  ])("%s ⇒ %s không là liên kết", (duong, bac) => {
    expect(getBreadcrumbs(duong).find((c) => c.path === bac)?.hasNoPage).toBe(true)
    veTai(duong)
    expect(screen.getAllByRole("link").map((a) => a.getAttribute("href"))).not.toContain(bac)
  })

  it("chỉ khớp trọn bậc: trang con và trang cha của bậc ấy không mang cờ", () => {
    expect(getBreadcrumbs("/review-sessions/12/runs/34").filter((c) => c.hasNoPage).map((c) => c.path)).toEqual([
      "/review-sessions/12/runs",
    ])
  })
})
