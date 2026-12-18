/**
 * Phẳng hoá cây đơn vị cho ô chọn của màn cấp quyền duyệt chéo. Quyền khớp ĐÚNG mã đơn vị (không tự gồm đơn vị con), còn
 * `GET /api/organization-units` chỉ trả đơn vị gốc — hàm này là chỗ duy nhất đưa đơn vị con vào ô chọn.
 * Biến thể phá dự kiến: bỏ đệ quy (chỉ gốc) ⇒ ca "gốc + con + cháu" ĐỎ; bỏ lọc `is_active` ⇒ ca "ngừng hoạt động" ĐỎ;
 * chỉ lọc từng nút nhưng vẫn đi tiếp vào con của nút ngừng ⇒ ca "bỏ cả nhánh" ĐỎ; sắp lại theo tên ⇒ ca "giữ thứ tự" ĐỎ.
 */
import { describe, expect, it } from "vitest"

import { flattenUnitOptions, UNIT_PATH_SEPARATOR, type UnitTreeNode } from "./unit-options"

function node(id: number, name: string, children: UnitTreeNode[] = [], isActive = true): UnitTreeNode {
  return { id, name, is_active: isActive, children }
}

describe("flattenUnitOptions", () => {
  it("gốc + con + cháu ⇒ đủ mọi đơn vị, đúng thứ tự trước (cha rồi con), nhãn là đường đi từ gốc", () => {
    const tree = [
      node(1, "Trường", [node(2, "Khoa A", [node(3, "Bộ môn A1")]), node(4, "Khoa B")]),
      node(5, "Trung tâm", [node(6, "Phòng Tuyển sinh")]),
    ]
    expect(flattenUnitOptions(tree)).toEqual([
      { id: 1, label: "Trường", depth: 0 },
      { id: 2, label: "Trường › Khoa A", depth: 1 },
      { id: 3, label: "Trường › Khoa A › Bộ môn A1", depth: 2 },
      { id: 4, label: "Trường › Khoa B", depth: 1 },
      { id: 5, label: "Trung tâm", depth: 0 },
      { id: 6, label: "Trung tâm › Phòng Tuyển sinh", depth: 1 },
    ])
    expect(UNIT_PATH_SEPARATOR).toBe(" › ")
  })

  it("đơn vị gốc: nhãn chỉ là tên (không dấu ngăn cách)", () => {
    expect(flattenUnitOptions([node(1, "Khoa Giả")]).map((o) => o.label)).toEqual(["Khoa Giả"])
  })

  it("đơn vị ngừng hoạt động bị loại", () => {
    const tree = [node(1, "Trường", [node(2, "Khoa còn", []), node(3, "Khoa ngừng", [], false)])]
    expect(flattenUnitOptions(tree).map((o) => o.id)).toEqual([1, 2])
  })

  it("đơn vị ngừng hoạt động ⇒ bỏ CẢ NHÁNH (con, cháu còn 'hoạt động' cũng không vào ô chọn)", () => {
    const tree = [
      node(1, "Trường", [
        node(2, "Khoa ngừng", [node(3, "Phòng con còn hoạt động", [node(4, "Cháu còn hoạt động")])], false),
        node(5, "Khoa còn"),
      ]),
      node(6, "Gốc ngừng", [node(7, "Con của gốc ngừng")], false),
    ]
    expect(flattenUnitOptions(tree).map((o) => o.id)).toEqual([1, 5])
  })

  it("giữ thứ tự máy chủ trả — không sắp lại theo tên", () => {
    const tree = [node(9, "Z gốc", [node(8, "Z con")]), node(1, "A gốc", [node(2, "A con")])]
    expect(flattenUnitOptions(tree).map((o) => o.id)).toEqual([9, 8, 1, 2])
  })

  it("`children` vắng / null / rỗng ⇒ vẫn đúng; đầu vào null / undefined / rỗng ⇒ []", () => {
    const thieuCon: UnitTreeNode[] = [
      { id: 1, name: "Không khoá children", is_active: true },
      { id: 2, name: "Con null", is_active: true, children: null },
      { id: 3, name: "Con rỗng", is_active: true, children: [] },
    ]
    expect(flattenUnitOptions(thieuCon).map((o) => o.id)).toEqual([1, 2, 3])
    expect(flattenUnitOptions(null)).toEqual([])
    expect(flattenUnitOptions(undefined)).toEqual([])
    expect(flattenUnitOptions([])).toEqual([])
  })

  it("tên trống / khoảng trắng ⇒ 'Đơn vị #id' (cùng quy ước tên đơn vị của danh sách quyền)", () => {
    const tree = [node(1, "  ", [node(2, "")])]
    expect(flattenUnitOptions(tree).map((o) => o.label)).toEqual(["Đơn vị #1", "Đơn vị #1 › Đơn vị #2"])
  })

  it("mã lặp / vòng lặp trong dữ liệu lệch ⇒ mỗi mã một lựa chọn, không đệ quy vô hạn", () => {
    const con: UnitTreeNode[] = []
    const vong: UnitTreeNode = { id: 1, name: "Vòng", is_active: true, children: con }
    con.push(vong, node(2, "Con"), node(2, "Con trùng mã"))
    const ra = flattenUnitOptions([vong, node(2, "Gốc trùng mã con")])
    expect(ra.map((o) => o.id)).toEqual([1, 2])
    expect(ra[1]?.label).toBe("Vòng › Con")
  })
})
