"""Bản phá của phần "giờ yên lặng theo giờ Việt Nam"."""
CA_MOI = "tests/services/test_notification_preference.py"
CA = "TestNotificationPreferenceService::test_quiet_hours_follow_vietnam_time_not_server_time"

BAN_PHA = {
    "gio_may_chu": ("app/services/notification_preference_service.py", [(
        "now = datetime.now(VN_TZ).time()", "now = datetime.now().time()",
    )], {f"{CA}[server_utc0-True]", f"{CA}[server_utc1-False]"}),
}
