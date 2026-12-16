#!/usr/bin/env python
"""Preflight cấu hình: dựng ``Settings`` của ẢNH VỪA BUILD, TRƯỚC khi chạm CSDL.

Vì sao bước này tồn tại
-----------------------
``scripts/deploy.sh`` trước đây đi theo thứ tự:

    Step 4  build image
    Step 5  pg_dump                     ← bản sao được tạo
    Step 6  alembic upgrade head        ← mọi lỗi ⇒ "Migration failed" ⇒ RESTORE
    Step 7  pre_deploy_check.py         ← cổng cấu hình chạy SAU

``alembic upgrade head`` import ``app.config``, nên MỘT biến môi trường thiếu
làm ``Settings()`` raise **bên trong Step 6**. Script phân loại nhầm chuyện đó
là migration failure và kích hoạt replay ``pg_restore`` lên một CSDL production
**chưa hề thay đổi**. Bản thân lượt restore thừa đã tệ; tệ hơn là nếu chính nó
vấp thì hệ rơi vào trạng thái "schema nửa cũ nửa mới" mà deploy.sh cảnh báo là
không tiến không lùi.

Nói gọn: một lỗi CHÍNH TẢ trong ``.env.production`` có thể kéo theo một thao
tác khôi phục CSDL production. Bước này cắt đúng đường đó — cấu hình hỏng thì
dừng **trước** ``pg_dump``, nên không có bản sao nào được tạo, không có
migration nào chạy, và nhánh restore không bao giờ được chạm tới.

Vì sao chạy bằng ``--entrypoint python``
----------------------------------------
``Backend_FastAPI/Dockerfile`` khai ENTRYPOINT là ``docker-entrypoint.sh``, và
``docker compose run`` chỉ đè CMD chứ KHÔNG đè ENTRYPOINT. Thiếu
``--entrypoint`` thì chính bước preflight này sẽ chạy trọn
``alembic upgrade head`` + ``sync_notification_rules`` trước khi tới đây — tức
là gây ra đúng thứ nó sinh ra để ngăn. Cùng lý do với Step 7.

Không rò bí mật — khuôn cửa ra CLI S6 (gói dọn nhỏ, 09-12-2026)
-------------------------------------------------------------
Đầu ra của tệp này vào log Deploy (Actions, kho PUBLIC). Nó theo đúng khuôn của
mọi tiến trình dòng lệnh chạy lúc deploy (``_S6_CLI`` trong
``tests/unit/test_che_log_pii.py``):

* giai đoạn NẠP CẤU HÌNH (``from app.config import settings`` ở mức module) nằm
  trong một khối ``try`` mà nhánh bắt gọi ``thoat_cli_an_toan(…,
  bo_mo_ta=mo_ta_loi_an_toan)`` — chủ sở hữu mô tả lỗi cấu hình là
  ``app.utils.redact``: chỉ VỊ TRÍ + MÃ LỖI, không chữ lỗi. KHÔNG ``str(exc)``:
  ``ValidationError`` của pydantic tự chèn ``input_value=<giá trị đặt sai>``
  vào message, nên một biến bí mật đặt sai kiểu sẽ nằm nguyên văn trong log;
* khối ``if __name__ == "__main__"`` bắt mọi ngoại lệ còn lại ở cùng cửa ra;
* mã thoát phản ánh kết quả: ĐẠT ⇒ 0; cấu hình hỏng ⇒ 1 (``SystemExit(1)`` của
  cửa ra); Ctrl-C ⇒ 130. ``deploy.sh`` Step 4b dựa vào ``set -e`` / ``|| error``
  nên chỉ cần "khác 0 ⇔ hỏng" — hợp đồng này giữ nguyên.

Hai module cửa ra (``app.core.log_redaction``, ``app.utils.redact``) không side
effect, import được kể cả khi ``app.config`` không nạp nổi — nên chúng đứng
NGOÀI khối ``try``.

Phải gọi bằng ``python -m scripts.preflight_config``
---------------------------------------------------
Chạy theo đường tệp (``python scripts/preflight_config.py``) thì ``sys.path[0]``
là ``/app/scripts`` chứ không phải ``/app``, và ``import app`` chết bằng
``ModuleNotFoundError`` TRƯỚC khi tới bất kỳ phép kiểm nào — tức mọi deploy
dừng ở đây kể cả khi cấu hình hoàn toàn đúng. Đo được cả hai chiều: đường tệp
rc=1, module mode rc=0. ``tests/unit/test_deploy_startup_gates.py`` khoá cả
cách gọi trong ``deploy.sh`` lẫn hành vi thật của hai cách gọi.
"""
from __future__ import annotations

import sys

# Cửa ra CLI an toàn — hai module không side effect, import được kể cả khi app.config không nạp nổi (khuôn
# ``app/scripts/kiem_hop_dong_menu.py``; khoá ``tests/unit/test_che_log_pii.py`` ``_S6_CLI``). Chạy theo đường tệp
# thì CHÍNH dòng này chết bằng ``ModuleNotFoundError`` — đúng hợp đồng ``test_p4_kiem_nguoc_goi_theo_duong_tep_thi_hong``.
from app.core.log_redaction import thoat_cli_an_toan
from app.utils.redact import mo_ta_loi_an_toan

try:
    # Chính hành vi import này là phép kiểm: ``app/config.py`` dựng
    # ``Settings()`` rồi gọi ``_validate_production_secrets()`` ở cấp module.
    from app.config import settings
except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: giai đoạn nạp cấu hình
    if __name__ != "__main__":
        raise
    print("PREFLIGHT CẤU HÌNH: THẤT BẠI", file=sys.stderr)
    if isinstance(_loi, Exception):
        print(
            "  cần làm  : sửa .env.production rồi chạy lại deploy. "
            "CSDL CHƯA bị chạm — không bản sao nào được tạo, "
            "không migration nào chạy.",
            file=sys.stderr,
        )
    # Mô tả lỗi: CHỈ qua chủ sở hữu lỗi cấu hình (vị trí + mã lỗi), rồi thoát mã khác 0.
    thoat_cli_an_toan(_loi, ten="preflight_config", bo_mo_ta=mo_ta_loi_an_toan)


def main() -> int:
    # S-IP (IP-15, owner chọn A 16-12-2026): production thiếu khoá nginx–máy chủ ⇒ DỪNG phát hành ở Step 4b, trước
    # khi chạm CSDL. Backend lúc CHẠY vẫn nhận khoá rỗng (bộ đếm chung) — chặn ở đây, không chặn khởi động. Chỉ in
    # TÊN biến; giá trị (rỗng) và độ dài không bao giờ ra log Deploy (IP-14).
    if settings.APP_ENV == "production" and not settings.SOCKET_PROXY_KEY:
        print(
            "PREFLIGHT CẤU HÌNH: THẤT BẠI — SOCKET_PROXY_KEY chưa đặt trong .env.production.\n"
            "  cần làm  : ghi khoá theo RUNBOOK (GO-K, sinh trên VPS bằng openssl rand -hex 32) rồi chạy lại deploy. "
            "CSDL CHƯA bị chạm — không bản sao nào được tạo, không migration nào chạy.",
            file=sys.stderr,
        )
        return 1
    print(f"PREFLIGHT CẤU HÌNH: ĐẠT — APP_ENV={settings.APP_ENV}")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except BaseException as _loi:  # noqa: BLE001 — cửa ra CLI: mọi ngoại lệ
        thoat_cli_an_toan(_loi, ten="preflight_config", bo_mo_ta=mo_ta_loi_an_toan)
    sys.exit(rc)
