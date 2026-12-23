"""Bản kê menu → API chính (menu đồng bộ quyền, lượt L1 — kế hoạch R128 §2 (A), luật LV1 / LV2).

``NAV_CATALOG``: khoá = ``href`` của mục menu (``frontend/src/lib/config/navigation.ts``), giá trị = CHÍNH HÀM xử lý API chính
của trang — request GET đầu tiên trang gửi để hiện nội dung chính, KHÔNG tham số đường. Tham chiếu HÀM (không phải chuỗi
đường): đổi tên / xoá route là lỗi import, không thể khai một đường không tồn tại. ``deps.navigation_permissions`` đánh giá
chính các cổng của route ấy (enforcer Casbin thật + mọi cổng trên cây dependency).

Căn cứ giao diện của từng dòng (LV2 — tên hook / hàm gọi API, đọc mã ``frontend/src`` ở ``b18b7246``) ghi ở chú thích cuối
dòng; bảng đầy đủ (tệp:dòng) ở bàn giao L1. Hai giới hạn (kế hoạch §2):
  * khai SAI API chính mà API ấy có thật (biến thể V2) — không guard máy chủ nào bắt; người rà so dòng với hook;
  * chặn nằm trong thân handler / service — chỉ ca K3 (request thật) thấy.

``NAV_WITHOUT_PRIMARY_API``: mục KHÔNG có API chính hợp lệ (GET không tham số đường) — ghi rõ, không bịa. Endpoint menu KHÔNG
trả các mục này (không đánh giá được ⇒ không khẳng định được vào); cách giao diện xử lý là việc của lượt L2 (câu hỏi owner).
"""

from typing import Any, Callable, Dict

from ..routers import (
    admin_backfill,
    admin_priority_config,
    admin_thcs_school_mapping,
    admin_v2_system_config,
    admin_vn_locality,
    admin_vn_school,
    admission_reports,
    admission_review,
    admission_review_secretary,
    admissions,
    collaborators,
    commissions,
    council_documents_menu,
    document_bulk_verify,
    document_cross_review,
    finance_dashboard,
    invoices,
    kpi_setup,
    leads,
    monitoring,
    notification_consents,
    notification_delivery_ops,
    notification_rules,
    notification_templates,
    notifications,
    officer,
    organization,
    overpayments,
    payments,
    pipeline,
    refunds,
    reopen_requests,
    sms_campaigns,
    sms_contacts,
    sms_reports,
)
from ..routers.admin import audit_logs as admin_audit_logs
from ..routers.admin import config as admin_config
from ..routers.admin import deleted_items as admin_deleted_items
from ..routers.admin import installment_plans as admin_installment_plans
from ..routers.admin import pipeline as admin_pipeline
from ..routers.admin import roles as admin_roles
from ..routers.admin import tuition_discount as admin_tuition_discount
from ..routers.admin import users as admin_users

NAV_CATALOG: Dict[str, Callable[..., Any]] = {
    # ── 1. Tổng quan ──
    # GET /api/admin/users/statistics — useUserStatistics (hooks/useActivityLogs.ts); SSR getCachedUserStatistics trước đó
    # chỉ gọi /api/users/me (đọc vai, không phải nội dung chính).
    "/dashboard": admin_users.get_user_statistics,
    # GET /api/officer/dashboard — useDashboardStats (hooks/useDashboardStats.ts, fetchDashboard).
    "/dashboard/officer": officer.get_enhanced_dashboard,
    # GET /api/ctv/stats — useCTVStats (hooks/useCollaborators.ts, getMyStats). /api/ctv/profile chỉ cho lời chào ở đầu trang.
    "/ctv": collaborators.get_own_stats,
    # GET /api/notifications — useNotifications (hooks/useNotifications.ts).
    "/notifications": notifications.get_my_notifications,
    # ── 2. Lead và tư vấn ──
    # GET /api/leads — useLeads (hooks/useLeads.ts, getLeads).
    "/leads": leads.get_all_leads,
    # GET /api/pipeline/board — useFullPipeline (hooks/usePipeline.ts, getFullPipeline).
    "/leads/pipeline": pipeline.get_pipeline_board,
    # GET /api/admin/pipeline-stages — SSR của trang (lib/api/server.ts) chạy TRƯỚC; hook phía trình duyệt usePipelineStages
    # gọi /api/pipeline/stages (đường khác, quyền rộng hơn) — xem bàn giao.
    "/admin/pipeline": admin_pipeline.get_all_pipeline_stages_list,
    # GET /api/admin/distribution-rules — useDistributionRules (hooks/useDistributionRules.ts). Chú thích menu nêu
    # /api/admin/assignment-config — trang KHÔNG gọi đường ấy (chỉ có dạng /{unitId}).
    "/admin/distribution": admin_config.list_distribution_rules,
    # ── 3. Hồ sơ và duyệt giấy ──
    # GET /api/admissions — useListAdmissions (hooks/admissions/useAdmissions.ts, listAdmissions).
    "/admissions": admissions.list_admission_profiles,
    # GET /api/admissions/documents/bulk-verify — useBatchList (hooks/document-review/useBulkVerify.ts, listBatches).
    "/document-batches": document_bulk_verify.list_bulk_verify_batches,
    # GET /api/admissions/cross-review/queue — useCrossReviewQueue (hooks/document-review/useCrossReview.ts). Trang gọi
    # /eligibility trước (không có cổng — mọi người đăng nhập) chỉ để bật hàng đợi.
    "/cross-review": document_cross_review.get_cross_review_queue,
    # GET /api/reopen-requests — useReopenRequests (hooks/useLeads.ts, listReopenRequests).
    "/reopen-requests": reopen_requests.list_requests,
    # GET /api/admissions/cross-review/grants — useCrossReviewGrants (hooks/document-review/useCrossReview.ts).
    "/admin/cross-review-grants": document_cross_review.list_cross_review_grants,
    # ── 4. Xét tuyển và Hội đồng ──
    # L1b — API QUYỀN GET /api/admission-config/quota-table-access (vị từ chung ``deps.quota_table_view_year``: Casbin ở năm
    # hiện hành trên đường route thật + cổng Thư ký). API chính của trang (useQuotaTable — lib/hooks/use-quota-tables.ts) có
    # tham số năm ⇒ không đứng làm dòng bản kê được; trang dùng API quyền này để biết năm (L2).
    "/quota-tables": admission_review.get_quota_table_access,
    # GET /api/admission-config/review-sessions — useReviewSessionList (lib/hooks/use-review-sessions.ts). S1: cổng
    # ``deps.require_review_viewer`` (Admin, hoặc người có quyền Thư ký Hội đồng còn hiệu lực).
    "/review-sessions": admission_review.list_review_sessions,
    # L3a (C6) — API QUYỀN GET /api/admission-config/council-documents/menu-access (``deps.require_council_documents_menu_access``:
    # Casbin trên /quyen thật + cờ xem_danh_sach_bo của CHÍNH hàm tính cờ — F237 + phạm vi). API dữ liệu của trang: /quyen rồi
    # GET …/council-documents/sets — useCouncilSets (hooks/admin/useCouncilDocuments.ts).
    "/admin/council-documents": council_documents_menu.get_council_documents_menu_access,
    # GET /api/admission-config/review-secretaries — useReviewSecretaryGrants (lib/hooks/use-review-secretaries.ts).
    "/admin/review-secretaries": admission_review_secretary.list_review_secretaries,
    # ── 5. Tài chính ──
    # GET /api/finance/dashboard — useFinanceDashboard (hooks/finance/useFinanceDashboard.ts).
    "/finance": finance_dashboard.get_dashboard_stats,
    # GET /api/invoices — useInvoices (hooks/finance/useInvoices.ts, getInvoices).
    "/finance/invoices": invoices.list_invoices,
    # GET /api/payments/import/batches — usePaymentImportBatches (hooks/finance/usePaymentImport.ts), thẻ "Lịch sử lô" CÙNG
    # trang. Thẻ mặc định chỉ tải tệp lên (không GET) — đây là GET duy nhất không tham số đường của trang.
    "/finance/payments/import": payments.list_payment_import_batches,
    # GET /api/finance/debt-report — useDebtReport (hooks/finance/useDebtReport.ts).
    "/finance/debt-report": finance_dashboard.get_debt_report,
    # GET /api/refunds — useRefunds (hooks/finance/useRefunds.ts).
    "/finance/refunds": refunds.list_refunds,
    # GET /api/overpayments — useOverpayments (hooks/finance/useOverpayments.ts).
    "/finance/overpayments": overpayments.list_overpayments,
    # GET /api/admin/tuition-discount-policies — useTuitionDiscountPolicies (hooks/useTuitionDiscount.ts).
    "/admin/tuition-discount": admin_tuition_discount.list_policies,
    # GET /api/admin/installment-plans — useAdminInstallmentPlans (hooks/finance/useInstallmentPlans.ts).
    "/admin/installment-plans": admin_installment_plans.list_installment_plans,
    # ── 6. Cộng tác viên ──
    # L3a (C5) — API QUYỀN GET /api/collaborators/menu-access (``deps.require_own_collaborators_menu_access``: chỉ Cán bộ +
    # Casbin trên route dữ liệu thật). API dữ liệu của trang: GET /api/collaborators — useCollaborators (hooks/useCollaborators.ts).
    "/dashboard/officer/collaborators": collaborators.get_own_collaborators_menu_access,
    # GET /api/collaborators — useCollaborators (cùng hook, cùng API với mục trên).
    "/admin/collaborators": collaborators.list_collaborators,
    # GET /api/admin/commissions — useCommissionRecords (hooks/useCommissions.ts).
    "/admin/commissions": commissions.list_commissions,
    # GET /api/admin/commission-policies — useCommissionPolicies (hooks/useCommissions.ts).
    "/admin/commission-policies": commissions.list_policies,
    # ── 7. Báo cáo và chỉ số ──
    # GET /api/v2/admin/reports/admission-weekly — useWeeklyReport (hooks/reports/useWeeklyReport.ts).
    "/reports/admission-overview": admission_reports.get_admission_weekly_report,
    # GET /api/admin/kpi-setup/coverage — useKpiCoverage (hooks/useKpiSetup.ts).
    "/admin/kpi-hub": kpi_setup.get_coverage,
    # ── 8. Thông báo tự động ──
    # GET /api/notification-rules — useNotificationRules (hooks/useNotificationRules.ts). (Chú thích menu ghi /api/admin/… — sai.)
    "/admin/notification-rules": notification_rules.list_notification_rules,
    # GET /api/notification-templates — useNotificationTemplates (hooks/useNotificationTemplates.ts). (Chú thích menu ghi
    # /api/admin/… — sai.)
    "/admin/notification-templates": notification_templates.list_notification_templates,
    # GET /api/notification-deliveries/health — useNotificationHealth (hooks/useNotificationDeliveries.ts), thẻ mặc định.
    "/admin/notification-deliveries": notification_delivery_ops.get_health_summary,
    # GET /api/notification-consents — useNotificationConsents (hooks/useNotificationConsents.ts).
    "/admin/notification-consents": notification_consents.list_consents,
    # ── 9. SMS tiếp thị ──
    # GET /api/sms/contact-groups — useSmsContactGroups (hooks/useSmsContacts.ts), thẻ mặc định "nhóm".
    "/admin/sms/contacts": sms_contacts.list_contact_groups,
    # GET /api/sms/campaigns — useSmsCampaignsFull (hooks/useSmsCampaigns.ts).
    "/admin/sms/campaigns": sms_campaigns.list_campaigns,
    # GET /api/sms/reports/clicks — useSmsClickReport (hooks/useSmsAdmin.ts).
    "/admin/sms/reports": sms_reports.report_clicks,
    # GET /api/sms/opt-out — useSmsOptOuts (hooks/useSmsAdmin.ts).
    "/admin/sms/opt-out": sms_reports.list_opt_outs,
    # ── 10. Danh mục và cấu hình ──
    # L3a (C4, R126) — API QUYỀN GET /api/organization-units/menu-access (``deps.require_organization_menu_access``: chỉ Admin
    # + Casbin trên route dữ liệu thật). API dữ liệu của trang: GET /api/organization-units — useOrganizationUnits
    # (hooks/useOrganization.ts). (Chú thích menu nêu /api/admin/organization-units + /api/admin/programs — trang KHÔNG gọi.)
    "/admin/organization": organization.get_organization_menu_access,
    # GET /api/organization-units/tree-with-aggregation — useOrganizationTreeWithAggregation (hooks/useOrganization.ts).
    "/admin/organization-tree": organization.get_organization_tree_with_aggregation,
    # GET /api/admin/offering-types — checkPhase1Complete (hooks/admissions/useAdmissionConfigState.ts, fetch thô), GET ĐẦU
    # TIÊN trang gửi và quyết trang hiện gì; nội dung bảng sau đó đọc /api/organization-units.
    "/admin/admission-config": admin_config.list_offering_types,
    # L1b — API QUYỀN GET /api/v2/admin/priority-config/access (``require_admin`` — đúng cổng của mọi GET trong module). API
    # chính của trang (usePriorityAreas — lib/hooks/usePriorityConfig.ts) có tham số năm.
    "/admin/priority-config": admin_priority_config.get_access,
    # GET /api/v2/admin/vn-locality/communes — useCommunes (lib/hooks/useCommuneKvAdmin.ts).
    "/admin/commune-kv": admin_vn_locality.list_communes,
    # GET /api/v2/admin/vn-school/schools — useSchools (lib/hooks/useVnSchoolAdmin.ts).
    "/admin/vn-schools": admin_vn_school.list_schools,
    # GET /api/v2/admin/vn-school/thcs-mapping/groups — useThcsGroups (lib/hooks/useThcsSchoolMapping.ts).
    "/admin/thcs-school-mapping": admin_thcs_school_mapping.list_groups,
    # GET /api/admin/degree-levels — useQuery trong ConfigTable (admin/config/_components/ConfigClient.tsx), thẻ mặc định.
    "/admin/config": admin_config.list_degree_levels,
    # ── 11. Người dùng và phân quyền ──
    # GET /api/admin/users — useAdminUsersList (hooks/useAdminUsers.ts).
    "/admin/users": admin_users.get_all_users,
    # GET /api/admin/roles — useRoles (hooks/usePolicies.ts) qua useRoleManagementForm, danh sách của thẻ mặc định. (GET đầu
    # tiên là /api/admin/roles/policies/statistics cho thẻ số liệu đầu trang — xem bàn giao.)
    "/admin/policies": admin_roles.get_all_roles_with_info,
    # ── 12. Hệ thống ──
    # L3a (C3, owner Q-L3-1 09-12: chỉ Admin) — API QUYỀN GET /api/v2/admin/system-config/menu-access (``require_admin``). Gói
    # "chỉ Admin đọc" (10-12): API dữ liệu của trang GET /api/v2/admin/system-config (useSystemConfigList) nay CÙNG cổng
    # ``require_admin``; dòng bản kê GIỮ trỏ API quyền (không đổi menu, không đổi hợp đồng menu 3).
    "/admin/system-config": admin_v2_system_config.get_system_config_menu_access,
    # GET /api/monitoring/system/overview — useQuery trong SystemMonitoringDashboard.tsx.
    "/admin/monitoring": monitoring.get_system_overview,
    # GET /api/v2/admin/admission-backfill-exceptions — useBackfillExceptions (hooks/admissions/useAdmissionBackfill.ts).
    "/admin/admission-backfill-queue": admin_backfill.list_exceptions,
    # GET /api/admin/deleted-items — useDeletedItems (admin/deleted-items/_components/DeletedItemsManager.tsx).
    "/admin/deleted-items": admin_deleted_items.list_deleted_items,
    # GET /api/admin/audit-logs — useAuditLogs (hooks/useAuditLogs.ts). Gói "Nhật ký thao tác chỉ Quản trị viên" (owner
    # Q-NK-1 = A, 10-12-2026): cổng ``require_admin`` (trước: ``require_admin_or_manager``) ⇒ mục tự ẩn với Quản lý; dòng
    # bản kê không đổi, hợp đồng menu 3 giữ nguyên.
    "/admin/audit-logs": admin_audit_logs.list_audit_logs,
}

#: Mục menu KHÔNG có API chính hợp lệ (GET không tham số đường) — ``href`` → lý do. Không đánh giá, không trả về.
#: L1b: RỖNG — hai mục cũ ("/quota-tables", "/admin/priority-config") nay có API quyền riêng trong ``NAV_CATALOG``.
NAV_WITHOUT_PRIMARY_API: Dict[str, str] = {}

#: Mục bản kê Admin KHÔNG thấy THEO THIẾT KẾ — ``href`` → lý do (một dòng). MỘT nguồn cho tiêu chí của công cụ cổng phát
#: hành ``app/scripts/kiem_hop_dong_menu.py`` (G2 / G3): Admin đang hoạt động phải thấy BẰNG ĐÚNG ``NAV_CATALOG`` − các khoá
#: này (thiếu ⇒ đỏ, thừa ⇒ đỏ, khoá lạ ⇒ đỏ) — phương án (a), owner 05-12 (đính chính kế hoạch L1b bản 3 §2.4 mục 4 "đủ 54").
#: Đặt ở đây (không ở ``navigation_contract.py``): bản kê sống ở tệp này; ``navigation_contract.py`` bị khoá AST ĐÚNG MỘT phép
#: gán (G1 / G4 đọc nó bằng ``ast``). Khoá bằng ca ``test_b6b_hang_admin_khong_thay_bang_dung_tap_api_chinh_tu_choi_admin``
#: (CSDL thật: hằng = tập API chính từ chối Admin qua request thật) + ca thuần trong ``test_menu_dong_bo_quyen_catalog.py``.
NAV_ADMIN_HIDDEN_BY_DESIGN: Dict[str, str] = {
    "/ctv": "chỉ Cộng tác viên — cổng deps.require_collaborator_role đòi đúng vai collaborator; Admin không kế thừa vai ấy",
    "/cross-review": "chỉ Cán bộ có quyền duyệt chéo còn hiệu lực — cổng deps.require_cross_reviewer: vai khác Cán bộ ⇒ 403",
    "/dashboard/officer/collaborators": "chỉ Cán bộ (Q-L3-2) — cổng deps.require_own_collaborators_menu_access: vai khác ⇒ 403",
}
