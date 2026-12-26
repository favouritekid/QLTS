// Bản phá giao diện của chặng 1 (hẹn + lý do từ chối). `phaiDo` là một đoạn tên ca phải đỏ.
const L = "src/components/leads/";
const TAB = L + "LeadTimelineTab.tsx";
const THE = "src/app/(dashboard)/leads/[id]/_components/LeadInfoTabs.tsx";
const HOP = L + "ConsultationDialog.tsx";
const GHI = L + "QuickConsultationSectionV2.tsx";
const NHAT_KY = "src/components/audit/AuditLogTimeline.tsx";
const CHON = L + "LossReasonQuickSelect.tsx";
const CA_TAB = L + "LeadTimelineTab.appointment.test.tsx";
const CA_THE = "src/app/(dashboard)/leads/[id]/_components/LeadInfoTabs.test.tsx";
const CA_HOP = L + "ConsultationDialog.appointment.test.tsx";
const CA_GHI = L + "QuickConsultationSectionV2.test.tsx";
const CA_NHAT_KY = "src/components/audit/AuditLogTimeline.test.tsx";
const CA_LY_DO = L + "ConsultationDialog.loss-reason.test.tsx";
const CA_LUU = L + "ConsultationSaveRunner.test.tsx";
const SO = "src/components/common/PhoneLink.tsx";
const THE_NHAC = L + "AppointmentAssistant.tsx";
const NUT_GOI = "src/hooks/useDialNumber.ts";
const CA_SO = "src/components/common/PhoneLink.test.tsx";
const CA_THE_NHAC = L + "AppointmentAssistant.test.tsx";
const CA_VIEC = "src/components/officer/dashboard/PriorityActions.test.tsx";
const CA_KHOA_SO = "src/lib/leads/phone-text.static.test.ts";
const BO_LUU = L + "ConsultationSaveRunner.tsx";
const HOOK = "src/hooks/useLeads.ts";
const NHIP = L + "AppointmentReminder.tsx";
const CA_HOOK = "src/hooks/useLeads.test.tsx";
const CA_NHIP = L + "AppointmentReminder.test.tsx";

const DOI_GIO = "if ((data.scheduled_at?.getTime() ?? null) !== (savedAt?.getTime() ?? null)) {";
const HIEN_DONG_NHAC = '{lead && (scheduleOption === "none" || scheduleOption === "keep") && (';
const GUI_GIU = "return { scheduled_at: draft.keptAppointment, keep_appointment: true };";
const TAI_LAI_KHI_409 = "if (data.keep_appointment && error.response?.status === 409) {";
const CA_GIU = "bấm giữ giờ thì gửi nguyên văn";
const CA_TRON = "giữ hẹn mà người khác vừa huỷ";
const KHI_NAO = "!lossReasonCode && (isNewStatus || isNewLossReason)) {";
const THIEU = ["«Ngừng tư vấn» chưa có lý do", "«Chưa quan tâm» chưa có lý do"];
const LOC = "chưa có lý do|chạm nhầm";

exports.NGUYEN_BAN = [CA_TAB, CA_THE, CA_HOP, CA_GHI, CA_NHAT_KY, CA_LY_DO, CA_LUU, CA_SO, CA_THE_NHAC, CA_VIEC, CA_KHOA_SO, CA_HOOK, CA_NHIP];
exports.BAN = [
  { ten: "huy_gui_ket_qua_da_huy", tep: TAB, ca: CA_TAB, phaiDo: ["huỷ hẹn chỉ bỏ giờ"],
    cap: [["            scheduled_at: null,\n", '            status_id: "sts19",\n            scheduled_at: null,\n']] },
  { ten: "huy_khong_noi_gio_dang_thay", tep: TAB, ca: CA_TAB, phaiDo: ["huỷ hẹn chỉ bỏ giờ"],
    cap: [["            expected_scheduled_at: cancellingConsultation.scheduled_at ?? null,\n", ""]] },
  { ten: "doi_khong_noi_gio_dang_thay", tep: TAB, ca: CA_TAB, phaiDo: ["dời hẹn gửi kèm giờ màn hình đang thấy"],
    cap: [["            expected_scheduled_at: reschedulingConsultation.scheduled_at ?? null,\n", ""]] },
  { ten: "to_noi_theo_gio", tep: TAB, ca: CA_TAB, phaiDo: ["bản đầy đủ tô nổi"],
    cap: [["const isActiveAppt = consultData?.is_active_appointment === true;",
      "const isActiveAppt = Boolean(consultData?.scheduled_at) && new Date(consultData?.scheduled_at as string).getTime() > Date.now();"]] },
  { ten: "ban_gon_to_moi_hen", tep: TAB, ca: CA_TAB, phaiDo: ["bản gọn cũng vậy"],
    cap: [['consultData?.is_active_appointment && "text-info-600"', '"text-info-600"']] },
  { ten: "the_lich_su_to_moi_hen", tep: THE, ca: CA_THE, phaiDo: ["chỉ tô nổi hẹn còn hiệu lực"],
    cap: [['consultData?.is_active_appointment ? "text-info-600" : "text-muted-foreground"', '"text-info-600"']] },
  { ten: "luon_gui_gio", tep: HOP, ca: CA_HOP, phaiDo: ["(2030-01-10T07:30:00.654321Z) thì không gửi giờ", "(null) thì không gửi giờ"],
    cap: [[DOI_GIO, "if (data || savedAt) {"]] },
  { ten: "so_chuoi_thay_vi_moc_gio", tep: HOP, ca: CA_HOP, phaiDo: ["(2030-01-10T07:30:00.654321Z) thì không gửi giờ"],
    cap: [[DOI_GIO, "if ((data.scheduled_at?.toISOString() ?? null) !== (savedAt ? consultation.scheduled_at : null)) {"]] },
  { ten: "bo_gio_ma_khong_gui", tep: HOP, ca: CA_HOP, phaiDo: ["Bỏ giờ"],
    cap: [["updateData.scheduled_at = data.scheduled_at?.toISOString() ?? null;", "updateData.scheduled_at = data.scheduled_at?.toISOString();"]] },
  { ten: "sua_khong_noi_gio_dang_thay", tep: HOP, ca: CA_HOP, phaiDo: ["Chọn giờ khác", "Bỏ giờ"],
    cap: [["        updateData.expected_scheduled_at = consultation.scheduled_at ?? null;\n", ""]] },
  { ten: "sua_quen_luot_dang_khong_co_hen", tep: HOP, ca: CA_HOP, phaiDo: ["đang thấy giờ null"],
    cap: [["updateData.expected_scheduled_at = consultation.scheduled_at ?? null;", "updateData.expected_scheduled_at = consultation.scheduled_at;\n        if (!consultation.scheduled_at) delete updateData.expected_scheduled_at;"]] },
  { ten: "dong_nhac_khong_tu_mat", tep: GHI, ca: CA_GHI, phaiDo: ["tới giờ hẹn thì dòng nhắc tự mất"],
    cap: [["const id = setInterval(onChange, 30_000);", "const id = setInterval(() => undefined, 30_000);"]] },
  { ten: "nhac_ca_khi_hen_da_qua", tep: GHI, ca: CA_GHI, phaiDo: ["hoặc hẹn đã qua, thì không nhắc"],
    cap: [["if (!current || !isCurrentUpcoming) return null;", "if (!current) return null;"]] },
  { ten: "nhac_ca_khi_da_chon_gio", tep: GHI, ca: CA_GHI, phaiDo: ["đặt giờ mới thì không mang dấu giữ hẹn"],
    cap: [[HIEN_DONG_NHAC, "{lead && ("]] },
  // --- giữ hẹn: người khác vừa dời / huỷ ---
  { ten: "giu_gio_ma_khong_mang_gio", tep: GHI, ca: CA_GHI, phaiDo: [CA_GIU],
    cap: [['editDraft({ scheduleOption: "keep", keptAppointment: appointment })', 'editDraft({ scheduleOption: "keep" })']] },
  { ten: "giu_hen_khong_noi_la_giu", tep: BO_LUU, ca: [CA_GHI, CA_LUU], loc: `${CA_GIU}|${CA_TRON}`, phaiDo: [CA_GIU, CA_TRON],
    cap: [[GUI_GIU, "return { scheduled_at: draft.keptAppointment };"]] },
  { ten: "giu_hen_mat_phan_le", tep: BO_LUU, ca: CA_GHI, phaiDo: [CA_GIU],
    cap: [[GUI_GIU, "return { scheduled_at: new Date(draft.keptAppointment ?? 0).toISOString(), keep_appointment: true };"]] },
  { ten: "bao_nham_khi_chua_tai_lead", tep: GHI, ca: CA_GHI, phaiDo: ["lead chưa tải lại xong thì không báo nhầm"],
    cap: [[HIEN_DONG_NHAC, HIEN_DONG_NHAC.replace("lead && ", "")]] },
  { ten: "hen_vua_doi_ma_khong_noi", tep: GHI, ca: [CA_GHI, CA_LUU], loc: `đang giữ mà hẹn|${CA_TRON}`,
    phaiDo: ["đang giữ mà hẹn vừa bị huỷ", "đang giữ mà hẹn vừa được dời", CA_TRON],
    cap: [["if (current && new Date(current).getTime() === new Date(kept).getTime()) return null;", "if (kept) return null;"]] },
  { ten: "giu_gio_moi_van_la_gio_cu", tep: GHI, ca: CA_GHI, phaiDo: ["đang giữ mà hẹn vừa được dời"],
    cap: [['renderAction("Giữ giờ mới", () => onKeep(current))', 'renderAction("Giữ giờ mới", () => onKeep(kept))']] },
  { ten: "giu_hen_hong_ma_khong_tai_lai", tep: HOOK, ca: [CA_HOOK, CA_LUU], loc: `hẹn định giữ vừa đổi|${CA_TRON}`, phaiDo: ["hẹn định giữ vừa đổi", CA_TRON],
    cap: [[TAI_LAI_KHI_409, "if (data.keep_appointment && error.response?.status === 410) {"]] },
  { ten: "loi_nao_cung_tai_lai", tep: HOOK, ca: CA_HOOK, phaiDo: ["bị từ chối (409)"],
    cap: [[TAI_LAI_KHI_409, "if (error.response?.status === 409) {"]] },
  { ten: "sua_hong_ma_khong_tai_lai", tep: HOOK, ca: CA_HOOK, phaiDo: ["bị từ chối vì màn hình đã cũ"],
    cap: [["cho thấy bản hiện tại.\n      void invalidateLeadQueries(queryClient, leadId, { timeline: true });\n", "cho thấy bản hiện tại.\n"]] },
  { ten: "nhat_ky_in_chuoi_may", tep: NHAT_KY, ca: CA_NHAT_KY, phaiDo: ["nói giờ hẹn cũ và mới"],
    cap: [['if (field === "scheduled_at") {', 'if (field === "khong_co") {']] },
  { ten: "nhat_ky_thieu_nhan", tep: NHAT_KY, ca: CA_NHAT_KY, phaiDo: ["nói giờ hẹn cũ và mới"],
    cap: [['  scheduled_at: "Giờ hẹn",\n', ""]] },
  // --- lý do từ chối ---
  { ten: "hop_chi_bat_khi_ket_thuc", tep: CHON, ca: CA_LY_DO, phaiDo: ["«đổi sang từ chối» mà chưa chọn lý do", "bỏ lý do đang có"],
    cap: [["  return showsLossReason(status);\n", "  return showsLossReason(status) && (status as { is_final?: boolean }).is_final === true;\n"]] },
  { ten: "form_chi_bat_khi_ket_thuc", tep: CHON, ca: CA_LUU, loc: LOC, phaiDo: [THIEU[1]],
    cap: [["  return showsLossReason(status);\n", "  return showsLossReason(status) && (status as { is_final?: boolean }).is_final === true;\n"]] },
  { ten: "chan_ca_luot_cu", tep: HOP, ca: CA_LY_DO, phaiDo: ["lượt từ chối cũ vốn không có lý do"],
    cap: [[KHI_NAO, "!lossReasonCode) {"]] },
  { ten: "quen_xet_bo_ly_do", tep: HOP, ca: CA_LY_DO, phaiDo: ["bỏ lý do đang có"],
    cap: [[KHI_NAO, "!lossReasonCode && isNewStatus) {"]] },
  { ten: "quen_xet_doi_ket_qua", tep: HOP, ca: CA_LY_DO, phaiDo: ["«đổi sang từ chối» mà chưa chọn lý do", "«đổi trạng thái» mà chưa chọn lý do"],
    cap: [[KHI_NAO, "!lossReasonCode && isNewLossReason) {"]] },
  { ten: "an_thanh_khi_thieu_ly_do", tep: GHI, ca: CA_LUU, loc: LOC, phaiDo: [...THIEU, "chạm nhầm kết quả từ chối"],
    cap: [["{draft && pendingOutcome && (\n", "{draft && pendingOutcome && !lacksLossReason && (\n"]] },
  { ten: "van_hien_luu_ngay", tep: GHI, ca: CA_LUU, loc: LOC, phaiDo: THIEU,
    cap: [["{!lacksLossReason && (\n", "{(\n"]] },
  { ten: "khong_noi_thieu_gi", tep: GHI, ca: CA_LUU, loc: LOC, phaiDo: THIEU,
    cap: [['{lacksLossReason && ". Chọn lý do để lưu."}', ""]] },
  // --- số điện thoại ---
  { ten: "goi_xong_thoi_nhac", tep: THE_NHAC, ca: CA_THE_NHAC, phaiDo: ["chưa ghi kết quả thì 5 phút sau nhắc lại"],
    cap: [["            onDial={onSnooze}\n", "            onDial={onDismiss}\n"]] },
  { ten: "the_dung_yen_sau_khi_goi", tep: THE_NHAC, ca: CA_THE_NHAC, phaiDo: ["chưa ghi kết quả thì 5 phút sau nhắc lại"],
    cap: [["            onDial={onSnooze}\n", ""]] },
  { ten: "khung_dung_yen_sau_khi_goi", tep: NHIP, ca: CA_NHIP, phaiDo: ["bấm gọi hẹn đầu thì khung được đóng"],
    cap: [["onDial={onNavigate}", ""]] },
  { ten: "chep_cung_tinh_la_goi", tep: SO, ca: [CA_SO, CA_THE_NHAC], phaiDo: ["không chạy onDial", "bấm số chỉ chép, thẻ không bị đóng"],
    cap: [["      void copyPhone(phone);\n      return;", "      void copyPhone(phone);\n      onDial?.();\n      return;"]] },
  { ten: "cu_bam_lan_ra_ngoai", tep: SO, ca: CA_SO, phaiDo: ["cú bấm không lan ra ngoài (mouse)", "cú bấm không lan ra ngoài (touch)"],
    cap: [["có cú bấm riêng.\n    e.stopPropagation();\n", "có cú bấm riêng.\n"]] },
  { ten: "hoi_be_rong_thay_vi_con_tro", tep: "src/hooks/useFinePointer.ts", ca: [CA_SO, CA_VIEC], phaiDo: ["bấm vào số là chép số liền", "không vẽ nút gọi, không có nút chép"],
    cap: [['"(hover: hover) and (pointer: fine)"', '"(min-width: 768px)"']] },
  { ten: "may_chuot_van_ve_nut_goi", tep: NUT_GOI, ca: CA_VIEC, phaiDo: ["không vẽ nút gọi, không có nút chép"],
    cap: [["return finePointer || !phone ?", "return !phone ?"]] },
  { ten: "nut_goi_quay_so_tho", tep: NUT_GOI, ca: CA_VIEC, phaiDo: ["ô ghi hai số: không có nút gọi nào"],
    cap: [["null : toDialNumber(phone);", "null : phone;"]] },
  { ten: "bang_in_thang_so", tep: L + "command-center/LeadsTable.tsx", ca: CA_KHOA_SO, phaiDo: ["không in thẳng số thành chữ", "thấy đủ chỗ dùng PhoneLink"],
    cap: [[`              <PhoneLink
                phone={row.original.phone}
                contactName={row.original.full_name}
                className="text-muted-foreground font-mono text-sm tabular-nums"
              />
`, `              <span className="text-muted-foreground font-mono text-sm tabular-nums">{row.original.phone}</span>
`]] },
  { ten: "nut_goi_viet_tay_lay_so_tho", tep: L + "command-center/LeadDetailPanel.tsx", ca: CA_KHOA_SO, phaiDo: ["liên kết tel: viết tay chỉ lấy số từ useDialNumber"],
    cap: [["<a href={`tel:${dialNumber}`}>Gọi ngay</a>", "<a href={`tel:${lead.phone}`}>Gọi ngay</a>"]] },
];
