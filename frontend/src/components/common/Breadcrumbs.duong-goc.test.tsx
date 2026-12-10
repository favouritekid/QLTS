/**
 * NỢ-2 sau L3b (Codex rà mã L3b) — vụn bánh mì hỏi CÙNG hàm với cổng lối tắt (`isPathShownInMenu`): lớp đường trên ĐƯỜNG GỐC của vụn
 * rồi mục sở hữu đích hiệu lực. Trước đây chỉ làm nửa sau (`isPathVisible(navTargetOf(path), …)`) ⇒ không xét đường gốc như D9.
 *
 * Ca then chốt là bí danh `/admin/quota-tables` → `/quota-tables` (trỏ RA NGOÀI khu quản trị): Cán bộ là Thư ký (máy chủ trả
 * `/quota-tables`) có mục sở hữu đích đang hiện, nhưng proxy đẩy Cán bộ khỏi `/admin/*` ⇒ vụn `/admin/quota-tables` KHÔNG được là liên kết.
 *
 * Dựng `Breadcrumbs` THẬT; chỉ thay hai hook nguồn dữ liệu (đường dẫn hiện tại và danh sách menu) bằng giá trị TA điều khiển — danh sách
 * menu vẫn đi qua hai bộ lọc THẬT (`filterNavigationByPath` → `filterNavigationByServerPermissions`) trên bản kê thật.
 *
 * Biến thể phá dự kiến: về lại `isPathVisible(navTargetOf(crumb.path), …)` (bỏ lớp đường gốc) ⇒ ca Cán bộ ĐỎ (vụn thành liên kết);
 * bộ cũ (không có ca Thư ký) xanh.
 */
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { navigationConfig } from "@/lib/config/navigation"
import {
  filterNavigationByPath,
  filterNavigationByServerPermissions,
  flattenNavigation,
  type ServerNavPermission,
} from "@/lib/navigation/visibility"

const st = vi.hoisted(() => ({
  vun: [] as Array<{ path: string; label: string }>,
  vai: null as string | null,
  hrefMayChu: [] as string[],
}))

vi.mock("@/hooks/useNavigation", () => ({ useNavigation: () => ({ breadcrumbs: st.vun }) }))
vi.mock("@/hooks/useVisibleNavigation", async () => {
  const v = await import("@/lib/navigation/visibility")
  const { navigationConfig: cauHinh } = await import("@/lib/config/navigation")
  return {
    useVisibleNavigation: () => {
      const quyen: ServerNavPermission = { status: "ready", hrefs: new Set(st.hrefMayChu) }
      return {
        navigation: v.filterNavigationByServerPermissions(v.filterNavigationByPath(cauHinh.groups, st.vai), quyen),
        role: st.vai,
        permission: quyen,
        retry: () => undefined,
      }
    },
  }
})

import { Breadcrumbs } from "./Breadcrumbs"

const VUN = [
  { path: "/dashboard", label: "Trang chủ" },
  { path: "/admin/quota-tables", label: "Bảng chỉ tiêu (đường quản trị)" },
  { path: "/admin/quota-tables/x", label: "Chi tiết" },
]

/** Vụn KHÔNG cuối của `Breadcrumbs`: đường dẫn của liên kết, hoặc `null` nếu chỉ là chữ thường. */
function lienKetCua(nhan: string): string | null {
  const o = screen.getByText(nhan)
  const a = o.closest("a")
  return a === null ? null : a.getAttribute("href")
}

function veVoi(vai: string, hrefMayChu: string[]) {
  st.vun = VUN
  st.vai = vai
  st.hrefMayChu = hrefMayChu
  render(<Breadcrumbs />)
}

describe("Breadcrumbs — vụn dùng đúng cổng của menu (NỢ-2)", () => {
  it("neo: bản kê thật có mục /quota-tables và bộ lọc thật giữ nó cho Cán bộ khi máy chủ trả (không thì ca dưới xanh rỗng)", () => {
    const nav = filterNavigationByServerPermissions(
      filterNavigationByPath(navigationConfig.groups, "officer"),
      { status: "ready", hrefs: new Set(["/quota-tables"]) },
    )
    expect(flattenNavigation(nav).map((i) => i.href)).toContain("/quota-tables")
  })

  it("Cán bộ là Thư ký: vụn /admin/quota-tables (đường gốc trong khu quản trị) KHÔNG là liên kết dù mục sở hữu đích /quota-tables đang hiện", () => {
    veVoi("officer", ["/quota-tables"])
    expect(lienKetCua("Bảng chỉ tiêu (đường quản trị)")).toBeNull()
    // vụn đầu (trang chủ) giữ liên kết (PV-4) — chứng minh ca không xanh vì cả hàng vụn không vẽ
    expect(lienKetCua("Trang chủ")).toBe("/dashboard")
  })

  it("đối chứng: Admin cùng vụn ⇒ /admin/quota-tables LÀ liên kết (đường gốc trong khu của Admin, đích bí danh đang hiện)", () => {
    veVoi("admin", ["/quota-tables"])
    expect(lienKetCua("Bảng chỉ tiêu (đường quản trị)")).toBe("/admin/quota-tables")
  })
})
