#!/usr/bin/env bash
# =============================================================================
# reset-gen-lui-d1.sh — bước L1 (ĐO, chỉ đọc) / L2 (ĐỔI, --apply) của runbook LÙI gói D lượt D1
# =============================================================================
# Bối cảnh (kế hoạch gói D bản 3.1 §4 D1.7, quyết định owner R92): sau khi LÙI về mã trước D1, khoá reset_gen của
# người nào còn giữ thế hệ CHỮ (link do mã D1 cấp trong 30 phút trước lúc lùi, chưa dùng) thì mã cũ KHÔNG cấp được link
# mới cho người ấy (INCR lỗi trên chữ) và mỗi lần họ xin lại, hạn bị kéo về 30 phút. Script này đổi từng khoá CHỮ thành
# dấu SỐ 1000000000000, GIỮ NGUYÊN hạn — mã cũ khi ấy cấp được link mới ngay. Khoá giữ số / khoá vắng: không đụng.
#
# CHẠY Ở ĐÂU: TRÊN máy chủ, trong thư mục triển khai (có docker-compose.yml + .env.production), bằng bash. KHÔNG chạy
# trong container backend: sau khi lùi, container ấy chạy ảnh CŨ, không có công cụ này. Lệnh đi thẳng vào container
# redis (db 1) bằng docker exec. Chạy SAU khi ảnh cũ đã thay HẾT ảnh mới — còn một tiến trình mã mới thì nó có thể ghi
# thế hệ chữ mới sau lượt đổi.
#
# TRƯỚC KHI CHẠY: so sha256 của tệp này và reset-gen-lui-d1.lua (cùng thư mục) trên máy chủ với sha ghi trong bàn giao
# PR D1 — bản trên máy chủ có thể ở SHA khác sau khi lùi; lấy hai tệp từ ĐÚNG commit D1.
#
# Fail-closed (CLAUDE.md toàn cục §8):
#   * cờ CHO PHÉP QLTS_RESET_GEN_LUI_D1_ENABLED=1 (mặc định tắt) VÀ QLTS_RESET_GEN_LUI_D1_HOST gõ ĐÚNG tên máy đích;
#   * mặc định CHẠY THỬ (chỉ đọc, chỉ in số đếm); GHI chỉ khi có --apply — GHI REDIS PRODUCTION ⇒ GO riêng của owner;
#   * KHÔNG in tên khoá (tên khoá mang user id), không ghi tên khoá ra tệp — chỉ in số đếm;
#   * mã thoát ≠ 0 khi có khoá không đọc / không đổi được.
#
# Dùng (trong thư mục triển khai):
#   L1: QLTS_RESET_GEN_LUI_D1_ENABLED=1 QLTS_RESET_GEN_LUI_D1_HOST=<tên máy> bash scripts/reset-gen-lui-d1.sh
#   L2: QLTS_RESET_GEN_LUI_D1_ENABLED=1 QLTS_RESET_GEN_LUI_D1_HOST=<tên máy> bash scripts/reset-gen-lui-d1.sh --apply
#   L3: chạy lại L1 ⇒ CHỮ=0.
# Khoá kiểm: Backend_FastAPI/tests/unit/test_reset_gen_lui_d1_tool.py (LT1–LT6, Tier 5).
set -u
set -o pipefail

DAU_SO="1000000000000"
THU_MUC_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEP_LUA="$THU_MUC_SCRIPT/reset-gen-lui-d1.lua"

tu_choi() {
    echo "TỪ CHỐI: $2" >&2
    exit "$1"
}

GHI=0
for doi_so in "$@"; do
    case "$doi_so" in
        --apply) GHI=1 ;;
        *) tu_choi 2 "đối số không nhận ra (chỉ có --apply)" ;;
    esac
done

# Tầng 1 — cờ CHO PHÉP, mặc định tắt: thiếu biến, gõ sai tên biến, giá trị khác "1" đều rơi về CHẶN.
[ "${QLTS_RESET_GEN_LUI_D1_ENABLED:-}" = "1" ] || tu_choi 3 "thiếu QLTS_RESET_GEN_LUI_D1_ENABLED=1"
# Tầng 2 — gõ ĐÚNG tên máy đích (chặn chạy nhầm máy).
MAY_NAY="$(hostname)" || tu_choi 4 "không đọc được tên máy"
if [ -z "${QLTS_RESET_GEN_LUI_D1_HOST:-}" ] || [ "${QLTS_RESET_GEN_LUI_D1_HOST}" != "$MAY_NAY" ]; then
    tu_choi 4 "QLTS_RESET_GEN_LUI_D1_HOST phải gõ đúng tên máy đích"
fi

[ -f "$TEP_LUA" ] || tu_choi 5 "thiếu tệp reset-gen-lui-d1.lua cạnh script"
if [ ! -f docker-compose.yml ] || [ ! -f .env.production ]; then
    tu_choi 5 "phải chạy trong thư mục triển khai (cần docker-compose.yml và .env.production)"
fi
LUA="$(cat "$TEP_LUA")" || tu_choi 5 "không đọc được reset-gen-lui-d1.lua"

CID="$(docker compose -f docker-compose.yml --env-file .env.production ps -q redis </dev/null)" \
    || tu_choi 6 "không tra được container redis"
if ! [[ "$CID" =~ ^[0-9a-f]{12,64}$ ]]; then
    tu_choi 6 "cần đúng MỘT container redis đang chạy"
fi

DS_KHOA="$(docker exec "$CID" redis-cli -n 1 --scan --pattern 'reset_gen:*' </dev/null)" \
    || tu_choi 7 "không quét được họ khoá thế hệ link đặt lại (chưa ghi gì)"

TONG=0
CHU=0
SO=0
VANG=0
DA_DOI=0
GIU=0
LOI=0

set -f
IFS_CU="$IFS"
IFS=$'\n'
for khoa in $DS_KHOA; do
    IFS="$IFS_CU"
    [ -n "$khoa" ] || continue
    TONG=$((TONG + 1))
    if [ "$GHI" = "1" ]; then
        if kq="$(docker exec "$CID" redis-cli -n 1 EVAL "$LUA" 1 "$khoa" "$DAU_SO" </dev/null)"; then
            case "$kq" in
                1) DA_DOI=$((DA_DOI + 1)) ;;
                0) GIU=$((GIU + 1)) ;;
                *) LOI=$((LOI + 1)) ;;
            esac
        else
            LOI=$((LOI + 1))
        fi
    else
        if gia_tri="$(docker exec "$CID" redis-cli -n 1 GET "$khoa" </dev/null)"; then
            if [ -z "$gia_tri" ]; then
                VANG=$((VANG + 1))
            elif [[ "$gia_tri" =~ ^[0-9]+$ ]]; then
                SO=$((SO + 1))
            else
                CHU=$((CHU + 1))
            fi
        else
            LOI=$((LOI + 1))
        fi
    fi
done
IFS="$IFS_CU"
set +f

if [ "$GHI" = "1" ]; then
    echo "ĐÃ GHI (--apply): TỔNG=$TONG ĐÃ_ĐỔI=$DA_DOI GIỮ_NGUYÊN=$GIU LỖI=$LOI"
else
    echo "CHẠY THỬ (chỉ đọc, không ghi): TỔNG=$TONG CHỮ=$CHU SỐ=$SO VẮNG=$VANG LỖI=$LOI"
fi

# Mã thoát phản ánh kết quả: còn khoá không đọc / không đổi được ⇒ ≠ 0.
[ "$LOI" -eq 0 ] || exit 1
exit 0
