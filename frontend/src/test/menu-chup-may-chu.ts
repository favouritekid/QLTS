/**
 * BẢN CHỤP menu máy chủ theo vai — bản TS (DỮ LIỆU TEST), kế hoạch L3b bản 2 §7.3 (thay bảng cấm `muc-bi-cam-theo-vai.ts`).
 *
 * "Máy chủ trả gì cho MỘT người chuẩn của vai" — chép ĐÚNG `MENU_SNAPSHOT_BY_ROLE` của
 * `Backend_FastAPI/app/core/menu_chup_tung_vai.py` (bản chụp viết tay, owner xác nhận 10-12-2026; đổi một mục = quyết định của
 * owner). Đây là bản sao thứ hai của dữ liệu máy chủ ⇒ BẮT BUỘC khoá bằng nhau (CLAUDE.md §7): ca K-L3b-6e
 * (`Backend_FastAPI/tests/unit/test_menu_dong_bo_quyen_catalog.py`, Tier 5) so TỪNG dòng, CÙNG thứ tự `href`, cùng thứ tự dòng;
 * lệch ⇒ đỏ. Sửa bản chụp ở máy chủ thì sửa tệp này CÙNG commit.
 * Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-2 duyệt 10-12-2026): hai dòng Quản lý bỏ `/admin/audit-logs` (21 / 19).
 *
 * Dùng ở test giao diện làm "máy chủ giả trả đúng bản chụp của vai" (ca F-L3b-2 / 3 / 9 / 10 …): sau L3b giao diện không còn
 * luật vai, nên "vai X không thấy mục Y" chỉ còn nghĩa "máy chủ không trả Y cho X" (hoặc lớp đường chặn) — đọc từ đây, không
 * viết lại bảng cấm.
 *
 * Định dạng cố ý đơn giản để bộ đọc phía máy chủ (6e) đọc được: mỗi dòng `khoá: [ "href", … ]`, chuỗi nháy kép, không biểu
 * thức, không hằng. Dòng `manager_no_unit` là MỘT người Quản lý chưa gán đơn vị (không phải vai Casbin).
 */

/** Khoá dòng "Quản lý chưa gán đơn vị" (= `MANAGER_NO_UNIT_KEY` của máy chủ). */
export const MANAGER_NO_UNIT = "manager_no_unit"

/** khoá dòng → danh sách `href` máy chủ trả, ĐÚNG thứ tự của bản Python. */
export const MENU_CHUP_MAY_CHU: Readonly<Record<string, readonly string[]>> = {
  admin: [
    "/dashboard",
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admin/pipeline",
    "/admin/distribution",
    "/admissions",
    "/document-batches",
    "/reopen-requests",
    "/admin/cross-review-grants",
    "/quota-tables",
    "/review-sessions",
    "/admin/council-documents",
    "/admin/review-secretaries",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/tuition-discount",
    "/admin/installment-plans",
    "/admin/collaborators",
    "/admin/commissions",
    "/admin/commission-policies",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/notification-rules",
    "/admin/notification-templates",
    "/admin/notification-deliveries",
    "/admin/notification-consents",
    "/admin/sms/contacts",
    "/admin/sms/campaigns",
    "/admin/sms/reports",
    "/admin/sms/opt-out",
    "/admin/organization",
    "/admin/organization-tree",
    "/admin/admission-config",
    "/admin/priority-config",
    "/admin/commune-kv",
    "/admin/vn-schools",
    "/admin/thcs-school-mapping",
    "/admin/config",
    "/admin/users",
    "/admin/policies",
    "/admin/system-config",
    "/admin/monitoring",
    "/admin/admission-backfill-queue",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  manager: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/document-batches",
    "/reopen-requests",
    "/admin/council-documents",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/collaborators",
    "/admin/commissions",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/organization-tree",
    "/admin/users",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  manager_no_unit: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/reopen-requests",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/collaborators",
    "/admin/commissions",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/organization-tree",
    "/admin/users",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  officer: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/dashboard/officer/collaborators",
    "/admin/collaborators",
    "/admin/users",
  ],
  accountant: [
    "/notifications",
    "/leads/pipeline",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/collaborators",
    "/admin/users",
  ],
  collaborator: ["/ctv"],
  user: ["/notifications"],
}

/** Các khoá dòng theo thứ tự bản chụp (6 vai chuẩn + `manager_no_unit`). */
export const DONG_CHUP: readonly string[] = Object.keys(MENU_CHUP_MAY_CHU)

/** Vai Casbin của một dòng (dòng `manager_no_unit` là một người vai `manager`). */
export const vaiCuaDong = (dong: string): string => (dong === MANAGER_NO_UNIT ? "manager" : dong)

/** Danh sách `href` máy chủ trả cho một dòng — dòng lạ ⇒ ném lỗi (test viết sai khoá thì đỏ, không xanh rỗng). */
export function hrefChup(dong: string): readonly string[] {
  const ra = MENU_CHUP_MAY_CHU[dong]
  if (ra === undefined) throw new Error(`bản chụp không có dòng ${dong}`)
  return ra
}
