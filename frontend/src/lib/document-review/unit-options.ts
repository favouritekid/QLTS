/**
 * Ô chọn đơn vị của màn Admin cấp quyền duyệt chéo — phẳng hoá CÂY đơn vị thành danh sách chọn.
 *
 * `GET /api/organization-units` chỉ trả đơn vị GỐC; đơn vị con nằm trong `children` (lồng nhiều tầng). Quyền duyệt chéo
 * khớp ĐÚNG mã đơn vị (không tự gồm đơn vị con), nên đơn vị con phải chọn được RIÊNG — dựng ô chọn từ mảng gốc thì Admin
 * không cấp được quyền cho đơn vị con.
 *
 *  - Thứ tự trước (cha rồi tới con, giữ thứ tự máy chủ trả); mỗi đơn vị một lựa chọn, giá trị gửi đi vẫn là `id`.
 *  - Chỉ đơn vị đang hoạt động. Đơn vị ngừng hoạt động ⇒ BỎ CẢ NHÁNH: khi máy chủ xoá mềm một đơn vị thì xoá mềm luôn mọi
 *    hậu duệ (`OrganizationRepository.soft_delete_recursive`), nên đơn vị con còn "hoạt động" dưới cha đã ngừng chỉ là dữ
 *    liệu lệch — không cấp quyền cho nhánh đó.
 *  - Nhãn là ĐƯỜNG ĐI từ gốc ("Trường › Phòng Tuyển sinh"); đơn vị gốc chỉ là tên. Dùng đường đi thay vì thụt đầu dòng vì
 *    khoảng trắng đầu dòng trong `<option>` bị trình duyệt gộp mất.
 */
import { unitRef } from "@/lib/review-sessions/row-labels"

export const UNIT_PATH_SEPARATOR = " › "

/** Phần tối thiểu của `OrganizationUnit` mà hàm cần (đơn vị đầy đủ gán thẳng được vào đây). */
export interface UnitTreeNode {
  id: number
  name: string
  is_active: boolean
  children?: readonly UnitTreeNode[] | null
}

export interface UnitOption {
  id: number
  /** Đường đi từ gốc, vd "Trường › Phòng Tuyển sinh"; đơn vị gốc chỉ là tên (trống ⇒ "Đơn vị #id"). */
  label: string
  /** 0 = đơn vị gốc. */
  depth: number
}

export function flattenUnitOptions(units: readonly UnitTreeNode[] | null | undefined): UnitOption[] {
  const options: UnitOption[] = []
  // Chặn mã lặp / vòng lặp trong dữ liệu lệch: một mã chỉ một lựa chọn, không đệ quy vô hạn.
  const seen = new Set<number>()
  const visit = (nodes: readonly UnitTreeNode[] | null | undefined, parentPath: readonly string[]) => {
    for (const node of nodes ?? []) {
      if (!node.is_active || seen.has(node.id)) continue
      seen.add(node.id)
      const path = [...parentPath, unitRef(node.id, node.name)]
      options.push({ id: node.id, label: path.join(UNIT_PATH_SEPARATOR), depth: parentPath.length })
      visit(node.children, path)
    }
  }
  visit(units, [])
  return options
}
