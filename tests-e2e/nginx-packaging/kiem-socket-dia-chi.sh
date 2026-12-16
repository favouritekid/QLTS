#!/usr/bin/env bash
# =============================================================================
# QLTS — P-X: bộ giới hạn kết nối Socket.IO đếm theo ĐỊA CHỈ NÀO?
# =============================================================================
# Chạy trên ngăn E2E cô lập `qltsngx*` (xem README cùng thư mục, mục "Đo địa chỉ
# kết nối tức thời (P-X)"), do `.github/workflows/do-dia-chi-socket.yml` gọi.
# KHÔNG chạm production. Chạy từ GỐC mã nginx đã ghim: cần `scripts/nginx-verify.sh`.
#
# Câu hỏi đo
# ----------
# `check_rate_limit(client_ip)` (Backend_FastAPI/app/socket_manager.py) đếm theo
# `client_ip = environ["REMOTE_ADDR"]`. Hai khả năng:
#   * engineio ghim CỐ ĐỊNH 127.0.0.1 ⇒ mọi client chung MỘT khoá: client không tự
#     chọn được bộ đếm (nhưng cũng không có bộ đếm riêng từng người);
#   * engineio lấy `scope["client"]`, mà uvicorn đã đọc từ `X-Forwarded-For` ⇒ client
#     ngoài tự chọn được khoá đếm bằng một header.
# Cả hai đều là kết quả HỢP LỆ: `ket_luan=co_dinh` / `ket_luan=client_chon`.
#
# Thứ tự trong `connect` (socket_manager.py, đọc tại e7111d77) — vì sao lượt KHÔNG
# cookie vẫn được bộ giới hạn đếm:
#   :412-416  cổng `_socket_gate.ready_generation()` — từ chối khi worker degraded (không cần Redis)
#   :430      `check_rate_limit(client_ip)`          — bộ giới hạn; BỎ QUA hẳn khi APP_ENV=development (:137-139)
#   :439      từ chối "No token in cookie or auth"   — SAU bộ giới hạn
# Nên lượt không cookie tới được bộ giới hạn khi cổng đang mở. Cổng đóng (degraded)
# hoặc APP_ENV=development ⇒ 0 khoá ⇒ phép đo KHÔNG HỢP LỆ (rc 3), không phải kết quả.
#
# Cách dùng
# ---------
#   CHO_PHEP_DO_DIA_CHI_SOCKET=1 QLTS_ENV_FILE=<tệp env của ngăn> DC="<lệnh compose đầy đủ, có -p qltsngx…>" \
#     DOMAIN=<tên miền .local> HTTPS_PORT=<cổng> bash tests-e2e/nginx-packaging/kiem-socket-dia-chi.sh [measure|verify-stack]
#   (DOMAIN, HTTPS_PORT có thể truyền làm tham số thứ 2, thứ 3.)
#
#   measure       (mặc định) đo P-X1: xoá khoá đếm; ba lượt (không header; X-Forwarded-For giả;
#                 X-Real-IP giả); đếm. Mỗi lượt = bắt tay polling (GET) + gói "40" (POST) — gói 40
#                 vào handler `connect`, được đếm, rồi bị từ chối vì không có cookie.
#   verify-stack  chỉ chạy cổng "ngăn sống" (scripts/nginx-verify.sh), không đo gì.
#
# Mã thoát (CLAUDE.md §8: mã thoát phản ánh kết quả)
# --------------------------------------------------
#   0  phép đo HỢP LỆ: in ĐÚNG MỘT dòng `ket_luan=co_dinh` hoặc `ket_luan=client_chon`
#   1  cấu hình / cờ cho phép sai — chưa làm gì
#   2  phép đo KHÔNG HỢP LỆ (ngăn không qua nginx-verify.sh, bắt tay hỏng, Redis lỗi, tổng đếm lệch…)
#      — in `ly_do=…`, KHÔNG in `ket_luan`
#   3  KHÔNG HỢP LỆ: không có khoá `socket_rate_limit:*` nào sau các lượt (`ly_do=khong_co_khoa_gioi_han`)
#      — APP_ENV=development, cổng degraded, hoặc script LUA chưa nạp
#   4  `ket_luan=khong_khop`: phép đo hợp lệ nhưng số đo không khớp cột nào của bảng kỳ vọng
#
# Log công khai (kho PUBLIC): CHỈ in số, 0/1 và mã lý do. Không in tệp env, không đổ
# `docker logs`, không in địa chỉ mạng Docker (đầu ra của nginx-verify.sh bị thu vào tệp
# tạm, chỉ in số phép kiểm đạt/hỏng). Địa chỉ giả dùng dải tài liệu RFC 5737.
# =============================================================================
set -euo pipefail

# Địa chỉ giả (RFC 5737). Tên khoá `co_198_51_100_7` / `co_203_0_113_77` bên dưới gắn với hai giá trị này.
readonly XFF_FAKE="198.51.100.7"
readonly REAL_IP_FAKE="203.0.113.77"
readonly EXPECTED_ROUNDS=3

TMP_DIR=""
CLEAN_KEYS=0
BAD_ROUNDS=0

# --- thoát có mã lý do --------------------------------------------------------
usage_error() {
    echo "ly_do=cau_hinh_sai"
    echo "# CẤU HÌNH SAI: $1"
    exit 1
}

# invalid <rc> <mã lý do> <chữ>
invalid() {
    echo "ly_do=$2"
    echo "# KHÔNG HỢP LỆ: $3"
    exit "$1"
}

cleanup() {
    # Sau mỗi ca: xoá khoá đếm (§3.10 "Sau mỗi ca: don"). Không để lỗi dọn che mã thoát thật.
    if [ "$CLEAN_KEYS" = "1" ]; then
        clear_counters >/dev/null 2>&1 || true
    fi
    if [ -n "$TMP_DIR" ]; then
        rm -rf "${TMP_DIR:?}"
    fi
}
trap cleanup EXIT

# --- tham số + hai lớp chặn (CLAUDE.md §8: công cụ có thể phá hoại phải fail-closed) ------
MODE="${1:-measure}"
DOMAIN="${2:-${DOMAIN:-}}"
HTTPS_PORT="${3:-${HTTPS_PORT:-}}"
DC_STR="${DC:-}"

[ "$MODE" = "measure" ] || [ "$MODE" = "verify-stack" ] || usage_error "chế độ phải là measure hoặc verify-stack"

# Lớp 1: cờ mang nghĩa CHO PHÉP, mặc định tắt (thiếu / gõ sai ⇒ chặn).
[ "${CHO_PHEP_DO_DIA_CHI_SOCKET:-0}" = "1" ] || usage_error "thiếu cờ CHO_PHEP_DO_DIA_CHI_SOCKET=1 (script xoá khoá giới hạn trong Redis của stack đích)"

# Lớp 2: chỉ ngăn cô lập — tên miền .local và project Compose `qltsngx*`.
domain_re='^[a-z0-9-]+(\.[a-z0-9-]+)*\.local$'
port_re='^[0-9]{2,5}$'
[[ "$DOMAIN" =~ $domain_re ]] || usage_error "DOMAIN phải là tên miền .local của ngăn thử (không có giá trị mặc định)"
[[ "$HTTPS_PORT" =~ $port_re ]] || usage_error "HTTPS_PORT phải là số cổng (không có giá trị mặc định)"
[ -n "$DC_STR" ] || usage_error "thiếu DC (lệnh compose đầy đủ của ngăn)"
[[ " $DC_STR " == *" -p qltsngx"* ]] || usage_error "DC phải trỏ project Compose có tên bắt đầu bằng qltsngx (chỉ ngăn cô lập)"
[ -n "${QLTS_ENV_FILE:-}" ] || usage_error "thiếu QLTS_ENV_FILE (Compose cần nó để đọc dịch vụ)"

for tool in curl sed awk docker mktemp; do
    command -v "$tool" >/dev/null 2>&1 || usage_error "thiếu công cụ: $tool"
done

read -r -a DC_ARR <<< "$DC_STR"
TMP_DIR=$(mktemp -d)

RESOLVE="$DOMAIN:$HTTPS_PORT:127.0.0.1"
URL="https://$DOMAIN:$HTTPS_PORT/socket.io/?EIO=4&transport=polling"

# --- Redis (DB 1 = cache + socketio, docker-compose.yml: REDIS_URL …/1) ---------------------
rcli() {
    "${DC_ARR[@]}" exec -T redis redis-cli -n 1 "$@" </dev/null
}

# redis_int <đối số redis-cli…> → số nguyên (rỗng = 0, vd. GET khoá chưa có) hoặc ERR
redis_int() {
    local v
    v=$(rcli "$@") || { printf 'ERR'; return 0; }
    if [ -z "$v" ]; then
        printf '0'
    elif [[ "$v" =~ ^[0-9]+$ ]]; then
        printf '%s' "$v"
    else
        printf 'ERR'
    fi
}

# Số khoá `socket_rate_limit:*` (hoặc ERR). Chỉ ĐẾM, không in tên khoá (tên khoá có thể là địa chỉ mạng).
count_keys() {
    local keys
    keys=$(rcli --scan --pattern 'socket_rate_limit:*') || { printf 'ERR'; return 0; }
    printf '%s\n' "$keys" | awk 'NF { n++ } END { print n + 0 }'
}

# Tổng giá trị mọi khoá `socket_rate_limit:*` = số lần bộ giới hạn được gọi (hoặc ERR).
sum_counters() {
    local keys k v total=0
    keys=$(rcli --scan --pattern 'socket_rate_limit:*') || { printf 'ERR'; return 0; }
    while IFS= read -r k; do
        [ -n "$k" ] || continue
        v=$(redis_int GET "$k")
        [ "$v" != "ERR" ] || { printf 'ERR'; return 0; }
        total=$((total + v))
    done <<< "$keys"
    printf '%s' "$total"
}

# = hàm `don` của §3.10: xoá mọi khoá đếm.
clear_counters() {
    local keys k
    keys=$(rcli --scan --pattern 'socket_rate_limit:*') || return 1
    while IFS= read -r k; do
        [ -n "$k" ] || continue
        rcli DEL "$k" >/dev/null || return 1
    done <<< "$keys"
}

# count_prefix <tệp> <tiền tố> — số dòng bắt đầu bằng đúng chuỗi ấy (so chuỗi, không regex).
count_prefix() {
    awk -v p="$2" 'index($0, p) == 1 { n++ } END { print n + 0 }' "$1"
}

# --- (c) ngăn qua nginx-verify.sh -----------------------------------------------------------
# Đầu ra của nginx-verify.sh có địa chỉ IP của container trên mạng Docker ⇒ thu vào tệp tạm,
# chỉ in SỐ phép kiểm đạt / hỏng và (khi hỏng) tên các phép kiểm hỏng — dòng `  ✗ <tên> → <mã>`
# không mang địa chỉ; dòng log đầu dò (có địa chỉ) bắt đầu bằng khoảng trắng khác nên không in.
verify_stack() {
    local ct n_ct out rc=0 ok bad
    [ -f scripts/nginx-verify.sh ] || invalid 2 ngan_khong_dat_nginx_verify "không thấy scripts/nginx-verify.sh — chạy từ gốc mã nginx đã ghim"
    ct=$("${DC_ARR[@]}" ps -q nginx) || invalid 2 ngan_khong_dat_nginx_verify "compose ps -q nginx lỗi"
    n_ct=$(printf '%s\n' "$ct" | awk 'NF { n++ } END { print n + 0 }')
    [ "$n_ct" = "1" ] || invalid 2 ngan_khong_dat_nginx_verify "không xác định được đúng MỘT container nginx (thấy $n_ct)"
    out="$TMP_DIR/nginx-verify.txt"
    NGINX_PROBE_STRICT_TLS=0 bash scripts/nginx-verify.sh "$ct" "$DOMAIN" >"$out" 2>&1 || rc=$?
    ok=$(count_prefix "$out" "  ✓")
    bad=$(count_prefix "$out" "  ✗")
    echo "nginx_verify_rc=$rc"
    echo "nginx_verify_dat=$ok"
    echo "nginx_verify_hong=$bad"
    if [ "$rc" -ne 0 ]; then
        awk 'index($0, "  ✗") == 1' "$out"
        invalid 2 ngan_khong_dat_nginx_verify "ngăn không qua scripts/nginx-verify.sh — đo trên ngăn hỏng không có nghĩa"
    fi
}

# --- một lượt đo ---------------------------------------------------------------------------
# = hàm `mot_luot` của §3.10. one_round <số thứ tự> [đối số curl phụ…]; các `-H` đi vào CẢ HAI request.
one_round() {
    local idx="$1" sid code
    shift
    sid=$(curl -sk --max-time 15 --resolve "$RESOLVE" "$@" "$URL" \
        | sed -n 's/^0{"sid":"\([^"]*\)".*/\1/p') || sid=""
    if ! [[ "$sid" =~ ^[A-Za-z0-9_-]+$ ]]; then
        echo "luot${idx}_bat_tay_ok=0"
        BAD_ROUNDS=$((BAD_ROUNDS + 1))
        return 0
    fi
    echo "luot${idx}_bat_tay_ok=1"
    code=$(curl -sk --max-time 15 --resolve "$RESOLVE" "$@" \
        -H 'Content-Type: text/plain;charset=UTF-8' \
        -X POST --data '40' -o /dev/null -w '%{http_code}' "$URL&sid=$sid") || code="000"
    echo "luot${idx}_post_40=$code"
    if [ "$code" != "200" ]; then
        BAD_ROUNDS=$((BAD_ROUNDS + 1))
    fi
    return 0
}

# count_backend_log <chuỗi> — số dòng log của dịch vụ backend chứa chuỗi (hoặc ERR). CHỈ in số.
count_backend_log() {
    local out
    out=$("${DC_ARR[@]}" logs --no-color backend 2>&1) || { printf 'ERR'; return 0; }
    printf '%s\n' "$out" | awk -v p="$1" 'index($0, p) > 0 { n++ } END { print n + 0 }'
}

# =============================================================================
# Chạy
# =============================================================================
echo "# P-X: chế độ=$MODE tên miền=$DOMAIN cổng=$HTTPS_PORT"

verify_stack
if [ "$MODE" = "verify-stack" ]; then
    echo "ngan_dat=1"
    exit 0
fi

# Từ đây thoát là xoá khoá đếm.
CLEAN_KEYS=1
clear_counters || invalid 2 redis_loi "không xoá được khoá đếm cũ trong Redis"
PRE_KEYS=$(count_keys)
[ "$PRE_KEYS" = "0" ] || invalid 2 khoa_cu_con_lai "còn khoá đếm trước khi đo (so_khoa_truoc=$PRE_KEYS) — phép đếm sẽ lẫn"

one_round 1
one_round 2 -H "X-Forwarded-For: $XFF_FAKE"
one_round 3 -H "X-Real-IP: $REAL_IP_FAKE"

# Gói "40" chạy handler `connect` ở tác vụ nền (python-engineio chạy handler async không chờ), nên POST có thể
# trả về TRƯỚC khi bộ giới hạn ghi xong. Đợi (tối đa ~10 giây) tới khi tổng đếm đủ số lượt rồi mới đọc số đo.
# Hết hạn mà chưa đủ thì không báo gì ở đây: các phép kiểm hợp lệ bên dưới (so_khoa >= 1, tong_dem == số lượt)
# mới là nơi quyết định, nên đợi thiếu chỉ làm phép đo bị từ chối chứ không làm nó sai.
wait_for_counters() {
    local total
    for _ in $(seq 1 20); do
        total=$(sum_counters)
        if [ "$total" != "ERR" ] && [ "$total" -ge "$EXPECTED_ROUNDS" ]; then
            return 0
        fi
        sleep 0.5
    done
    return 0
}
wait_for_counters

# = hàm `dem` của §3.10, thêm tổng đếm (đối chứng dương cho cả hai cột).
N_KEYS=$(count_keys)
TOTAL=$(sum_counters)
HAS_127=$(redis_int EXISTS "socket_rate_limit:127.0.0.1")
HAS_198=$(redis_int EXISTS "socket_rate_limit:198.51.100.7")
HAS_203=$(redis_int EXISTS "socket_rate_limit:203.0.113.77")
HAS_UNTRUSTED=$(redis_int EXISTS "socket_rate_limit:untrusted-proxy")
GET_127=$(redis_int GET "socket_rate_limit:127.0.0.1")

echo "so_khoa=$N_KEYS"
echo "co_127_0_0_1=$HAS_127"
echo "co_198_51_100_7=$HAS_198"
echo "co_203_0_113_77=$HAS_203"
echo "co_untrusted_proxy=$HAS_UNTRUSTED"
echo "dem_127_0_0_1=$GET_127"
echo "tong_dem=$TOTAL"

for name in N_KEYS TOTAL HAS_127 HAS_198 HAS_203 HAS_UNTRUSTED GET_127; do
    [ "${!name}" != "ERR" ] || invalid 2 redis_loi "không đọc được số đo $name từ Redis"
done

# (a) mọi lượt bắt tay + gói 40 phải xong (bat_tay_ok=1, POST 200).
[ "$BAD_ROUNDS" -eq 0 ] || invalid 2 bat_tay_hong "$BAD_ROUNDS/$EXPECTED_ROUNDS lượt bắt tay hoặc POST gói 40 hỏng"

# (b) phải có ít nhất một khoá giới hạn — bắt ca bộ giới hạn bị bỏ qua (APP_ENV=development) hoặc không tới được.
if [ "$N_KEYS" -lt 1 ]; then
    echo "nhat_ky_backend_cong_degraded=$(count_backend_log 'realtime enforcement degraded')"
    echo "nhat_ky_backend_limiter_bo_qua_redis=$(count_backend_log 'Rate limiter skipped')"
    # Nhánh APP_ENV=development chỉ ghi mức DEBUG (socket_manager.py:138) nên log không chứng minh được nó;
    # nó được phát hiện bằng chính điều kiện này (0 khoá) + bước đo APP_ENV trong container ở workflow.
    invalid 3 khong_co_khoa_gioi_han "không có khoá giới hạn nào sau $EXPECTED_ROUNDS lượt (APP_ENV=development, cổng degraded, hoặc script LUA chưa nạp) — phép đo không có nghĩa"
fi

# Đối chứng dương: mỗi lượt gọi bộ giới hạn đúng MỘT lần ⇒ tổng đếm = số lượt.
[ "$TOTAL" -eq "$EXPECTED_ROUNDS" ] || invalid 2 tong_dem_khac_so_luot "tổng đếm $TOTAL khác số lượt $EXPECTED_ROUNDS — không đọc được số đo"

# --- kết luận theo bảng kỳ vọng §3.10 (P-X1) ---------------------------------------------------
# Cột "cố định": so_khoa=1, co_127_0_0_1=1, ba khoá kia 0, GET socket_rate_limit:127.0.0.1 = 3.
if [ "$N_KEYS" -eq 1 ] && [ "$HAS_127" -eq 1 ] && [ "$HAS_198" -eq 0 ] && [ "$HAS_203" -eq 0 ] \
    && [ "$HAS_UNTRUSTED" -eq 0 ] && [ "$GET_127" -eq "$EXPECTED_ROUNDS" ]; then
    echo "ket_luan=co_dinh"
    exit 0
fi
# Cột "client chọn": co_198_51_100_7=1 và so_khoa=2 (X-Real-IP không được backend cũ đọc, khoá untrusted-proxy chưa tồn tại).
if [ "$HAS_198" -eq 1 ] && [ "$N_KEYS" -eq 2 ] && [ "$HAS_203" -eq 0 ] && [ "$HAS_UNTRUSTED" -eq 0 ]; then
    echo "ket_luan=client_chon"
    exit 0
fi
echo "ket_luan=khong_khop"
echo "# Số đo hợp lệ nhưng không khớp cột nào của bảng kỳ vọng — KHÔNG đoán; đọc các dòng số ở trên."
exit 4
