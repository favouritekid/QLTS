"""Bản phá của phần "báo khi một kênh gửi tin hỏng": tên → (tệp, [(cũ, mới)], ca PHẢI đỏ)."""
KHO = "app/repositories/notification_delivery_repository.py"
BAO = "app/services/notification_alert_service.py"
TAC_VU = "app/tasks/delivery_tasks.py"
CA_MOI = "tests/services/test_channel_delivery_alerts.py"

TIEN = "TestKhongTruDuocTien"
IM = "TestKhongGuiDuocTinNao"
LAP = "TestChongLapVaAnToanPhien"
TRON = "TestTronTacVu"
HANG_DOI = "test_tin_da_dua_vao_hang_doi_gui_lai_khong_bao_du_hang_doi_cham_may_gio"

BAN_PHA = {
    "gop_kenh": (BAO, [(
        "arrived, last_arrival = arrivals.get(channel, (0, None))",
        "last_arrival = arrivals.get(channel, (0, None))[1]; arrived = sum(v[0] for v in arrivals.values())",
    )], {f"{IM}::test_tin_tot_o_kenh_khac_khong_che_kenh_hong"}),
    "bo_loi_nguoi_nhan": (BAO, [(
        "if settled and reason not in _RECIPIENT_SIDE_REASONS:", "if settled:",
    )], {f"{IM}::test_loi_phia_nguoi_nhan_khong_dem[consent_revoked]"}),
    "het_hen_thu_la_hong_han": (KHO, [(
        '(or_(model.status == "dead_lettered", failed_after_accepted), True),',
        "(and_(model.status.in_(self._FAILURE_STATUSES), model.next_retry_at.is_(None)), True),",
    )], {f"{IM}::{HANG_DOI}[False]", f"{IM}::{HANG_DOI}[True]"}),
    "tung_duoc_nhan_la_hong_han": (KHO, [(
        "model.sent_at >= model.last_attempt_at", "model.sent_at.isnot(None)",
    )], {f"{IM}::{HANG_DOI}[True]"}),
    "quen_nhan_roi_moi_bao_hong": (KHO, [(
        '(or_(model.status == "dead_lettered", failed_after_accepted), True),',
        '(model.status == "dead_lettered", True),',
    )], {f"{IM}::test_ba_tin_hong_han_khong_tin_nao_toi"}),
    "tinh_ca_tin_cho_thu_lai": (KHO, [(
        '(or_(model.status == "dead_lettered", failed_after_accepted), True),',
        "(model.status.in_(self._FAILURE_STATUSES), True),",
    )], {f"{IM}::test_tin_con_cho_thu_lai_chua_phai_hong_han"}),
    "bo_so_voi_tin_toi": (BAO, [(
        "if latest is None or (last_arrival is not None and latest <= last_arrival):", "if latest is None:",
    )], {f"{TIEN}::test_co_tin_toi_sau_lan_hong_thi_thoi"}),
    "chi_nhan_zalo_error": (BAO, [(
        '_ZALO_LABEL_PREFIXES = ("Zalo error", "Zalo callback error")', '_ZALO_LABEL_PREFIXES = ("Zalo error",)',
    )], {f"{TIEN}::test_zalo_nhan_roi_moi_bao_hong_tinh_gio_luc_bao"}),
    "bo_diem_luu": (BAO, [(
        "    async with db.begin_nested():\n        query = {", "    if True:\n        query = {",
    )], {f"{LAP}::test_cau_sql_kenh_hong_thi_canh_bao_cu_van_di"}),
    "bo_hoi_csdl": (BAO, [(
        "            if await repo.exists_event_delivery_with_dedupe_prefix(",
        "            if False and await repo.exists_event_delivery_with_dedupe_prefix(",
    )], {f"{TRON}::test_mat_redis_van_khong_bao_lai_trong_24_gio"}),
    "bo_dedupe_key": (TAC_VU, [(
        "                        dedupe_key=build_alert_dedupe_key(\n",
        "                        dedupe_key=None and build_alert_dedupe_key(\n",
    )], {f"{TRON}::test_nhieu_canh_bao_cung_luot_quan_tri_nhan_du"}),
    "redis_theo_loai": (BAO, [(
        'dedup_name = f"{alert[\'alert_type\']}:{channel}" if channel else alert["alert_type"]',
        'dedup_name = alert["alert_type"]',
    )], {f"{LAP}::test_hai_kenh_cung_hong_thi_moi_kenh_mot_canh_bao_va_giu_mot_gio"}),
}
