"""Bản phá của phần "từ chối phải có lý do": tên → (tệp, [(cũ, mới)], ca PHẢI đỏ)."""
LUAT = "app/services/pipeline_service.py"
DICH_VU = "app/services/lead_service.py"
ROUTE = "app/routers/leads.py"
CA_MOI = "tests/services/test_loss_reason_required.py"

THIEU = "test_tu_choi_thieu_ly_do_thi_khong_luu_gi_co_du_thi_luu"
SUA_PHAN_KHAC = "test_luot_tu_choi_cu_van_sua_duoc_phan_khac"
HUY_HEN = "test_luot_tu_choi_cu_thieu_ly_do_van_huy_duoc_hen"
BO_LY_DO = "test_bo_ly_do_dang_co_thi_khong_luu_gi"
BA_DUONG = {f"{THIEU}[{duong}]" for duong in ("them", "sua", "doi_thang")}
KHI_DOI = (
    "                if effective_status and (\n"
    "                    consultation.consultation_status_id != old_consultation_status_id\n"
    "                    or consultation.loss_reason_code != current_loss_reason_code\n"
    "                ):\n"
)

BAN_PHA = {
    "bo_duong_them": (DICH_VU, [(
        "            pipeline_service.ensure_loss_reason(new_status, data.loss_reason_code)\n", "",
    )], {f"{THIEU}[them]"}),
    "bo_duong_sua": (DICH_VU, [(KHI_DOI, "                if False:\n")], {f"{THIEU}[sua]", BO_LY_DO}),
    "bo_duong_doi_thang": (ROUTE, [(
        "    pipeline_service.ensure_loss_reason(validated_status, status_update.loss_reason_code)\n", "",
    )], {f"{THIEU}[doi_thang]"}),
    "chi_ket_qua_ket_thuc": (LUAT, [(
        '    if status.outcome_type != "negative":\n        return\n',
        '    if status.outcome_type != "negative" or not status.is_final:\n        return\n',
    )], BA_DUONG | {BO_LY_DO}),
    "nhan_ma_la": (LUAT, [(
        '    if loss_reason_code not in {reason["code"] for reason in LOSS_REASONS}:\n',
        "    if not loss_reason_code:\n",
    )], BA_DUONG),
    "xet_co_gui_ket_qua": (DICH_VU, [(
        "                    consultation.consultation_status_id != old_consultation_status_id\n"
        "                    or consultation.loss_reason_code != current_loss_reason_code\n",
        '                    "status_id" in update_data\n'
        "                    or consultation.loss_reason_code != current_loss_reason_code\n",
    )], {f"{SUA_PHAN_KHAC}[True-None]", f"{SUA_PHAN_KHAC}[True-MA_CU]"}),
    "xet_co_gui_ly_do": (DICH_VU, [(
        "                    or consultation.loss_reason_code != current_loss_reason_code\n",
        '                    or "loss_reason_code" in update_data\n',
    )], {f"{SUA_PHAN_KHAC}[{ca}-{ma}]" for ca in ("True", "False") for ma in ("None", "MA_CU")}),
    "luc_nao_cung_xet": (DICH_VU, [(KHI_DOI, "                if effective_status:\n")],
                         {HUY_HEN, f"{SUA_PHAN_KHAC}[False-None]"}),
    "quen_ly_do_bi_bo": (DICH_VU, [(
        "                    or consultation.loss_reason_code != current_loss_reason_code\n", "",
    )], {BO_LY_DO}),
    "quen_ket_qua_doi": (DICH_VU, [(
        "                    consultation.consultation_status_id != old_consultation_status_id\n"
        "                    or consultation.loss_reason_code != current_loss_reason_code\n",
        "                    consultation.loss_reason_code != current_loss_reason_code\n",
    )], {f"{THIEU}[sua]"}),
}
