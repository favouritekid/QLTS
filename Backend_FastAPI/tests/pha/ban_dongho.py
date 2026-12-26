"""Bản phá cũ của ca đồng hồ: ca ấy đổi dữ liệu theo luật hẹn mới nên phải chứng minh lại là còn bắt được."""
CA_MOI = "tests/services/test_officer_priority_actions.py"

BAN_PHA = {
    "gio_cua_giao_dich": ("app/repositories/lead_repository.py", [(
        "return await self.db.scalar(select(func.clock_timestamp()))", "return await self.db.scalar(select(func.now()))",
    )], {"test_luot_luu_cho_khoa_qua_gio_hen_thi_tinh_theo_gio_that"}),
}
