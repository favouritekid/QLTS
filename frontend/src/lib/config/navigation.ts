// src/lib/config/navigation.ts
/**
 * Cấu hình menu (thanh bên) — MỘT nguồn cho mọi mục điều hướng.
 *
 * Commit B kế hoạch menu + P2 (owner duyệt R120, bổ sung R121 — 03-12-2026): 12 nhóm theo DÒNG CÔNG VIỆC tuyển sinh, nhãn
 * tiếng Việt (giữ "Lead", "KPI"), `href` KHÔNG đổi (dấu trang / liên kết cũ vẫn mở được). Không đổi quyền ai:
 *  - `roles` giữ NGUYÊN như trước khi xếp lại, trừ R117 (bỏ `accountant` khỏi "Kế hoạch trả góp") và R126 (dưới đây);
 *  - R121: mục chưa xác minh của Quản lý / Cộng tác viên / vai "user" được GIỮ cho tới khi có bằng chứng quyền production;
 *  - R126 (owner 03-12): bằng chứng đã có — phiếu đọc bảng phân quyền production 03-12
 *    (`ra-soat-no/phieu-do-quyen/KET-QUA-PHIEU-DOC-QUYEN-MENU-2026-12-03.md`, tầng Casbin) ⇒ THU HẸP menu cho khớp quyền thật:
 *    bỏ 7 mục khỏi Quản lý, 4 khỏi Cộng tác viên, 3 khỏi vai "user", 2 khỏi Kế toán. Mục nào trước đây `roles: []` (mọi vai)
 *    nay liệt kê vai TƯỜNG MINH (vai lạ ⇒ không thấy, fail-closed). CHỈ bỏ lối vào ở menu — KHÔNG cấp thêm quyền, KHÔNG đổi
 *    Casbin / proxy; nếu sau này cấp quyền cho vai nào thì phải thêm vai ấy lại ở đây VÀ cập nhật bảng khoá
 *    `src/test/muc-bi-cam-theo-vai.ts` (bảng viết tay);
 *  - H11: "Cài đặt tài khoản" chỉ ở menu góc người dùng (`NavUser`) — không còn nhóm "Tài khoản";
 *  - thêm "Quyền duyệt chéo" (trang có sẵn, máy chủ chỉ cho Admin) vào nhóm "Hồ sơ và duyệt giấy".
 *
 * Luật hiện / ẩn KHÔNG viết ở đây mà ở `lib/navigation/visibility.ts` (vai + `excludeRoles` + `serverFlag` + trang con) — mọi
 * lối hiển thị (thanh bên, Ctrl+K, trang gần đây, thanh đầu trang, breadcrumb) đọc qua đó. Huy hiệu số gắn theo `href`
 * (`AppSidebar`), KHÔNG theo tên nhóm.
 *
 * `keywords`: tên cũ (phần lớn tiếng Anh) để người quen gõ "users", "pipeline"… trong Ctrl+K vẫn tìm ra — chỉ dùng cho tìm
 * kiếm, không hiển thị.
 *
 * Huy hiệu (`badge`) có thể là giá trị đơn (`5`, `"Mới"`) hoặc cấu hình `{ type, value, variant, tooltip }` (xem `NavBadge`).
 */
import {
  Activity,
  ArrowLeftRight,
  BarChart3,
  Bell,
  BellOff,
  Building2,
  Calculator,
  ClipboardCheck,
  Cog,
  CreditCard,
  Database,
  DollarSign,
  FileText,
  FolderTree,
  Handshake,
  History,
  Inbox,
  LayoutDashboard,
  ListChecks,
  MapPin,
  MessageSquareText,
  Percent,
  Receipt,
  RotateCcw,
  Scale,
  School,
  Send,
  Settings,
  Share2,
  ShieldCheck,
  Target,
  Trash2,
  TrendingUp,
  Trello,
  Upload,
  UserCheck,
  Users,
  WalletCards,
  Workflow,
} from "lucide-react";
import type { NavigationConfig } from "@/types/navigation";

export const navigationConfig: NavigationConfig = {
  groups: [
    // =========================================================================
    // 1. TỔNG QUAN
    // =========================================================================
    {
      title: "Tổng quan",
      items: [
        {
          label: "Bảng điều khiển quản trị",
          href: "/dashboard",
          icon: LayoutDashboard,
          // Chỉ Admin. R122 (03-12) từng thêm Quản lý vì tưởng đây là trang mặc định của Quản lý; owner 05-12-2026 (a) chuyển trang chủ
          // của Quản lý sang `/dashboard/officer` (`lib/auth/home-path.ts`; proxy rẽ `/dashboard` của Quản lý): trang này gọi
          // `GET /api/admin/users/statistics` mà máy chủ trả 403 cho Quản lý (bản kê máy chủ không trả `/dashboard` cho Quản lý —
          // nghiệm thu L2 07-12-2026: Quản lý 22 mục, không mục quản trị). Gỡ ở đây chỉ làm bộ lọc vai thô khớp thực tế; không đổi quyền.
          roles: ["admin", "manager"],
          keywords: ["Admin Dashboard", "Dashboard"],
        },
        {
          label: "Hiệu suất tuyển sinh",
          href: "/dashboard/officer",
          icon: TrendingUp,
          roles: ["admin", "manager", "officer"], // H2: giữ như cũ
          excludePaths: ["/dashboard/officer/collaborators"],
          keywords: ["Performance Dashboard"],
        },
        {
          label: "Bảng điều khiển CTV",
          href: "/ctv",
          icon: Handshake,
          roles: ["collaborator"],
          keywords: ["Dashboard CTV", "Cộng tác viên"],
        },
        {
          label: "Thông báo của tôi",
          href: "/notifications",
          icon: Bell,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/notifications` CHO user / Kế toán, TỪ CHỐI Cộng tác viên
          // (CTV chỉ có `/api/ctv/*` + `/api/profile`) ⇒ bỏ `collaborator`; còn lại liệt kê tường minh (trước: `[]` = mọi vai).
          roles: ["admin", "manager", "officer", "accountant", "user"],
          keywords: ["Inbox", "Notifications"],
        },
      ],
    },

    // =========================================================================
    // 2. LEAD VÀ TƯ VẤN
    // =========================================================================
    {
      title: "Lead và tư vấn",
      items: [
        {
          label: "Danh sách lead",
          href: "/leads",
          icon: Users,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/leads` CHO cán bộ + Quản lý; TỪ CHỐI Cộng tác viên, vai "user",
          // và Kế toán (deny tường minh, 19 dòng `/api/leads*` có sẵn trong mẫu quyền `ACCOUNTANT_TEMPLATE` — đính chính 03-12)
          // ⇒ chỉ ba vai này (trước: `[]` = mọi vai).
          roles: ["admin", "manager", "officer"],
          excludePaths: ["/leads/pipeline"], // Không sáng khi đang ở bảng tiến trình
          keywords: ["Lead List"],
        },
        {
          label: "Bảng tiến trình lead",
          href: "/leads/pipeline",
          icon: Trello,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/pipeline/board` CHO cán bộ + Quản lý + Kế toán; TỪ CHỐI
          // Cộng tác viên và vai "user" ⇒ bỏ hai vai ấy; Kế toán GIỮ (trước: `[]` = mọi vai).
          roles: ["admin", "manager", "officer", "accountant"],
          keywords: ["Pipeline Board"],
        },
        {
          label: "Giai đoạn lead",
          href: "/admin/pipeline",
          icon: Workflow,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/pipeline-stages` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Pipeline Stages"],
        },
        {
          label: "Luật phân bổ lead",
          href: "/admin/distribution",
          icon: Share2,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/assignment-config` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Distribution Rules"],
        },
      ],
    },

    // =========================================================================
    // 3. HỒ SƠ VÀ DUYỆT GIẤY
    // =========================================================================
    {
      title: "Hồ sơ và duyệt giấy",
      items: [
        {
          label: "Hồ sơ tuyển sinh",
          href: "/admissions",
          icon: ClipboardCheck,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admissions` CHO cán bộ + Quản lý; TỪ CHỐI Cộng tác viên, vai
          // "user" và Kế toán (deny trong mẫu mã — cố ý tách nhiệm vụ) ⇒ chỉ ba vai này (trước: `[]` = mọi vai).
          roles: ["admin", "manager", "officer"],
          keywords: ["Admissions"],
        },
        {
          // GĐ1b (đặc tả §7, bản 6 C2.1) — hiện THEO CỜ máy chủ `bulk-verify/eligibility`, KHÔNG theo vai
          // (`roles: []`): cờ = đúng cổng của bước xem trước lô (Admin; Quản lý có đơn vị).
          label: "Lô duyệt giấy",
          href: "/document-batches",
          icon: ListChecks,
          roles: [],
          serverFlag: "document-batches",
          keywords: ["Document batches"],
        },
        {
          // GĐ1b (đặc tả §6, §7) — chỉ cán bộ đang có quyền duyệt chéo còn hiệu lực (`cross-review/eligibility`).
          label: "Duyệt chéo",
          href: "/cross-review",
          icon: ArrowLeftRight,
          roles: [],
          serverFlag: "cross-review",
          keywords: ["Cross review"],
        },
        {
          label: "Yêu cầu mở lại",
          href: "/reopen-requests",
          icon: RotateCcw,
          roles: ["admin", "manager"], // Inbox duyệt reopen (officer xin)
          keywords: ["Reopen requests"],
        },
        {
          // Kế hoạch menu §1.4 — trang có sẵn (Admin cấp / thu hồi quyền duyệt chéo, máy chủ `require_cross_review_admin`)
          // nhưng trước đây không có lối vào nào ngoài gõ địa chỉ. Chỉ Admin (khớp quyền máy chủ; proxy cho A, M vào `/admin/*`).
          label: "Quyền duyệt chéo",
          href: "/admin/cross-review-grants",
          icon: ShieldCheck,
          roles: ["admin"],
          keywords: ["Cross review grants"],
        },
      ],
    },

    // =========================================================================
    // 4. XÉT TUYỂN VÀ HỘI ĐỒNG
    // =========================================================================
    {
      title: "Xét tuyển và Hội đồng",
      items: [
        {
          // GĐ2-F1 — bảng chỉ tiêu năm / nhóm ngành (GĐ2-A). XEM = Admin + Ban thư ký (GĐ2-C C2, cổng `require_review_secretary`);
          // GHI = chỉ Admin. Đường NGOÀI `/admin/*` (KT-6: Thư ký có thể là cán bộ thường, proxy chặn cán bộ ở `/admin/*`). `roles`
          // chỉ là bộ lọc thô: máy chủ CHƯA có cờ "người gọi là Thư ký" để hiện mục cho Quản lý / Cán bộ được gán (bàn giao C2
          // §7.4 G5; H12) ⇒ họ vào bằng đường dẫn `/quota-tables`; trang tự báo khi máy chủ trả 403 / 404.
          label: "Bảng chỉ tiêu năm",
          href: "/quota-tables",
          icon: Target,
          roles: ["admin"],
          keywords: ["Quota tables"],
        },
        {
          // GĐ2-B F0 — lần xét nháp. Owner G12: tên "Lần xét tuyển", NGAY DƯỚI "Bảng chỉ tiêu năm" (khoá ở
          // `review-sessions.static.test.ts`). Đường NGOÀI `/admin/*` (KT-5 / R4). `roles` chỉ là bộ lọc thô của menu — nút trên
          // màn theo `available_actions`, trang tự báo khi máy chủ trả 403.
          label: "Lần xét tuyển",
          href: "/review-sessions",
          icon: Scale,
          roles: ["admin"],
          keywords: ["Review sessions"],
        },
        {
          // Lần xét tuyển GĐ1 — văn bản Hội đồng. Mục HIỆN THEO CỜ máy chủ (F238): chỉ khi
          // `GET /api/admission-config/council-documents/quyen` trả ít nhất một cờ bật. `roles` chỉ là bộ lọc thô để không hỏi
          // cờ cho vai không có dòng Casbin nào của module.
          label: "Văn bản Hội đồng",
          href: "/admin/council-documents",
          icon: FileText,
          roles: ["admin", "manager"],
          serverFlag: "council-documents",
          keywords: ["Council documents"],
        },
        {
          // GĐ2-C C1 — Admin gán / thu hồi quyền "Thư ký Hội đồng". Máy chủ chặn mọi vai khác (Casbin +
          // `require_review_secretary_admin` ⇒ 403).
          label: "Thư ký Hội đồng",
          href: "/admin/review-secretaries",
          icon: UserCheck,
          roles: ["admin"],
          keywords: ["Review secretaries"],
        },
      ],
    },

    // =========================================================================
    // 5. TÀI CHÍNH
    // =========================================================================
    {
      title: "Tài chính",
      items: [
        {
          label: "Tổng quan tài chính",
          href: "/finance",
          icon: DollarSign,
          roles: ["accountant", "manager", "admin"],
          excludePaths: [
            "/finance/fees",
            "/finance/invoices",
            "/finance/payments",
            "/finance/debt-report",
            "/finance/refunds",
            "/finance/overpayments",
          ],
          keywords: ["Finance"],
        },
        {
          // Workspace "Thu học phí" — gộp Khoản phí + Hóa đơn + Thanh toán chờ duyệt. /finance/fees và /finance/payments
          // chuyển hướng về đây. H8: huy hiệu số phiếu chờ duyệt gắn vào mục này (`AppSidebar`).
          label: "Thu học phí",
          href: "/finance/invoices",
          icon: Receipt,
          roles: ["accountant", "manager", "admin"],
          keywords: ["Invoices", "Payments"],
        },
        {
          // Nhập tệp tổng hợp → tự xác minh thanh toán hàng loạt.
          label: "Nhập tệp thu học phí",
          href: "/finance/payments/import",
          icon: Upload,
          roles: ["accountant", "manager", "admin"],
          keywords: ["Import thu học phí", "Payment import"],
        },
        {
          label: "Báo cáo công nợ",
          href: "/finance/debt-report",
          icon: BarChart3,
          roles: ["accountant", "manager", "admin"],
          keywords: ["Debt report"],
        },
        {
          label: "Hoàn phí",
          href: "/finance/refunds",
          icon: RotateCcw,
          roles: ["accountant", "manager", "admin"],
          keywords: ["Refunds"],
        },
        {
          label: "Tiền nộp thừa",
          href: "/finance/overpayments",
          icon: WalletCards,
          roles: ["accountant", "manager", "admin"],
          keywords: ["Overpayments"],
        },
        {
          label: "Học phí và ưu đãi",
          href: "/admin/tuition-discount",
          icon: Percent,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/tuition-discount-policies` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Tuition & Discounts"],
        },
        {
          // R117 (owner 03-12): BỎ `accountant` — proxy đẩy kế toán khỏi `/admin/*` và máy chủ chỉ cho Admin
          // (`/api/admin/installment-plans`). Chỉ thu hẹp menu cho khớp quyền đang có; KHÔNG đổi quyền.
          label: "Kế hoạch trả góp",
          href: "/admin/installment-plans",
          icon: CreditCard,
          roles: ["admin"],
          keywords: ["Installment Plans"],
        },
      ],
    },

    // =========================================================================
    // 6. CỘNG TÁC VIÊN
    // =========================================================================
    {
      title: "Cộng tác viên",
      items: [
        {
          label: "CTV của tôi",
          href: "/dashboard/officer/collaborators",
          icon: Handshake,
          roles: ["officer"],
          keywords: ["My collaborators"],
        },
        {
          label: "Quản lý cộng tác viên",
          href: "/admin/collaborators",
          icon: Users,
          roles: ["admin", "manager"],
          keywords: ["Collaborators", "Cộng tác viên"],
        },
        {
          label: "Hoa hồng",
          href: "/admin/commissions",
          icon: DollarSign,
          roles: ["admin", "manager"],
          keywords: ["Commissions"],
        },
        {
          label: "Chính sách hoa hồng",
          href: "/admin/commission-policies",
          icon: Percent,
          roles: ["admin"],
          keywords: ["Chính sách HH", "Commission policies"],
        },
      ],
    },

    // =========================================================================
    // 7. BÁO CÁO VÀ CHỈ SỐ
    // =========================================================================
    {
      title: "Báo cáo và chỉ số",
      items: [
        {
          // Màn GỘP: trực quan (phễu · chỉ tiêu · heatmap · công nợ) + tab bảng chi tiết (weekly pivot ngành / cán bộ + Excel).
          // Route admissions-weekly cũ chuyển hướng về đây.
          label: "Tổng quan tuyển sinh",
          href: "/reports/admission-overview",
          icon: BarChart3,
          roles: ["admin", "manager"],
          keywords: ["Admission overview", "Reports"],
        },
        {
          label: "Chỉ số KPI",
          href: "/admin/kpi-hub",
          icon: Target,
          roles: ["admin", "manager"],
          matchPath: ["/admin/kpi-setup", "/admin/kpi-planning", "/admin/kpi-config"],
          keywords: ["Tổng quan KPI", "KPI hub"],
        },
      ],
    },

    // =========================================================================
    // 8. THÔNG BÁO TỰ ĐỘNG
    // =========================================================================
    {
      title: "Thông báo tự động",
      items: [
        {
          label: "Quy tắc thông báo",
          href: "/admin/notification-rules",
          icon: Workflow,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/notification-rules` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Notification Rules"],
        },
        {
          label: "Mẫu thông báo",
          href: "/admin/notification-templates",
          icon: FileText,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/notification-templates` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Templates", "Notification templates"],
        },
        {
          label: "Theo dõi gửi tin",
          href: "/admin/notification-deliveries",
          icon: Send,
          roles: ["admin"],
          keywords: ["Delivery Ops"],
        },
        {
          label: "Đồng ý nhận tin",
          href: "/admin/notification-consents",
          icon: UserCheck,
          roles: ["admin"],
          keywords: ["Consent"],
        },
      ],
    },

    // =========================================================================
    // 9. SMS TIẾP THỊ — chỉ Admin (máy chủ require_admin trên mọi endpoint)
    // =========================================================================
    {
      title: "SMS tiếp thị",
      items: [
        {
          label: "Liên hệ SMS",
          href: "/admin/sms/contacts",
          icon: Users,
          roles: ["admin"],
          keywords: ["SMS contacts"],
        },
        {
          label: "Chiến dịch SMS",
          href: "/admin/sms/campaigns",
          icon: Send,
          roles: ["admin"],
          keywords: ["SMS campaigns"],
        },
        {
          label: "Báo cáo SMS",
          href: "/admin/sms/reports",
          icon: MessageSquareText,
          roles: ["admin"],
          keywords: ["SMS reports"],
        },
        {
          label: "Từ chối nhận tin",
          href: "/admin/sms/opt-out",
          icon: BellOff,
          roles: ["admin"],
          keywords: ["Opt-out"],
        },
      ],
    },

    // =========================================================================
    // 10. DANH MỤC VÀ CẤU HÌNH
    // =========================================================================
    {
      title: "Danh mục và cấu hình",
      items: [
        {
          label: "Đơn vị và ngành đào tạo",
          href: "/admin/organization",
          icon: Building2,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/organization-units` và `/api/admin/programs` Quản lý
          // KHÔNG có allow ⇒ chỉ Admin. ("Cây đơn vị" bên dưới KHÔNG nằm trong bảng biên bản ⇒ giữ nguyên.)
          roles: ["admin"],
          excludePaths: ["/admin/organization-tree"],
          keywords: ["Units & Programs"],
        },
        {
          label: "Cây đơn vị",
          href: "/admin/organization-tree",
          icon: FolderTree,
          roles: ["admin", "manager"],
          keywords: ["Organization Tree"],
        },
        {
          label: "Cấu hình tuyển sinh",
          href: "/admin/admission-config",
          icon: Settings,
          roles: ["admin", "manager"],
          keywords: ["Admission config"],
        },
        {
          // Q9 #07 PR3 — mức cộng KV / UT theo TT 05/2021. Chỉ Admin (máy chủ require_admin trên mọi endpoint).
          label: "Cấu hình ưu tiên",
          href: "/admin/priority-config",
          icon: Calculator,
          roles: ["admin"],
          keywords: ["Priority config"],
        },
        {
          // PR-A — danh mục KV theo xã (vn_commune_area_map). Chỉ Admin.
          label: "Khu vực theo xã",
          href: "/admin/commune-kv",
          icon: MapPin,
          roles: ["admin"],
          keywords: ["KV theo Xã"],
        },
        {
          // PR-B — danh mục trường (vn_school) + KV theo năm. Chỉ Admin. 22-11: thêm trường THCS mã nội bộ NB….
          label: "Danh mục trường",
          href: "/admin/vn-schools",
          icon: School,
          roles: ["admin"],
          keywords: ["Schools"],
        },
        {
          // GĐ2 L3 (owner 22-11) — ghép tên trường THCS gõ tay với danh mục. Chỉ Admin.
          label: "Ghép trường THCS",
          href: "/admin/thcs-school-mapping",
          icon: ArrowLeftRight,
          roles: ["admin"],
          keywords: ["THCS mapping"],
        },
        {
          // Trước là "System Config" — thực chất là danh mục trình độ / loại hình / loại giấy / danh mục hệ thống.
          label: "Danh mục dùng chung",
          href: "/admin/config",
          icon: Database,
          roles: ["admin"],
          keywords: ["System Config"],
        },
      ],
    },

    // =========================================================================
    // 11. NGƯỜI DÙNG VÀ PHÂN QUYỀN
    // =========================================================================
    {
      title: "Người dùng và phân quyền",
      items: [
        {
          label: "Người dùng",
          href: "/admin/users",
          icon: Users,
          roles: ["admin", "manager"],
          keywords: ["Users", "User Management"],
        },
        {
          label: "Vai trò và quyền",
          href: "/admin/policies",
          icon: ShieldCheck,
          // R126 — nguồn: phiếu đọc production 03-12: `GET /api/admin/roles` Quản lý KHÔNG có allow ⇒ chỉ Admin.
          roles: ["admin"],
          keywords: ["Policies & Permissions"],
        },
      ],
    },

    // =========================================================================
    // 12. HỆ THỐNG
    // =========================================================================
    {
      title: "Hệ thống",
      items: [
        {
          // Phase 3 close-out 2026-05-14: trình sửa khoá–giá trị `system_config` (max_choices_per_profile, current_intake_year,
          // cờ chặn…). Trước là "Cấu hình hệ thống".
          label: "Tham số hệ thống",
          href: "/admin/system-config",
          icon: Cog,
          roles: ["admin"],
          keywords: ["Cấu hình hệ thống", "System configuration"],
        },
        {
          label: "Giám sát hệ thống",
          href: "/admin/monitoring",
          icon: Activity,
          roles: ["admin"],
          keywords: ["Monitoring"],
        },
        {
          // Phase 3 PR-3D-B Bundle 3 (PR #275): hàng chờ phân loại ngoại lệ khi chuyển hồ sơ cũ sang máy NV mới. Chỉ Admin.
          label: "Hàng chờ chuyển hồ sơ cũ",
          href: "/admin/admission-backfill-queue",
          icon: Inbox,
          roles: ["admin"],
          keywords: ["Backfill Queue"],
        },
        {
          label: "Mục đã xoá",
          href: "/admin/deleted-items",
          icon: Trash2,
          roles: ["admin", "manager"],
          keywords: ["Deleted Items"],
        },
        {
          label: "Nhật ký thao tác",
          href: "/admin/audit-logs",
          icon: History,
          roles: ["admin", "manager"],
          keywords: ["Audit Logs"],
        },
      ],
    },
  ],
};
