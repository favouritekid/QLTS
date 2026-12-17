#!/usr/bin/env bash
# =============================================================================
# QLTS — P-X: bộ giới hạn kết nối Socket.IO đếm theo ĐỊA CHỈ NÀO?
# =============================================================================
# Chạy trên ngăn E2E cô lập `qltsngx*` (xem README cùng thư mục, mục "Đo địa chỉ
# kết nối tức thời (P-X)"), do `.github/workflows/do-dia-chi-socket.yml` gọi.
# KHÔNG chạm production. Chạy từ GỐC mã nginx đã ghim: cần `scripts/nginx-verify.sh`.
#
# Câu hỏi đo (bảng §3.10 sửa vòng 2 kế hoạch S-SD + S-IP; ca chọn bằng PX_CASE)
# ----------------------------------------------------------------------------
#   px1  backend + nginx của e7111d77 (trước gói). `check_rate_limit` đếm theo REMOTE_ADDR:
#        engineio ghim CỐ ĐỊNH 127.0.0.1 (`ket_luan=co_dinh`) hay lấy `scope["client"]` mà uvicorn
#        đọc từ X-Forwarded-For (`ket_luan=client_chon`). Cả hai đều là kết quả HỢP LỆ.
#   px2  backend MỚI + nginx MỚI, cùng khoá: ba lượt từ runner + MỘT lượt từ container trong mạng
#        ngăn ⇒ hai khoá theo địa chỉ nginx đo (1 và 3 lượt), không khoá giả / cố định / chung.
#   px3  backend MỚI + nginx của e7111d77 (không gửi khoá) ⇒ mọi lượt vào bộ đếm chung.
#   px4  backend khoá K1, nginx khoá K2 ≠ K1; client TỰ gửi K1 + X-Real-IP giả ⇒ nginx ghi đè
#        khoá ⇒ bộ đếm chung, KHÔNG có khoá theo địa chỉ giả.
#   px5  nginx MỚI với khoá rỗng rồi khoá `abc123` (sai luật) ⇒ container thoát 1, log nêu tên
#        biến, giá trị KHÔNG xuất hiện trong log.
#   Đạt: px1 in `ket_luan=co_dinh|client_chon`; px2…px5 in `ket_luan=dat`.
#
# Thứ tự trong `connect` — vì sao lượt KHÔNG cookie vẫn được bộ giới hạn đếm: cổng E2
# (`_socket_gate.ready_generation()`, không cần Redis) → `check_rate_limit(…)` (BỎ QUA hẳn khi
# APP_ENV=development) → từ chối "No token in cookie or auth" SAU bộ giới hạn. Cổng đóng
# (degraded) hoặc APP_ENV=development ⇒ 0 khoá ⇒ phép đo KHÔNG HỢP LỆ (rc 3), không phải kết quả.
#
# Cách dùng
# ---------
#   CHO_PHEP_DO_DIA_CHI_SOCKET=1 PX_CASE=px<N> QLTS_ENV_FILE=<tệp env backend của ngăn> \
#     DC="<lệnh compose đầy đủ, có -p qltsngx…>" DOMAIN=<tên miền .local> HTTPS_PORT=<cổng> \
#     bash tests-e2e/nginx-packaging/kiem-socket-dia-chi.sh [measure|verify-stack|env-key|reject-key]
#   (DOMAIN, HTTPS_PORT có thể truyền làm tham số thứ 2, thứ 3.)
#
#   measure       (mặc định; px1…px4) xoá khoá đếm; các lượt của ca; đếm. Mỗi lượt = bắt tay
#                 polling (GET) + gói "40" (POST) — gói 40 vào handler `connect`, được đếm, rồi bị
#                 từ chối vì không có cookie.
#   verify-stack  chỉ chạy cổng "ngăn sống" (scripts/nginx-verify.sh), không đo gì.
#   env-key       (chạy từ gốc mã nginx đã ghim, SAU khi workflow ghi tệp env) — khoá nginx–máy chủ
#                 THỬ: px1 kiểm tệp env KHÔNG có khoá; px2/px3/px5 thêm MỘT khoá sinh tại chỗ;
#                 px4 thêm K2 vào tệp `--env-file` và tạo tệp env backend chỉ khác đúng dòng khoá (K1).
#                 Chỉ in SỐ; khoá thử KHÔNG BAO GIỜ được in, kể cả độ dài.
#   reject-key    (px5) `compose run --rm --no-deps nginx` với khoá rỗng rồi `abc123` (đè qua môi
#                 trường shell — Compose ưu tiên nó hơn `--env-file`) ⇒ phải thoát 1.
#
# Mã thoát (CLAUDE.md §8: mã thoát phản ánh kết quả)
# --------------------------------------------------
#   0  phép đo HỢP LỆ và ĐẠT kỳ vọng của ca (in ĐÚNG MỘT dòng `ket_luan=…`); env-key / verify-stack xong
#   1  cấu hình / cờ cho phép sai — chưa làm gì
#   2  phép đo KHÔNG HỢP LỆ (ngăn không qua nginx-verify.sh, bắt tay hỏng, Redis lỗi, tổng đếm lệch…)
#      — in `ly_do=…`, KHÔNG in `ket_luan`
#   3  KHÔNG HỢP LỆ: không có khoá `socket_rate_limit:*` nào sau các lượt (`ly_do=khong_co_khoa_gioi_han`)
#      — APP_ENV=development, cổng degraded, hoặc script LUA chưa nạp
#   4  `ket_luan=khong_khop`: phép đo hợp lệ nhưng số đo không khớp kỳ vọng của ca
#
# Log công khai (kho PUBLIC): CHỈ in số, 0/1 và mã lý do. Không in tệp env, không đổ
# `docker logs`, không in địa chỉ mạng Docker (đầu ra của nginx-verify.sh bị thu vào tệp
# tạm, chỉ in số phép kiểm đạt/hỏng), không in khoá thử hay độ dài của nó. Địa chỉ giả dùng
# dải tài liệu RFC 5737.
# =============================================================================
set -euo pipefail

# Địa chỉ giả (RFC 5737). Tên khoá `co_198_51_100_7` / `co_203_0_113_77` bên dưới gắn với hai giá trị này.
readonly XFF_FAKE="198.51.100.7"
readonly REAL_IP_FAKE="203.0.113.77"
# Tên biến khoá nginx–máy chủ (một tên cho backend lẫn nginx — Backend_FastAPI/app/config.py).
readonly KEY_NAME="SOCKET_PROXY_KEY"
# Giá trị SAI LUẬT có chủ ý của px5 (chỉ hex thường nhưng quá ngắn) — được phép xuất hiện ở đây, KHÔNG được
# xuất hiện trong log container.
readonly BAD_SHORT_KEY="abc123"
readonly ENV_DIR="tests-e2e/nginx-packaging"
readonly MAIN_ENV="$ENV_DIR/nginx-test.env"
readonly BE_ENV="$ENV_DIR/nginx-test-be.env"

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
CASE="${PX_CASE:-}"

case "$MODE" in
    measure | verify-stack | env-key | reject-key) ;;
    *) usage_error "chế độ phải là measure, verify-stack, env-key hoặc reject-key" ;;
esac

# Lớp 1: cờ mang nghĩa CHO PHÉP, mặc định tắt (thiếu / gõ sai ⇒ chặn).
[ "${CHO_PHEP_DO_DIA_CHI_SOCKET:-0}" = "1" ] || usage_error "thiếu cờ CHO_PHEP_DO_DIA_CHI_SOCKET=1 (script xoá khoá giới hạn trong Redis của stack đích)"

# Ca: không mặc định (thiếu / gõ sai ⇒ chặn).
case "$CASE" in
    px1 | px2 | px3 | px4 | px5) ;;
    *) usage_error "PX_CASE phải là px1…px5 (không có giá trị mặc định)" ;;
esac
case "$MODE:$CASE" in
    measure:px5) usage_error "px5 dùng chế độ reject-key, không phải measure" ;;
    reject-key:px1 | reject-key:px2 | reject-key:px3 | reject-key:px4) usage_error "reject-key chỉ dành cho px5" ;;
esac

for tool in awk sed sort comm mktemp; do
    command -v "$tool" >/dev/null 2>&1 || usage_error "thiếu công cụ: $tool"
done
TMP_DIR=$(mktemp -d)

# =============================================================================
# env-key — khoá THỬ vào tệp env của ngăn (không Docker, không Redis)
# =============================================================================
# count_key_lines <tệp> — số dòng khai khoá.
count_key_lines() {
    awk -F= -v n="$KEY_NAME" '$1 == n { c++ } END { print c + 0 }' "$1"
}
# key_format_ok <tệp> — 1 nếu có ĐÚNG MỘT dòng khoá và giá trị là ≥ 64 ký tự hex thường (luật của guard nginx
# + validator backend), ngược lại 0. Không in giá trị.
key_format_ok() {
    awk -F= -v n="$KEY_NAME" '
        $1 == n { c++; v = substr($0, length(n) + 2); ok = (v ~ /^[0-9a-f]+$/ && length(v) >= 64) }
        END { print ((c == 1 && ok) ? 1 : 0) }' "$1"
}
# keys_differ <tệp 1> <tệp 2> — 1 nếu cả hai tệp đều có ĐÚNG MỘT dòng khoá và hai giá trị KHÁC nhau, ngược lại 0.
# Không in giá trị.
keys_differ() {
    awk -F= -v n="$KEY_NAME" '
        FNR == 1 { f++ }
        $1 == n { c[f]++; v[f] = substr($0, length(n) + 2) }
        END { print ((c[1] == 1 && c[2] == 1 && v[1] != v[2]) ? 1 : 0) }' "$1" "$2"
}
# count_exact_line <tệp> <dòng> — số dòng BẰNG ĐÚNG chuỗi ấy (so chuỗi, không regex).
count_exact_line() {
    awk -v p="$2" '$0 == p { c++ } END { print c + 0 }' "$1"
}
# gen_key — một khoá thử 64 hex (CSPRNG của openssl). Chỉ dùng trong thay thế lệnh gán vào biến; không in.
# Hỏng ⇒ rc 1 và KHÔNG in gì (người gọi dừng bằng `|| usage_error`): một thông điệp lỗi in ra đây sẽ bị thay thế
# lệnh nuốt làm "giá trị khoá".
gen_key() {
    local k
    k=$(openssl rand -hex 32 2>/dev/null) || return 1
    [[ "$k" =~ ^[0-9a-f]{64}$ ]] || return 1
    printf '%s' "$k"
}

env_key() {
    command -v openssl >/dev/null 2>&1 || usage_error "thiếu công cụ: openssl"
    [ -s "$MAIN_ENV" ] || usage_error "không thấy $MAIN_ENV — chạy từ gốc mã nginx đã ghim, SAU bước ghi tệp env"
    umask 077
    local n_before want_env_line k k1 k2
    n_before=$(count_key_lines "$MAIN_ENV")
    echo "khoa_proxy_dong_truoc=$n_before"
    [ "$n_before" = "0" ] || usage_error "tệp env đã có dòng khoá trước bước env-key"

    if [ "$CASE" = "px1" ]; then
        # Mã ghim của P-X1 chưa biết biến này; đặt nó là đo một thứ khác.
        [ "$(count_exact_line "$MAIN_ENV" "QLTS_ENV_FILE=$MAIN_ENV")" = "1" ] || usage_error "px1: QLTS_ENV_FILE phải trỏ chính $MAIN_ENV"
        echo "khoa_proxy_dong=0"
        return 0
    fi

    if [ "$CASE" != "px4" ]; then
        [ "$(count_exact_line "$MAIN_ENV" "QLTS_ENV_FILE=$MAIN_ENV")" = "1" ] || usage_error "$CASE: QLTS_ENV_FILE phải trỏ chính $MAIN_ENV"
        k=$(gen_key) || usage_error "không sinh được khoá thử (openssl rand)"
        printf '%s=%s\n' "$KEY_NAME" "$k" >> "$MAIN_ENV"
        unset k
        echo "khoa_proxy_dong=$(count_key_lines "$MAIN_ENV")"
        echo "khoa_proxy_dinh_dang_dung=$(key_format_ok "$MAIN_ENV")"
        [ "$(key_format_ok "$MAIN_ENV")" = "1" ] || usage_error "khoá thử không đúng luật sau khi ghi"
        return 0
    fi

    # px4: tệp `--env-file` (nội suy compose ⇒ khoá của nginx) mang K2 và QLTS_ENV_FILE trỏ tệp thứ hai;
    # tệp thứ hai (env_file của backend) chỉ khác đúng dòng khoá: K1.
    want_env_line="QLTS_ENV_FILE=$BE_ENV"
    [ "$(count_exact_line "$MAIN_ENV" "$want_env_line")" = "1" ] || usage_error "px4: QLTS_ENV_FILE của tệp --env-file phải trỏ $BE_ENV"
    k2=$(gen_key) || usage_error "không sinh được khoá thử (openssl rand)"
    k1=$(gen_key) || usage_error "không sinh được khoá thử (openssl rand)"
    if [ "$k1" = "$k2" ]; then
        usage_error "hai khoá thử trùng nhau (không thể xảy ra với CSPRNG — dừng)"
    fi
    echo "khoa_khac_nhau=1"
    printf '%s=%s\n' "$KEY_NAME" "$k2" >> "$MAIN_ENV"
    # Khoá K1 đi qua MÔI TRƯỜNG của awk, không qua tham số dòng lệnh.
    K1_VALUE="$k1" awk -F= -v n="$KEY_NAME" '$1 == n { print n "=" ENVIRON["K1_VALUE"]; next } { print }' \
        "$MAIN_ENV" > "$BE_ENV"
    unset k1 k2
    local s1="$TMP_DIR/env-main.sorted" s2="$TMP_DIR/env-be.sorted" n_diff
    LC_ALL=C sort "$MAIN_ENV" > "$s1"
    LC_ALL=C sort "$BE_ENV" > "$s2"
    n_diff=$(LC_ALL=C comm -3 "$s1" "$s2" | awk 'END { print NR }')
    rm -f "$s1" "$s2"
    echo "env_dong_khac=$n_diff"
    echo "khoa_hai_tep_khac_nhau=$(keys_differ "$MAIN_ENV" "$BE_ENV")"
    [ "$(keys_differ "$MAIN_ENV" "$BE_ENV")" = "1" ] || usage_error "hai tệp env phải mang hai khoá KHÁC nhau"
    echo "khoa_proxy_dinh_dang_dung_nginx=$(key_format_ok "$MAIN_ENV")"
    echo "khoa_proxy_dinh_dang_dung_backend=$(key_format_ok "$BE_ENV")"
    [ "$n_diff" = "2" ] || usage_error "hai tệp env phải khác ĐÚNG một dòng (mỗi bên một)"
    [ "$(key_format_ok "$MAIN_ENV")" = "1" ] && [ "$(key_format_ok "$BE_ENV")" = "1" ] || usage_error "khoá thử không đúng luật sau khi ghi"
    [ "$(count_exact_line "$BE_ENV" "$want_env_line")" = "1" ] || usage_error "px4: tệp env backend phải mang cùng dòng QLTS_ENV_FILE"
}

if [ "$MODE" = "env-key" ]; then
    echo "# P-X: chế độ=env-key ca=$CASE"
    env_key
    exit 0
fi

# Lớp 2: chỉ ngăn cô lập — tên miền .local và project Compose `qltsngx*`.
domain_re='^[a-z0-9-]+(\.[a-z0-9-]+)*\.local$'
port_re='^[0-9]{2,5}$'
[[ "$DOMAIN" =~ $domain_re ]] || usage_error "DOMAIN phải là tên miền .local của ngăn thử (không có giá trị mặc định)"
[[ "$HTTPS_PORT" =~ $port_re ]] || usage_error "HTTPS_PORT phải là số cổng (không có giá trị mặc định)"
[ -n "$DC_STR" ] || usage_error "thiếu DC (lệnh compose đầy đủ của ngăn)"
[[ " $DC_STR " == *" -p qltsngx"* ]] || usage_error "DC phải trỏ project Compose có tên bắt đầu bằng qltsngx (chỉ ngăn cô lập)"
[ -n "${QLTS_ENV_FILE:-}" ] || usage_error "thiếu QLTS_ENV_FILE (Compose cần nó để đọc dịch vụ)"
[ -f "$QLTS_ENV_FILE" ] || usage_error "QLTS_ENV_FILE không trỏ tới tệp có thật"
if [ "$CASE" = "px4" ]; then
    # Backend phải đọc tệp env RIÊNG (khoá K1), không phải tệp `--env-file` của nginx (K2). Ở đối chứng âm, đó là
    # bản sao chỉ khác dòng APP_ENV — vẫn mang K1.
    [ "$QLTS_ENV_FILE" != "$MAIN_ENV" ] || usage_error "px4: QLTS_ENV_FILE phải là tệp env backend (khoá K1), không phải $MAIN_ENV"
fi

for tool in curl docker timeout; do
    command -v "$tool" >/dev/null 2>&1 || usage_error "thiếu công cụ: $tool"
done

read -r -a DC_ARR <<< "$DC_STR"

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

# Giá trị đếm của từng khoá `socket_rate_limit:*`, mỗi dòng một số (hoặc một dòng ERR). Không in tên khoá.
counter_values() {
    local keys k v
    keys=$(rcli --scan --pattern 'socket_rate_limit:*') || { echo ERR; return 0; }
    while IFS= read -r k; do
        [ -n "$k" ] || continue
        v=$(redis_int GET "$k")
        echo "$v"
    done <<< "$keys"
}

# Tổng giá trị mọi khoá `socket_rate_limit:*` = số lần bộ giới hạn được gọi (hoặc ERR).
sum_counters() {
    local vals
    vals=$(counter_values)
    if printf '%s\n' "$vals" | awk '$0 == "ERR" { e = 1 } END { exit e ? 0 : 1 }'; then
        printf 'ERR'
        return 0
    fi
    printf '%s\n' "$vals" | awk 'NF { t += $1 } END { printf "%d", t + 0 }'
}

# Các giá trị đếm, tăng dần, nối bằng dấu phẩy (vd. "1,3") — dấu vân tay KHÔNG mang tên khoá (hoặc ERR).
sorted_counts() {
    local vals
    vals=$(counter_values)
    if printf '%s\n' "$vals" | awk '$0 == "ERR" { e = 1 } END { exit e ? 0 : 1 }'; then
        printf 'ERR'
        return 0
    fi
    printf '%s\n' "$vals" | awk 'NF' | LC_ALL=C sort -n | awk 'BEGIN { s = "" } { s = (s == "" ? $1 : s "," $1) } END { printf "%s", s }'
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
# count_substr <tệp> <chuỗi> — số dòng CHỨA chuỗi ấy (so chuỗi, không regex). Không in dòng.
count_substr() {
    awk -v p="$2" 'index($0, p) > 0 { n++ } END { print n + 0 }' "$1"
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

# --- một lượt đo từ runner -----------------------------------------------------------------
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

# --- một lượt đo TỪ CONTAINER trong mạng ngăn (px2: nguồn địa chỉ thứ hai) ---------------------
# Chạy bằng đúng ảnh của container nginx đang đo (có curl, có sẵn) trên mạng của nó — như
# scripts/nginx-verify.sh. Mạng, IP, ảnh đọc vào biến, KHÔNG in. Thân lượt đi qua stdin (heredoc
# có nháy ⇒ không mở rộng ở phía runner), chỉ in hai dòng số.
in_network_round() {
    local idx="$1" ct nets net ip img out ok code
    ct=$("${DC_ARR[@]}" ps -q nginx) || ct=""
    nets=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' "$ct" 2>/dev/null) || nets=""
    net="${nets%%$'\n'*}"
    ip=""
    img=""
    if [ -n "$ct" ] && [ -n "$net" ]; then
        ip=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$net\").IPAddress}}" "$ct" 2>/dev/null) || ip=""
        img=$(docker inspect -f '{{.Image}}' "$ct" 2>/dev/null) || img=""
    fi
    if [ -z "$ip" ] || [ -z "$img" ]; then
        echo "luot${idx}_bat_tay_ok=0"
        BAD_ROUNDS=$((BAD_ROUNDS + 1))
        return 0
    fi
    out=$(docker run --rm -i --network "$net" -e D="$DOMAIN" -e IP="$ip" --entrypoint sh "$img" -s 2>/dev/null <<'EOS'
set -u
U="https://$D/socket.io/?EIO=4&transport=polling"
sid=$(curl -sk --max-time 15 --resolve "$D:443:$IP" "$U" | sed -n 's/^0{"sid":"\([^"]*\)".*/\1/p')
case "$sid" in
    "" | *[!A-Za-z0-9_-]*) echo "bat_tay_ok=0"; exit 0 ;;
esac
echo "bat_tay_ok=1"
code=$(curl -sk --max-time 15 --resolve "$D:443:$IP" -H 'Content-Type: text/plain;charset=UTF-8' -X POST --data '40' -o /dev/null -w '%{http_code}' "$U&sid=$sid") || code=000
echo "post_40=$code"
EOS
    ) || out=""
    ok=$(printf '%s\n' "$out" | sed -n 's/^bat_tay_ok=\([01]\)$/\1/p')
    code=$(printf '%s\n' "$out" | sed -n 's/^post_40=\([0-9][0-9][0-9]\)$/\1/p')
    [ -n "$ok" ] || ok=0
    echo "luot${idx}_bat_tay_ok=$ok"
    if [ "$ok" != "1" ]; then
        BAD_ROUNDS=$((BAD_ROUNDS + 1))
        return 0
    fi
    [ -n "$code" ] || code="000"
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

# count_value_in_service_logs <dịch vụ> <tệp env> — số dòng log của dịch vụ chứa giá trị khoá ghi trong tệp env
# (hoặc ERR). Giá trị đọc vào MÔI TRƯỜNG của awk, không qua tham số, không in.
count_value_in_service_logs() {
    local logs_file="$TMP_DIR/logs-$1.txt" v
    "${DC_ARR[@]}" logs --no-color "$1" > "$logs_file" 2>&1 || { printf 'ERR'; return 0; }
    v=$(awk -F= -v n="$KEY_NAME" '$1 == n { print substr($0, length(n) + 2) }' "$2")
    [ -n "$v" ] || { printf 'ERR'; return 0; }
    KEY_VALUE="$v" awk 'index($0, ENVIRON["KEY_VALUE"]) > 0 { n++ } END { printf "%d", n + 0 }' "$logs_file"
    unset v
}

# =============================================================================
# Chạy
# =============================================================================
echo "# P-X: chế độ=$MODE ca=$CASE tên miền=$DOMAIN cổng=$HTTPS_PORT"

verify_stack
if [ "$MODE" = "verify-stack" ]; then
    echo "ngan_dat=1"
    exit 0
fi

# -----------------------------------------------------------------------------
# reject-key (px5): nginx MỚI từ chối khởi động khi khoá rỗng / sai luật
# -----------------------------------------------------------------------------
# reject_once <nhãn> <giá trị khoá đè> <đoạn thông điệp guard phải có>
REJECT_FAIL=0
reject_once() {
    local label="$1" value="$2" must="$3" out="$TMP_DIR/px5-$1.txt" rc=0 n_name n_ready n_value
    local name="qltsngx-px5-$1-$$"
    # Đè biến cho nội suy Compose qua MÔI TRƯỜNG shell (ưu tiên hơn --env-file); `run` không publish cổng;
    # `--no-deps` không đụng backend / frontend đang chạy. Guard hỏng (bản phá) ⇒ nginx chạy tiền cảnh mãi ⇒
    # `timeout` cắt (rc 124 ≠ 1 ⇒ không đạt) rồi gỡ container theo tên.
    timeout 120 env "$KEY_NAME=$value" "${DC_ARR[@]}" run --rm --no-deps -T --name "$name" nginx </dev/null >"$out" 2>&1 || rc=$?
    docker rm -f "$name" >/dev/null 2>&1 || true
    n_name=$(count_substr "$out" "$must")
    n_ready=$(count_substr "$out" "ready for start up")
    echo "${label}_rc=$rc"
    echo "${label}_dong_neu_ten_bien=$n_name"
    echo "${label}_dong_nginx_san_sang=$n_ready"
    if [ -n "$value" ]; then
        n_value=$(KEY_VALUE="$value" awk 'index($0, ENVIRON["KEY_VALUE"]) > 0 { n++ } END { print n + 0 }' "$out")
        echo "${label}_dong_chua_gia_tri=$n_value"
        [ "$n_value" = "0" ] || REJECT_FAIL=1
    fi
    if [ "$rc" -ne 1 ] || [ "$n_name" -lt 1 ] || [ "$n_ready" -ne 0 ]; then
        REJECT_FAIL=1
    fi
}

if [ "$MODE" = "reject-key" ]; then
    reject_once khoa_rong "" "$KEY_NAME rỗng"
    reject_once khoa_ngan "$BAD_SHORT_KEY" "$KEY_NAME quá ngắn"
    # Khoá THẬT của ngăn (đã khởi động nginx thành công ở bước dựng ngăn) không được nằm trong log nginx / backend.
    N_KEY_NGINX=$(count_value_in_service_logs nginx "$MAIN_ENV")
    N_KEY_BACKEND=$(count_value_in_service_logs backend "$QLTS_ENV_FILE")
    echo "khoa_that_trong_log_nginx=$N_KEY_NGINX"
    echo "khoa_that_trong_log_backend=$N_KEY_BACKEND"
    [ "$N_KEY_NGINX" != "ERR" ] && [ "$N_KEY_BACKEND" != "ERR" ] || invalid 2 khong_doc_duoc_log "không đọc được log / khoá của ngăn"
    if [ "$REJECT_FAIL" = "0" ] && [ "$N_KEY_NGINX" = "0" ] && [ "$N_KEY_BACKEND" = "0" ]; then
        echo "ket_luan=dat"
        exit 0
    fi
    echo "ket_luan=khong_khop"
    echo "# nginx không từ chối đúng cách, hoặc giá trị khoá lọt vào log — đọc các dòng số ở trên."
    exit 4
fi

# -----------------------------------------------------------------------------
# measure (px1…px4)
# -----------------------------------------------------------------------------
case "$CASE" in
    px1 | px3) EXPECTED_ROUNDS=3 ;;
    px2) EXPECTED_ROUNDS=4 ;;
    px4) EXPECTED_ROUNDS=1 ;;
esac

# Từ đây thoát là xoá khoá đếm.
CLEAN_KEYS=1
clear_counters || invalid 2 redis_loi "không xoá được khoá đếm cũ trong Redis"
PRE_KEYS=$(count_keys)
[ "$PRE_KEYS" = "0" ] || invalid 2 khoa_cu_con_lai "còn khoá đếm trước khi đo (so_khoa_truoc=$PRE_KEYS) — phép đếm sẽ lẫn"

if [ "$CASE" = "px4" ]; then
    # Tiền đề của ca: backend (K1) và nginx (K2) mang hai khoá đúng luật và KHÁC nhau.
    echo "khoa_backend_dinh_dang_dung=$(key_format_ok "$QLTS_ENV_FILE")"
    echo "khoa_hai_tep_khac_nhau=$(keys_differ "$MAIN_ENV" "$QLTS_ENV_FILE")"
    [ "$(key_format_ok "$QLTS_ENV_FILE")" = "1" ] || invalid 2 tien_de_khoa_sai "tệp env backend không mang đúng một khoá đúng luật"
    [ "$(keys_differ "$MAIN_ENV" "$QLTS_ENV_FILE")" = "1" ] || invalid 2 tien_de_khoa_sai "khoá backend và khoá nginx không khác nhau"
    # Client TỰ gửi khoá của BACKEND (K1) + X-Real-IP giả. Khoá đi qua tệp header (`-H @tệp`, quyền 600),
    # không qua tham số dòng lệnh; tệp nằm trong thư mục tạm, xoá khi thoát.
    HDR="$TMP_DIR/khoa-k1.hdr"
    (umask 077; awk -F= -v n="$KEY_NAME" '$1 == n { print "X-QLTS-Proxy-Key: " substr($0, length(n) + 2) }' "$QLTS_ENV_FILE" > "$HDR")
    [ "$(awk 'END { print NR }' "$HDR")" = "1" ] || invalid 2 khong_doc_duoc_khoa "không dựng được header khoá K1 từ tệp env backend"
    one_round 1 -H @"$HDR" -H "X-Real-IP: $REAL_IP_FAKE"
else
    one_round 1
    one_round 2 -H "X-Forwarded-For: $XFF_FAKE"
    one_round 3 -H "X-Real-IP: $REAL_IP_FAKE"
    if [ "$CASE" = "px2" ]; then
        in_network_round 4
    fi
fi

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

# = hàm `dem` của §3.10, thêm tổng đếm (đối chứng dương) và dấu vân tay các giá trị đếm (không tên khoá).
N_KEYS=$(count_keys)
TOTAL=$(sum_counters)
COUNTS=$(sorted_counts)
HAS_127=$(redis_int EXISTS "socket_rate_limit:127.0.0.1")
HAS_198=$(redis_int EXISTS "socket_rate_limit:198.51.100.7")
HAS_203=$(redis_int EXISTS "socket_rate_limit:203.0.113.77")
HAS_UNTRUSTED=$(redis_int EXISTS "socket_rate_limit:untrusted-proxy")
GET_127=$(redis_int GET "socket_rate_limit:127.0.0.1")
GET_UNTRUSTED=$(redis_int GET "socket_rate_limit:untrusted-proxy")

echo "so_khoa=$N_KEYS"
echo "co_127_0_0_1=$HAS_127"
echo "co_198_51_100_7=$HAS_198"
echo "co_203_0_113_77=$HAS_203"
echo "co_untrusted_proxy=$HAS_UNTRUSTED"
echo "dem_127_0_0_1=$GET_127"
echo "dem_untrusted_proxy=$GET_UNTRUSTED"
echo "dem_cac_khoa=$COUNTS"
echo "tong_dem=$TOTAL"

for name in N_KEYS TOTAL COUNTS HAS_127 HAS_198 HAS_203 HAS_UNTRUSTED GET_127 GET_UNTRUSTED; do
    [ "${!name}" != "ERR" ] || invalid 2 redis_loi "không đọc được số đo $name từ Redis"
done

# (a) mọi lượt bắt tay + gói 40 phải xong (bat_tay_ok=1, POST 200).
[ "$BAD_ROUNDS" -eq 0 ] || invalid 2 bat_tay_hong "$BAD_ROUNDS/$EXPECTED_ROUNDS lượt bắt tay hoặc POST gói 40 hỏng"

# (b) phải có ít nhất một khoá giới hạn — bắt ca bộ giới hạn bị bỏ qua (APP_ENV=development) hoặc không tới được.
if [ "$N_KEYS" -lt 1 ]; then
    echo "nhat_ky_backend_cong_degraded=$(count_backend_log 'realtime enforcement degraded')"
    echo "nhat_ky_backend_limiter_bo_qua_redis=$(count_backend_log 'Rate limiter skipped')"
    # Nhánh APP_ENV=development chỉ ghi mức DEBUG nên log không chứng minh được nó; nó được phát hiện bằng chính
    # điều kiện này (0 khoá) + bước đo APP_ENV trong container ở workflow.
    invalid 3 khong_co_khoa_gioi_han "không có khoá giới hạn nào sau $EXPECTED_ROUNDS lượt (APP_ENV=development, cổng degraded, hoặc script LUA chưa nạp) — phép đo không có nghĩa"
fi

# Đối chứng dương: mỗi lượt gọi bộ giới hạn đúng MỘT lần ⇒ tổng đếm = số lượt.
[ "$TOTAL" -eq "$EXPECTED_ROUNDS" ] || invalid 2 tong_dem_khac_so_luot "tổng đếm $TOTAL khác số lượt $EXPECTED_ROUNDS — không đọc được số đo"

# --- kết luận theo bảng kỳ vọng §3.10 (sửa vòng 2) ---------------------------------------------
khong_khop() {
    echo "ket_luan=khong_khop"
    echo "# Số đo hợp lệ nhưng không khớp kỳ vọng của ca $CASE — KHÔNG đoán; đọc các dòng số ở trên."
    exit 4
}

case "$CASE" in
    px1)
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
        khong_khop
        ;;
    px2)
        # Hai nguồn ⇒ hai khoá theo địa chỉ nginx đo: runner (3 lượt) + container trong mạng (1 lượt).
        # Không khoá cố định, không khoá giả, không bộ đếm chung.
        if [ "$N_KEYS" -eq 2 ] && [ "$HAS_127" -eq 0 ] && [ "$HAS_198" -eq 0 ] && [ "$HAS_203" -eq 0 ] \
            && [ "$HAS_UNTRUSTED" -eq 0 ] && [ "$COUNTS" = "1,3" ]; then
            echo "ket_luan=dat"
            exit 0
        fi
        khong_khop
        ;;
    px3)
        # nginx cũ không gửi khoá ⇒ mọi lượt vào bộ đếm chung; header client tự gửi không chọn được bộ đếm.
        if [ "$N_KEYS" -eq 1 ] && [ "$HAS_UNTRUSTED" -eq 1 ] && [ "$GET_UNTRUSTED" -eq "$EXPECTED_ROUNDS" ] \
            && [ "$HAS_127" -eq 0 ] && [ "$HAS_198" -eq 0 ] && [ "$HAS_203" -eq 0 ]; then
            echo "ket_luan=dat"
            exit 0
        fi
        khong_khop
        ;;
    px4)
        # nginx GHI ĐÈ khoá client gửi (K1) bằng khoá của nó (K2) ⇒ backend thấy khoá sai ⇒ bộ đếm chung;
        # nếu nginx không ghi đè, backend thấy K1, tin X-Real-IP giả ⇒ co_203_0_113_77=1.
        if [ "$N_KEYS" -eq 1 ] && [ "$HAS_UNTRUSTED" -eq 1 ] && [ "$GET_UNTRUSTED" -eq 1 ] && [ "$HAS_203" -eq 0 ]; then
            echo "ket_luan=dat"
            exit 0
        fi
        khong_khop
        ;;
esac
khong_khop
