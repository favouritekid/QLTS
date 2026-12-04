# app/core/redis_keys.py
"""Tên khoá Redis mà NHIỀU TẦNG cùng phải biết — MỘT nguồn, mô-đun TRUNG LẬP.

KHÔNG import gì: không ``app.*``, không thư viện ngoài (khoá tĩnh ``test_ac1_redis_keys_la_mo_dun_trung_lap`` kiểm bằng AST).
Lý do tồn tại (gói P1 / AC-1, Codex K6): bảng khoá bảo mật ở ``app/database.py`` (tầng HẠ TẦNG, mọi tiến trình đều nạp) cần
tên hai khoá token Zalo OA, mà nơi GHI chúng là ``app/gateways/zalo.py`` (tầng cổng ngoài). Trước đây ``database.py``
import thẳng ``app.gateways.zalo`` ⇒ hạ tầng phụ thuộc cổng ngoài và mọi tiến trình phải nạp thêm VNPay / MoMo / httpx.
Nay CẢ HAI cùng import từ đây; ``database.py`` không còn import ``app.gateways`` (khoá tĩnh ``test_ac1_database_khong_import_gateways``).

Chọn ``app/core/`` vì nơi đây đã chứa các mô-đun hằng không phụ thuộc (``advisory_lock_keys``, ``task_constants``, ``constants``)
và ``database.py`` vốn đã import từ ``app.core`` (``log_redaction``) — không thêm cạnh phụ thuộc mới.

Chỉ đặt vào đây tên khoá được HAI tầng trở lên dùng chung. Khoá chỉ một tầng dùng thì để ở tầng đó. Đổi / thêm tên khoá ở đây ⇒
rà bảng khoá bảo mật ``SECURITY_KEY_PREFIXES`` / ``SECURITY_EXACT_KEYS`` trong ``app/database.py`` và bảng ĐỘC LẬP trong
``tests/security/test_admin_cache_security_keys.py``.
"""

# Token OA Zalo của trường (``gateways/zalo.py`` ghi / đọc). Khoá chính xác — KHÔNG phải tiền tố (xem ``SECURITY_EXACT_KEYS``).
ZALO_ACCESS_TOKEN_KEY = "zalo:access_token"
ZALO_REFRESH_TOKEN_KEY = "zalo:refresh_token"
