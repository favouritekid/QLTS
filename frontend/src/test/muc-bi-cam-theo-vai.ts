/**
 * Bảng "mục menu BỊ CẤM theo vai" — VIẾT TAY, KHÔNG dẫn xuất từ `lib/config/navigation.ts` (R126, owner 03-12-2026).
 *
 * NGUỒN của bảng: phiếu đọc bảng phân quyền production 03-12-2026 (tầng Casbin; công cụ `doc-quyen-menu.sh`, 414 / 414 dòng
 * khớp khuôn) — biên bản `ra-soat-no/phieu-do-quyen/KET-QUA-PHIEU-DOC-QUYEN-MENU-2026-12-03.md` + bảng đối chiếu
 * `doi-chieu-menu-voi-quyen-production-2026-12-03.txt`. Mỗi dòng dưới đây là một mục mà máy chủ production TỪ CHỐI cho vai ấy
 * (`GET` đường API chính của mục: không có allow, hoặc deny tường minh) ⇒ vai ấy KHÔNG được thấy mục ở thanh bên, ô tìm nhanh
 * Ctrl+K (kết quả tìm lẫn "Trang gần đây"), thanh đầu trang, thanh dưới di động.
 *
 * Vai KHÔNG có trong bảng: admin, officer (cán bộ) — không đổi. Mục máy chủ CHO phép thì không nằm ở đây (vd. "Thông báo của
 * tôi" cho user / Kế toán, "Bảng tiến trình lead" cho Kế toán) — chúng được khoá ở bảng "đúng cây" của
 * `lib/config/navigation.contract.test.ts`.
 *
 * Khi cấp / thu quyền thật ở máy chủ: đổi bảng này CÙNG LÚC với `navigation.ts` (hai nơi, không nơi nào sinh ra nơi kia — cố ý,
 * để một lần sửa lỡ tay ở cấu hình không kéo theo bảng khoá).
 */
export interface MucBiCam {
  /** Nhãn hiển thị của mục trong menu. */
  label: string
  /** Đường dẫn của mục (`href` trong cấu hình). */
  href: string
}

const DANH_SACH_LEAD: MucBiCam = { label: "Danh sách lead", href: "/leads" }
const BANG_TIEN_TRINH_LEAD: MucBiCam = { label: "Bảng tiến trình lead", href: "/leads/pipeline" }
const HO_SO_TUYEN_SINH: MucBiCam = { label: "Hồ sơ tuyển sinh", href: "/admissions" }
const THONG_BAO_CUA_TOI: MucBiCam = { label: "Thông báo của tôi", href: "/notifications" }

export const MUC_BI_CAM_THEO_VAI: Readonly<Record<string, readonly MucBiCam[]>> = {
  // Quản lý (manager) — 7 mục: máy chủ KHÔNG có allow nào (kể cả kế thừa) cho GET đường API chính.
  manager: [
    { label: "Giai đoạn lead", href: "/admin/pipeline" }, // GET /api/admin/pipeline-stages
    { label: "Vai trò và quyền", href: "/admin/policies" }, // GET /api/admin/roles
    { label: "Đơn vị và ngành đào tạo", href: "/admin/organization" }, // GET /api/admin/organization-units, /api/admin/programs
    { label: "Học phí và ưu đãi", href: "/admin/tuition-discount" }, // GET /api/admin/tuition-discount-policies
    { label: "Quy tắc thông báo", href: "/admin/notification-rules" }, // GET /api/admin/notification-rules
    { label: "Mẫu thông báo", href: "/admin/notification-templates" }, // GET /api/admin/notification-templates
    { label: "Luật phân bổ lead", href: "/admin/distribution" }, // GET /api/admin/assignment-config
  ],
  // Cộng tác viên (collaborator) — 4 mục: chỉ có `/api/ctv/*` + `/api/profile`.
  collaborator: [DANH_SACH_LEAD, BANG_TIEN_TRINH_LEAD, HO_SO_TUYEN_SINH, THONG_BAO_CUA_TOI],
  // Vai "user" (1 tài khoản hoạt động) — 3 mục; "Thông báo của tôi" máy chủ CHO ⇒ không nằm trong bảng.
  user: [DANH_SACH_LEAD, BANG_TIEN_TRINH_LEAD, HO_SO_TUYEN_SINH],
  // Kế toán (accountant) — 2 mục: "Danh sách lead" và "Hồ sơ tuyển sinh" = deny tường minh có sẵn trong mẫu quyền
  // `ACCOUNTANT_TEMPLATE` (đính chính 03-12: không phải từ migration — migration `apptacctdeny20260713` chỉ thêm deny lịch hẹn).
  // "Bảng tiến trình lead" và "Thông báo của tôi" máy chủ CHO ⇒ không nằm trong bảng.
  accountant: [DANH_SACH_LEAD, HO_SO_TUYEN_SINH, { label: "Giai đoạn lead", href: "/admin/pipeline" }],
}

/** Các vai có mục bị cấm (theo thứ tự bảng). */
export const VAI_CO_MUC_BI_CAM: readonly string[] = Object.keys(MUC_BI_CAM_THEO_VAI)

/** Số mục bị cấm của một vai (bảng biên bản: 7 / 4 / 3 / 2). */
export const soMucBiCam = (vai: string): number => MUC_BI_CAM_THEO_VAI[vai]?.length ?? 0
