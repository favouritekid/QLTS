"""Bản phá của phần lịch hẹn: tên → (tệp, [(cũ, mới)], ca PHẢI đỏ)."""
KHO = "app/repositories/lead_repository.py"
PHA = "app/services/phase_manager.py"
DICH_VU = "app/services/lead_service.py"
TAC_VU = "app/tasks/notification_tasks.py"
SU_KIEN = "app/core/event_catalog.py"
ROUTE = "app/routers/leads.py"
HO_SO = "app/services/admission_service.py"

CA_MOI = "tests/services/test_open_appointment.py"


def bang(*ten):
    return {f"test_bang_ca_lich_su[{t}]" for t in ten}


def tac_vu(*ten):
    return {f"test_tac_vu_nhac_theo_cung_luat[{t}]" for t in ten}


HUY = "test_huy_chi_bo_gio_con_ket_qua_va_ly_do_giu_nguyen"
SONG_LAI = "test_huy_hen_moi_khong_lam_hen_cu_song_lai"
SUA_NHAM = "test_sua_luot_bo_gio_dat_nham_thi_hen_cu_song_lai"
GIO_DOI = "test_chi_gio_that_su_doi_moi_duoc_nhac_lai"
BAM_LUU = "test_mo_doi_roi_bam_luu_ma_khong_doi_gio"
DAT_MUON = "test_dat_gio_o_luot_ma_sau_no_da_co_luot_khac_thi_bao_loi"
TRUNG_GIO = "test_hai_luot_trung_gio_ghi_thi_huy_hen_dang_thay_la_het_nhac"
DUNG_LUC = "test_doi_hen_dung_luc_tac_vu_vua_nhac"
TRUOC_GOI_HUT = "test_can_bo_doi_va_huy_hen_dung_truoc_luot_goi_hut"
LUOT_CU = "test_luot_cu_khong_co_hen_con_hieu_luc_van_bi_chan"
NHAC_LAI = "test_moi_gio_hen_duoc_nhac_dung_mot_lan_du_doi_di_roi_dat_lai"
BAN_CU_DA_NHAC = "test_giu_hen_ma_ban_cu_da_nhac_thi_khong_ai_nhan_tin_lan_hai"
VUA_HUY = "test_quan_ly_vua_huy_thi_can_bo_bam_luu_khong_dat_lai_hen"
VUA_DOI = "test_quan_ly_vua_doi_thi_can_bo_khong_ghi_de_gio_moi"
CUNG_Y = "test_hai_nguoi_cung_mot_y_thi_nguoi_sau_khong_bi_bao_loi"
DAT_GIO = "test_dat_gio_vao_luot_dang_khong_co_hen"
GIU_HEN = "test_giu_gio_hen_chi_ghi_khi_hen_con_dung_gio_ay"
ROUTE_GIU = "test_giu_hen_vua_bi_huy_qua_http_thi_bi_tu_choi_va_khong_ghi_gi"
ROUTE_HUY = "test_huy_qua_http_thi_man_cua_can_bo_phu_trach_tu_lam_moi"
ROUTE_DOI = "test_doi_ca_ket_qua_lan_gio_o_luot_khong_moi_nhat_cung_bao_lam_moi"
ROI_LUONG = "test_moc_ho_so_bao_khach_roi_luong_thi_lead_het_hen_ngay"
RUT_HO_SO = "test_rut_ho_so_thi_lead_het_hen_ngay"
QUAN_LY = "test_quan_ly_huy_hen_da_bi_hen_khac_thay_thi_duoc_bao_tai_lai"

# tên → (tệp, [(cũ, mới)], ca mới PHẢI đỏ). Đỏ thêm ca khác thì in ra chứ không coi là hỏng.
BAN_PHA = {
    # --- luật ---------------------------------------------------------------------------------
    "bo_noi_chuyen_duoc": (KHO, [(
        "                        later.consultation_status_id.not_in(MISSED_CALL_STATUS_IDS),\n", "",
    )], bang("da_noi_chuyen_som", "hen_xa_da_noi_chuyen", "luot_sau_bao_da_huy", "luot_sau_method_trong")
        | tac_vu("da_noi_chuyen")),
    "bo_dat_gio_moi": (KHO, [(
        "                        later.scheduled_at.isnot(None),\n", "",
    )], bang("goi_hut_dat_gio_moi") | tac_vu("goi_hut_dat_gio_khac")),
    "tu_dung_gio_hen": (KHO, [(
        "                        >= appointment.scheduled_at - APPOINTMENT_REMINDER_LEAD,\n",
        "                        >= appointment.scheduled_at,\n",
    )], bang("goi_hut_truoc_15_phut")),
    "lon_hon_thay_vi_tu": (KHO, [(
        "                        >= appointment.scheduled_at - APPOINTMENT_REMINDER_LEAD,\n",
        "                        > appointment.scheduled_at - APPOINTMENT_REMINDER_LEAD,\n",
    )], bang("goi_hut_truoc_15_phut")),
    "tinh_luot_he_thong": (KHO, [(
        "                    later.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD),\n", "",
    )], bang("dong_he_thong_sau", "he_thong_ghi_sts07", "he_thong_ghi_sts16") | tac_vu("vua_nop_ho_so")),
    "method_trong_la_he_thong": (KHO, [(
        "                    later.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD),\n",
        "                    later.method != SYSTEM_CONSULTATION_METHOD,\n",
    )], bang("luot_sau_method_trong")),
    "hom_qua_bo_luot_he_thong": (KHO, [(
        "        .where(recorded_after_appointment(newer))\n",
        "        .where(recorded_after_appointment(newer),\n"
        "               newer.method.is_distinct_from(SYSTEM_CONSULTATION_METHOD))\n",
    )], bang("hom_qua_co_dong_he_thong", "ngay_theo_gio_viet_nam")),
    "chi_so_ngay_ghi": (KHO, [(
        "                and_(\n"
        "                    other.consultation_date == appointment.consultation_date,\n"
        "                    other.id > appointment.id,\n"
        "                ),\n", "",
    )], bang("trung_gio_ghi_luot_ghi_sau_thang", "trung_gio_ghi_hen_hom_qua_va_hen_hom_nay",
             "trung_gio_ghi_hom_qua_goi_hut_ghi_sau")),
    "hom_qua_chi_so_ngay_ghi": (KHO, [(
        "        .where(recorded_after_appointment(newer))\n",
        "        .where(newer.lead_id == appointment.lead_id, newer.deleted_at.is_(None),\n"
        "               newer.consultation_date > appointment.consultation_date)\n",
    )], bang("trung_gio_ghi_hen_hom_qua_va_hen_hom_nay", "trung_gio_ghi_hom_qua_goi_hut_ghi_sau")
        | {TRUNG_GIO}),
    "trung_gio_khong_xet_thu_tu": (KHO, [(
        "                    other.id > appointment.id,\n", "                    other.id != appointment.id,\n",
    )], bang("trung_gio_ghi_hen_ghi_sau", "trung_gio_ghi_hen_hom_nay_ghi_truoc")),
    "quen_ket_qua_trong": (KHO, [(
        "                        later.consultation_status_id.is_(None),\n", "",
    )], bang("luot_sau_ket_qua_trong")),
    "quen_luot_sau_da_xoa": (KHO, [(
        "            other.deleted_at.is_(None),\n", "",
    )], bang("luot_dat_gio_moi_bi_xoa", "hom_qua_luot_goi_lai_bi_xoa")),
    "quen_hen_da_xoa": (KHO, [(
        "        appointment.deleted_at.is_(None),\n", "",
    )], bang("hen_bi_xoa")),
    "ngay_theo_utc": (KHO, [(
        "    start_of_today = now.astimezone(VN_TZ).replace(",
        "    start_of_today = now.astimezone(timezone.utc).replace(",
    )], bang("ngay_theo_gio_viet_nam")),
    "bo_ket_qua_cua_hen": (KHO, [(
        "        appointment.consultation_status_id.in_(pending_followup_status_subquery()),\n", "",
    )], bang("hen_o_ket_qua_ket_thuc", "hen_o_ket_qua_da_huy")),
    "bo_khach_da_roi_luong": (KHO, [(
        "                    later.consultation_status_id.in_(APPOINTMENT_ENDING_SYSTEM_STATUS_IDS),\n",
        "                    later.consultation_status_id.in_([\"khong_co\"]),\n",
    )], bang("he_thong_bao_sts08", "he_thong_bao_sts11", "he_thong_bao_sts12") | tac_vu("da_nhap_hoc")),
    "roi_luong_la_moi_ket_thuc": (PHA, [(
        'APPOINTMENT_ENDING_SYSTEM_STATUS_IDS: Set[str] = {"sts08", "sts11", "sts12"}',
        'APPOINTMENT_ENDING_SYSTEM_STATUS_IDS: Set[str] = {"sts08", "sts11", "sts12", "sts16", "sts18", "sts20"}',
    )], bang("he_thong_ghi_sts16", "he_thong_ghi_sts18", "he_thong_ghi_sts20")),
    "nhan_tin_la_noi_chuyen_duoc": (PHA, [(
        'MISSED_CALL_STATUS_IDS: Set[str] = {"sts01", "sts15"}', 'MISSED_CALL_STATUS_IDS: Set[str] = {"sts01"}',
    )], bang("nhan_tin_khong_tra_loi")),
    # --- từng nơi trong ba nơi giữ luật cũ ------------------------------------------------------
    "gio_hen_cua_lead_luat_cu": (KHO, [(
        "        return open_appointments[0].scheduled_at if open_appointments else None\n",
        "        return await self.db.scalar(select(func.min(models.Consultation.scheduled_at)).where(\n"
        "            models.Consultation.lead_id == lead_id, models.Consultation.deleted_at.is_(None),\n"
        "            models.Consultation.consultation_status_id.in_(pending_followup_status_subquery())))\n",
    )], bang("da_noi_chuyen_som", "luot_moi_dat_hen_xa_hon")),
    "tac_vu_nhac_luat_cu": (TAC_VU, [
        ("                        open_appointment_condition(now),\n",
         "                        Consultation.consultation_status_id.in_(pending_followup_status_subquery()),\n"),
        ("            open_appointment_condition,\n", "            pending_followup_status_subquery,\n"),
    ], tac_vu("da_noi_chuyen", "goi_hut_dat_gio_khac", "da_nhap_hoc")),
    "co_tren_dong_thoi_gian_luat_cu": (DICH_VU, [(
        "        if open_appointments:\n            active_appointment_id = open_appointments[0].id\n",
        "        cu = [c for c in live_consults if c.scheduled_at and c.consultation_status_id != 'sts19'\n"
        "              and not (c.consultation_status and c.consultation_status.is_final)]\n"
        "        if cu:\n            active_appointment_id = min(cu, key=lambda c: c.scheduled_at).id\n",
    )], bang("da_noi_chuyen_som", "luot_moi_dat_hen_xa_hon", "goi_hut_sau_gio_hen")),
    "cong_nhan_moi_luot": (DICH_VU, [(
        "                and bool(open_appointments)\n                and open_appointments[0].id == consultation_id\n",
        "",
    )], {LUOT_CU}),
    # --- dời ----------------------------------------------------------------------------------
    "doi_khoa_ma_khong_tat_dau": (DICH_VU, [(
        "                    consultation.reminder_sent = False\n", "                    pass\n",
    )], {NHAC_LAI, DUNG_LUC, f"{GIO_DOI}[lech_18_giay]"}),
    "khoa_theo_luot": (SU_KIEN, [(
        '"reminder:${lead_id}:${scheduled_at}"', '"reminder:${lead_id}:${consultation_id}"',
    )], {NHAC_LAI}),
    "khoa_con_ma_luot": (SU_KIEN, [(
        '"reminder:${lead_id}:${scheduled_at}"', '"reminder:${lead_id}:${consultation_id}:${scheduled_at}"',
    )], {NHAC_LAI}),
    "khong_xet_da_nhac_o_luot_khac": (TAC_VU, [(
        "                        ~already_reminded_at_this_time,\n", "",
    )], {f"{BAN_CU_DA_NHAC}[giu_hen]"}),
    "da_nhac_tinh_moi_gio": (TAC_VU, [(
        "                    reminded.scheduled_at == Consultation.scheduled_at,\n", "",
    )], {f"{BAN_CU_DA_NHAC}[doi_gio_khac]"}),
    "da_nhac_tinh_ca_chua_nhac": (TAC_VU, [(
        "                    reminded.reminder_sent.is_(True),\n", "",
    )], tac_vu("chua_ai_goi")),
    "da_nhac_cua_moi_lead": (TAC_VU, [(
        "                    reminded.lead_id == Consultation.lead_id,\n", "",
    )], tac_vu("chua_ai_goi")),
    "tat_dau_ca_khi_gio_khong_doi": (DICH_VU, [(
        '                    del update_data["scheduled_at"]\n',
        '                    del update_data["scheduled_at"]\n'
        "                    consultation.reminder_sent = False\n",
    )], {f"{GIO_DOI}[mat_phan_le]", f"{GIO_DOI}[khong_mui_cung_gio]"}),
    "quen_gio_khong_mui": (DICH_VU, [(
        "    old, new = _as_utc(old), _as_utc(new)\n", "",
    )], {f"{GIO_DOI}[khong_mui_cung_gio]", f"{GIO_DOI}[khong_mui_gio_khac]"}),
    "nguong_60_giay": (DICH_VU, [(
        "    return abs((new - old).total_seconds()) < 1\n", "    return abs((new - old).total_seconds()) < 60\n",
    )], {f"{GIO_DOI}[lech_18_giay]"}),
    "khong_doc_lai_duoi_khoa": (DICH_VU, [(
        "                .execution_options(populate_existing=True)\n            )\n"
        "            consultation = consultation_result.scalar_one_or_none()\n",
        "            )\n            consultation = consultation_result.scalar_one_or_none()\n",
    )], {DUNG_LUC}),
    "tinh_quan_ly_hen_sau_khi_bo_gio": (DICH_VU, [(
        "                is_appointment_only\n                and bool(open_appointments)\n",
        '                set(update_data) == {"scheduled_at"}\n                and bool(open_appointments)\n',
    )], {BAM_LUU}),
    "dat_gio_muon_khong_bao": (DICH_VU, [(
        "                if consultation_id not in still_open:\n", "                if False:\n",
    )], {f"{DAT_MUON}[{t}]" for t in ("da_noi_chuyen", "da_co_hen_khac", "khach_rut_ho_so")}),
    # --- người khác đổi hẹn trước ---------------------------------------------------------------
    "khong_xet_gio_dang_thay": (DICH_VU, [(
        "            if is_schedule_changed and (\n", "            if False and (\n",
    )], {f"{VUA_HUY}[{t}]" for t in ("nut_doi_tab_cu", "nut_doi", "hop_sua_tab_cu", "hop_sua")}
        | {f"{VUA_DOI}[{t}]" for t in ("nut_doi", "nut_huy", "hop_sua_bo_gio")}),
    "bo_qua_tab_cu": (DICH_VU, [(
        "                else old_scheduled_at is None\n", "                else False\n",
    )], {f"{VUA_HUY}[nut_doi_tab_cu]", f"{VUA_HUY}[hop_sua_tab_cu]"}),
    "tab_cu_chi_xet_nut_doi": (DICH_VU, [(
        "                else old_scheduled_at is None\n",
        "                else is_appointment_only and old_scheduled_at is None\n",
    )], {f"{VUA_HUY}[hop_sua_tab_cu]"}),
    "chi_xet_khi_hen_da_mat": (DICH_VU, [(
        "                not _is_same_appointment_time(old_scheduled_at, seen_scheduled_at)\n",
        "                old_scheduled_at is None\n",
    )], {f"{VUA_DOI}[{t}]" for t in ("nut_doi", "nut_huy", "hop_sua_bo_gio")} | {DAT_GIO}),
    "bao_loi_ca_khi_trung_y": (DICH_VU, [(
        "            if is_schedule_changed and (\n",
        "            if (declares_seen_schedule or is_schedule_changed) and (\n",
    )], {f"{CUNG_Y}[cung_doi_sang_mot_gio]", f"{CUNG_Y}[cung_huy]"}),
    "gio_dang_thay_tinh_la_noi_dung_sua": (DICH_VU, [(
        'update_data.pop("expected_scheduled_at", None)', 'update_data.get("expected_scheduled_at")',
    )], {f"{TRUOC_GOI_HUT}[doi]", f"{TRUOC_GOI_HUT}[huy]", BAM_LUU}),
    # --- giữ hẹn --------------------------------------------------------------------------------
    "giu_hen_khong_xet_gi": (DICH_VU, [(
        "            if data.keep_appointment and not _is_same_appointment_time(\n",
        "            if False and not _is_same_appointment_time(\n",
    )], {f"{GIU_HEN}[vua_doi]", f"{GIU_HEN}[vua_huy]", ROUTE_GIU}),
    "giu_hen_chi_xet_con_hen_nao_khong": (DICH_VU, [(
        "            if data.keep_appointment and not _is_same_appointment_time(\n"
        "                lead.next_activity_at, data.scheduled_at\n            ):\n",
        "            if data.keep_appointment and lead.next_activity_at is None:\n",
    )], {f"{GIU_HEN}[vua_doi]"}),
    # --- huỷ ----------------------------------------------------------------------------------
    "huy_chi_bo_mot_hen_cu": (DICH_VU, [(
        "            reason=\"Bỏ lịch hẹn cũ khi huỷ lịch hẹn mới hơn\",\n        )\n        await db.flush()\n",
        "            reason=\"Bỏ lịch hẹn cũ khi huỷ lịch hẹn mới hơn\",\n        )\n        await db.flush()\n"
        "        return\n",
    )], {SONG_LAI}),
    "sua_cung_bo_hen_cu": (DICH_VU, [(
        "            if is_schedule_changed and is_cancel:\n",
        '            if is_schedule_changed and update_data["scheduled_at"] is None:\n',
    )], {SUA_NHAM}),
    "khong_hieu_tab_cu": (DICH_VU, [(
        '                set(update_data) == {"status_id", "scheduled_at"}\n', "                False\n",
    )], {f"{HUY}[tab_chua_tai_lai]"}),
    "chi_hieu_tab_cu_khi_con_gio": (DICH_VU, [(
        '                set(update_data) == {"status_id", "scheduled_at"}\n',
        '                set(update_data) == {"status_id", "scheduled_at"} and consultation.scheduled_at\n',
    )], {f"{HUY}[tab_chua_tai_lai]"}),
    "nhat_ky_khong_mang_ten_lead": (DICH_VU, [(
        '        entity_type="Lead",\n        entity_id=lead.id,\n        action="updated",\n'
        '        changes={"scheduled_at": {"old": old, "new": new}},\n',
        '        entity_type="Consultation",\n        entity_id=consultation_id,\n        action="updated",\n'
        '        changes={"scheduled_at": {"old": old, "new": new}},\n',
    )], {f"{HUY}[nut_huy]", SONG_LAI}),
    # --- quyền --------------------------------------------------------------------------------
    "cong_van_doi_luot_moi_nhat": (DICH_VU, [(
        "                check_latest=not is_appointment_mgmt,\n", "",
    )], {f"{TRUOC_GOI_HUT}[doi]", f"{TRUOC_GOI_HUT}[huy]", BAM_LUU}),
    "co_van_doi_luot_moi_nhat": (DICH_VU, [(
        "            check_latest=False, check_24h=False,\n", "            check_24h=False,\n",
    )], bang("goi_som_khong_gap", "hen_xa_goi_hut")),
    "cong_van_doi_24_gio": (DICH_VU, [(
        "                check_24h=not is_appointment_mgmt,\n", "                check_24h=True,\n",
    )], {f"{TRUOC_GOI_HUT}[doi]", f"{TRUOC_GOI_HUT}[huy]"}),
    "bo_cau_rieng": (DICH_VU, [(
        '                if is_appointment_only and blocker in ("not_latest", "expired_24h"):\n',
        "                if False:\n",
    )], {LUOT_CU}),
    "quan_ly_huy_duoc_hen_da_bi_thay": (DICH_VU, [(
        "            if is_cancel and open_appointments and not is_appointment_mgmt:\n",
        "            if False:\n",
    )], {f"{QUAN_LY}[{gio}-{cach}]" for gio in ("con_gio", "nguoi_khac_vua_bo_gio")
         for cach in ("nut_huy", "tab_chua_tai_lai")}),
    "chi_chan_khi_luot_cu_con_gio": (DICH_VU, [(
        "            if is_cancel and open_appointments and not is_appointment_mgmt:\n",
        "            if is_cancel and is_schedule_changed and open_appointments and not is_appointment_mgmt:\n",
    )], {f"{QUAN_LY}[nguoi_khac_vua_bo_gio-{cach}]" for cach in ("nut_huy", "tab_chua_tai_lai")}),
    # --- khách rời luồng ------------------------------------------------------------------------
    "moc_ho_so_quen_tinh_lai": (HO_SO, [(
        "        await lead_cache_service.update_lead_cache(db, lead.id, lead)\n", "",
    )], {ROI_LUONG, RUT_HO_SO}),
    "tinh_lai_khi_luot_chua_xuong_csdl": (HO_SO, [(
        "        await db.flush()  # phiên không tự flush: lượt vừa thêm phải xuống CSDL thì mới tính vào được\n", "",
    )], {ROI_LUONG, RUT_HO_SO}),
    "chi_tinh_lai_khi_nhap_hoc": (HO_SO, [(
        "    if projection.consultation_status_id in APPOINTMENT_ENDING_SYSTEM_STATUS_IDS:\n",
        "    if projection.consultation_status_id == \"sts11\":\n",
    )], {ROI_LUONG, RUT_HO_SO}),
    # --- tín hiệu làm mới -----------------------------------------------------------------------
    "chi_bao_khi_ket_qua_khong_doi": (ROUTE, [(
        "    if result.scheduled_at != old_scheduled_at:\n",
        "    if result.scheduled_at != old_scheduled_at and result.consultation_status_id == old_status_id:\n",
    )], {ROUTE_DOI}),
    "khong_chep_gio_cu": (ROUTE, [(
        "    if result.scheduled_at != old_scheduled_at:\n",
        "    if result.scheduled_at != (consultation.scheduled_at if consultation else None):\n",
    )], {ROUTE_HUY, ROUTE_DOI}),
}
