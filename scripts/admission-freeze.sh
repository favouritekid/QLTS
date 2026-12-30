#!/usr/bin/env bash
# =============================================================================
# admission-freeze.sh: đóng hay mở cần gạt đóng băng tuyển sinh, ở cả backend lẫn nginx
# =============================================================================
#   bash scripts/admission-freeze.sh on    # đóng: không ai ghi được hồ sơ tuyển sinh, đọc thì vẫn được
#   bash scripts/admission-freeze.sh off   # mở lại
#
# Script tự sửa hai cờ trong `.env.production`, đừng sửa tay. Dừng ở đâu cũng chạy lại đúng lệnh ấy được. Chỉ dòng `ĐẠT` mới là
# xong. Cách đọc kết quả ở RUNBOOK §6.1b.
#
# Gạt cần đổi ENV, không được đổi ẢNH:
#   * Cờ được nướng vào container lúc nó được TẠO, nên phải `up`.
#   * `up` lấy ảnh theo TAG, không theo container đang chạy. Lượt deploy nào dừng sau bước build cũng để lại một tag trỏ ảnh chưa ai
#     duyệt, mà backend lên là tự chạy migration. Nên so tag với ảnh đang chạy trước, và không cho `up` tự build.
#   * `build nginx` làm ảnh đổi mã kể cả khi `nginx/` không đổi byte nào, và lượt deploy sau dừng vì marker lệch. Nên nginx được dựng
#     lại bằng đúng ảnh đang chạy. `nginx-apply.sh` vẫn thử ảnh ấy trong một container riêng trước khi thay.
# =============================================================================
set -euo pipefail

# Chạy trong môi trường TRỐNG: biến còn sót trong cửa sổ lệnh thắng cả `--env-file`, nên cờ mà cửa sổ ấy đã nạp từ trước át mất cờ
# vừa sửa. `exec` giữ nguyên PID nên lượt thứ hai nhận ra chính nó.
if [ "${QLTS_FREEZE_RUN:-}" != "$$" ]; then
    exec env -i HOME="${HOME:-/root}" PATH="$PATH" QLTS_FREEZE_RUN="$$" QLTS_BUILD_NGINX_CAY_BAN="${QLTS_BUILD_NGINX_CAY_BAN:-}" \
        bash "$0" "$@"
fi

COMPOSE=(docker compose -f docker-compose.yml --env-file .env.production --profile production)
PART=.env.production.part

stop() { printf 'DỪNG: %s\n' "$1" >&2; exit 1; }

ACTION="${1:-}"
case "$#$ACTION" in
    1on) VALUE=true WANT=đóng ;;
    1off) VALUE=false WANT=mở ;;
    *) stop "cách dùng: bash scripts/admission-freeze.sh on | off" ;;
esac
cd "$(dirname "$0")/.."

# Cửa sổ đang giữ khoá thì không mở lại tệp khoá: mở lại là nhả ra trong chốc lát, đủ cho một lượt khác chen vào.
{ [ /proc/self/fd/9 -ef /run/lock/qlts-deploy.lock ] || exec 9>>/run/lock/qlts-deploy.lock; } && flock -n 9 || { echo "Khoá deploy đang bận: có lượt deploy hoặc đổi bản khác đang chạy. Chờ nó xong — DỪNG"; exit 1; }

# probe <phương thức> <đường dẫn>: đặt BACKEND và NGINX theo việc tầng ấy đang đóng hay mở với lời gọi này. Hỏi RIÊNG từng tầng và
# nhìn mã trong thân: hai tầng cùng trả 503, nên chỉ nhìn từ ngoài thì một tầng đóng che mất tầng kia. Backend hỏi thẳng trong
# container của nó, vì nginx đã đóng thì từ ngoài không tới được nó.
#
# nginx chỉ được coi là mở khi từ ngoài nhận về ĐÚNG lời đáp của backend, cả thân lẫn mã: mã 301 hay 403 thì một lớp đứng giữa cũng
# trả được. So được cả thân vì backend không ghi gì đổi theo từng lần gọi vào đó, mã của lượt gọi chỉ nằm ở header.
probe() {
    local own public
    own=$("${COMPOSE[@]}" exec -T backend curl -s -m 20 -w '%{http_code}' -X "$1" "http://localhost:8000$2" < /dev/null) || true
    public=$(curl -s -m 20 -w '%{http_code}' -X "$1" "https://$DOMAIN$2") || true
    case "$own" in
        *'"code":"ADMISSION_FROZEN"'*503) BACKEND=đóng ;;
        '{'*'}'[24][0-9][0-9]) BACKEND=mở ;;
        *) BACKEND="không rõ (HTTP ${own: -3})" own="không có lời đáp nào để so" ;;
    esac
    case "$public" in
        *'"code":"NGINX_ADMISSION_FROZEN"'*503) NGINX=đóng ;;
        "$own") NGINX=mở ;;
        *) NGINX="không rõ (HTTP ${public: -3})" ;;
    esac
}

CHANGED=0
finish() {
    local rc=$?
    set +e
    rm -f -- "$PART"
    [ "$rc" -ne 0 ] || return 0
    [ "$CHANGED" = 1 ] || { echo "CHƯA đổi gì." >&2; return 0; }
    echo "CHƯA XONG: hai cờ trong .env.production đang là $(sed -nE 's/^(NGINX_)?ADMISSION_FROZEN=(true|false)$/\2/p' .env.production | sort -u | paste -sd /)." >&2
    probe POST /api/admissions
    echo "Đo lúc này bằng POST /api/admissions: backend $BACKEND, nginx $NGINX. Chạy lại đúng lệnh này là đi tiếp, đừng làm theo lệnh nào khác mà các dòng ở trên gợi ý: bash scripts/admission-freeze.sh $ACTION" >&2
}
trap finish EXIT

# --- Mọi cổng, TRƯỚC khi đổi gì ----------------------------------------------
# Cây sạch: `up` đọc docker-compose.yml từ cây, còn nginx-apply.sh so ảnh với `nginx/` của cây và từ chối khi hai bên lệch, lúc ấy thì
# backend đã dựng lại rồi. `git diff` không thấy tệp ngoài git. Không thêm `--exclude-standard`: tệp bị .gitignore bỏ qua cũng là lệch.
if [ "$QLTS_BUILD_NGINX_CAY_BAN" = "toi-chap-nhan-anh-khong-khop-commit" ]; then
    echo "=============================================================="
    echo "== BREAK-GLASS: cổng cây sạch ĐÃ BỊ BỎ QUA. nginx/ hoặc"
    echo "== docker-compose.yml KHÔNG tương ứng commit nào. Ghi ai bật và vì sao."
    echo "=============================================================="
    git status --porcelain -- nginx/ docker-compose.yml
else
    git diff --quiet HEAD -- nginx/ docker-compose.yml || { git status --porcelain -- nginx/ docker-compose.yml; stop "cây bẩn ở nginx/ hoặc docker-compose.yml"; }
    [ -z "$(git ls-files --others -- nginx/)" ] || { git ls-files --others -- nginx/; stop "nginx/ còn tệp ngoài git, \`git diff\` không thấy chúng"; }
fi

# Không lỗi nào ở hai đoạn dưới được in một dòng của tệp ấy ra: nó toàn bí mật.
for flag in ADMISSION_FROZEN NGINX_ADMISSION_FROZEN; do
    [ "$(grep -c "^$flag=" .env.production)" = 1 ] && [ "$(grep -cE "^[[:space:]]*(export[[:space:]]+)?$flag[[:space:]]*=" .env.production)" = 1 ] \
        || stop ".env.production phải có đúng MỘT dòng $flag=, viết từ đầu dòng. Chưa có dòng nào thì thêm $flag=false: nghĩa vẫn như lúc vắng nó"
done
DOMAIN=$(set +eu; . ./.env.production > /dev/null 2>&1; printf %s "${DOMAIN:-}")
[ -n "$DOMAIN" ] || stop ".env.production thiếu DOMAIN"

# image_of <dịch vụ>: ảnh của container dịch vụ ấy. Hỏi cả cái đang dừng hay tạo dở: `up` bị ngắt giữa chừng thì cái cũ có thể đã bị gỡ
# mà cái mới chưa chạy. Không có cái nào, hay chúng mang hai ảnh khác nhau (một lượt deploy bị ngắt), thì đỏ.
image_of() {
    local cids images
    cids=$(docker ps -aq --filter label=com.docker.compose.project=qlts --filter label=com.docker.compose.oneoff=False \
        --filter "label=com.docker.compose.service=$1") && [ -n "$cids" ] || return 1
    # shellcheck disable=SC2086
    images=$(docker inspect -f '{{.Image}}' $cids | sort -u) && [[ "$images" != *$'\n'* ]] && echo "$images"
}
NGINX_IMAGE=$(image_of nginx) || stop "không đọc được ảnh của nginx đang chạy, hoặc có hai container nginx mang hai ảnh khác nhau. Báo owner"
BACKEND_IMAGE=$(image_of backend) || stop "không đọc được ảnh của backend đang chạy, hoặc có hai container backend mang hai ảnh khác nhau. Báo owner"
[ "$(docker image inspect -f '{{.Id}}' qlts-backend:latest)" = "$BACKEND_IMAGE" ] \
    || stop "tag qlts-backend:latest KHÔNG phải ảnh backend đang chạy, dựng lại là ĐỔI ẢNH: có một lượt deploy dở, hoặc máy vừa lùi bản. Báo owner. Đang lùi bản thì mở băng bằng RUNBOOK §8.1 Step 7"

# --- Sửa hai cờ ---------------------------------------------------------------
# Ghi ra tệp tạm, kiểm, rồi mới đổi tên: đứt ở đâu thì `.env.production` cũng vẫn là một tệp trọn vẹn. `cp -p` để tệp tạm mang sẵn quyền
# và chủ sở hữu của tệp thật.
OTHER_LINES='/^(NGINX_)?ADMISSION_FROZEN=/d'
cp -p -- .env.production "$PART" && sed -E "s/^((NGINX_)?ADMISSION_FROZEN=).*/\1$VALUE/" .env.production > "$PART" && sync -- "$PART" \
    && [ "$(stat -c '%a %u %g' -- "$PART")" = "$(stat -c '%a %u %g' -- .env.production)" ] \
    && [ "$(grep -cE "^(NGINX_)?ADMISSION_FROZEN=$VALUE\$" "$PART")" = 2 ] \
    && cmp -s <(sed -E "$OTHER_LINES" .env.production) <(sed -E "$OTHER_LINES" "$PART") || stop "không ghi được bản sửa của .env.production"
CHANGED=1
mv -f -- "$PART" .env.production || stop "không thay được .env.production"

# --- Áp vào hai tầng ------------------------------------------------------------
# Lượt trước bị ngắt giữa `up` để lại một container tạo mà chưa chạy. Compose 5.8.1 giữ nó, không khởi động, rồi báo đỏ, chạy lại bao
# nhiêu lần cũng vậy.
created=$("${COMPOSE[@]}" ps -aq --status created backend nginx) || stop "không hỏi được Docker có container nào tạo dở"
# shellcheck disable=SC2086
[ -z "$created" ] || docker rm $created > /dev/null || stop "không bỏ được container tạo dở, xem lỗi Docker ở trên"
"${COMPOSE[@]}" up -d --no-deps --no-build --wait backend || stop "dựng lại backend đỏ, nginx chưa đụng tới"
# Ảnh nền có thể đã bị dọn, mà thiếu nó thì nginx-apply.sh từ chối, chạy lại bao nhiêu lần cũng thế.
bash scripts/nginx-anh-nen.sh chuan-bi && QLTS_NGINX_ANH_GHIM="$NGINX_IMAGE" bash scripts/nginx-apply.sh "$DOMAIN" \
    || stop "nginx không áp được cần gạt, lý do ở trên. Nó nói candidate KHÔNG mang cấu hình của cây nguồn hiện tại thì có một lượt deploy dở: đừng dựng lại ảnh như nó bảo, báo owner"

# --- Chứng minh bằng lời gọi thật, từng tầng một ----------------------------------
WRONG=0
expect() { # expect <đóng|mở> <phương thức> <đường dẫn>
    probe "$2" "$3"
    [ "$BACKEND" = "$1" ] && [ "$NGINX" = "$1" ] || WRONG=1
    echo "backend: $2 $3 -> $BACKEND, phải $1"
    echo "nginx: $2 $3 -> $NGINX, phải $1"
}
# Đường nào cũng phải là đường backend trả lời thẳng: thừa một dấu / ở cuối là nó trả chuyển hướng.
expect "$WANT" POST /api/admissions
expect "$WANT" POST /api/v2/admissions/1/choices  # v1 đạt không chứng minh được v2 đạt: đúng chỗ này từng hở ở CẢ HAI tầng
expect "$WANT" POST /api/v2/admin/rounds/1/extend # đường thuộc tuyển sinh mà không mang chữ "admission"
expect mở POST /api/v2/admin/casbin/reload        # ngoài miền tuyển sinh
expect mở GET /api/admissions                     # đọc vẫn phải mở để còn soi dữ liệu
expect mở POST /api/payments                      # ngoài miền tuyển sinh
[ "$WRONG" = 0 ] || stop "có dòng khác với điều phải có. Chạy lại mà vẫn vậy thì báo owner"
echo "ĐẠT: cả backend lẫn nginx đều đang $WANT"
