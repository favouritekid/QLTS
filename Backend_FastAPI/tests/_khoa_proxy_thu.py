"""MỘT bảng giá trị khoá nginx–máy chủ (``SOCKET_PROXY_KEY``) cho hai ca dùng chung (CLAUDE.md §7):

* IP-U6 (``tests/unit/test_client_ip_helper.py``, Tier 2a) — validator ``Settings`` của backend;
* K-EQ (``tests/unit/test_nginx_template_packaging.py``, Tier 5) — CÙNG bảng chạy qua validator Python VÀ guard ``sh`` của
  nginx (``nginx/docker-entrypoint.d/10-qlts-kiem-bien.sh``): chấp nhận ⇔ chấp nhận, với mọi giá trị khác rỗng.

Giá trị SINH lúc chạy (``secrets``) — không một chuỗi khoá cố định nào nằm trong kho (giao việc S-SD + S-IP §2). Tham số
hoá theo NHÃN, không theo giá trị: giá trị không vào tên ca, không vào log CI.
"""
from __future__ import annotations

import secrets

#: Chuỗi giữ chỗ của ``.env.production.example`` — PHẢI bị từ chối ở cả hai tầng.
GIU_CHO = "CHANGE_ME_openssl_rand_hex_32"


def bang_khoa_proxy() -> list[tuple[str, str, bool]]:
    """``[(nhãn, giá trị, hợp lệ?)]``. Luật: rỗng = chưa cấu hình (validator nhận; guard nginx từ chối — phương án A);
    có giá trị thì phải khớp TOÀN BỘ ``[0-9a-f]{64,}``."""
    k64 = "a" + secrets.token_hex(32)[1:]  # có ít nhất một chữ cái ⇒ bản HOA chắc chắn khác bản thường
    return [
        ("rong", "", True),
        ("hex64", k64, True),
        ("hex128", secrets.token_hex(64), True),
        ("hex63", k64[:63], False),
        ("co_chu_g", k64[:63] + "g", False),
        ("hex64_hoa", k64.upper(), False),
        ("hex64_dau_cach_cuoi", k64 + " ", False),
        ("giu_cho", GIU_CHO, False),
    ]


NHAN_KHOA_PROXY = [nhan for nhan, _, _ in bang_khoa_proxy()]


def tra_khoa_proxy(nhan: str) -> tuple[str, bool]:
    """``(giá trị MỚI sinh, hợp lệ?)`` của nhãn ``nhan``."""
    return {n: (g, h) for n, g, h in bang_khoa_proxy()}[nhan]
