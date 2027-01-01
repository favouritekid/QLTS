#!/usr/bin/env bash
# =============================================================================
# rollback-keep-data.sh: đổi bản đang chạy mà GIỮ NGUYÊN dữ liệu
# =============================================================================
# Ba điều kiện để được dùng nằm ở RUNBOOK §8.5, đọc trước.
#
#   export QLTS_ROLLBACK_TAG=<tag lùi của một lượt deploy: tên thư mục trong /opt/qlts-ops/rollback>
#   bash scripts/rollback-keep-data.sh to-old   # về bản CŨ: bản đang chạy trước lượt deploy ấy
#   bash scripts/rollback-keep-data.sh to-new   # về lại bản MỚI: bản lượt deploy ấy đưa lên, bằng ảnh đã giữ lúc rời nó
#
# Cả hai chạy lại được từ MỌI chỗ dừng dở (bước đỏ, Docker treo, rớt mạng, tắt máy): mỗi lệnh tự đưa cả năm dịch vụ về trọn một
# bản. Chỉ dòng `HOÀN TẤT` mới là xong: `ĐẠT` ở giữa là lời của từng script con.
#
# Kho để nguyên từng byte, HEAD ở bản nào cũng được: mọi lệnh Compose và script con chạy trong một cây dựng riêng (TREE). Phần ai
# đang sửa dở còn nguyên, và lùi xong thì deploy bản đã sửa theo đường thường, không có gì phải trả lại trước.
#
# Script này chỉ xếp thứ tự và đo. Bốn dịch vụ ứng dụng và marker do `rollback-up.sh` đổi, nginx do `nginx-apply.sh` đổi.
# Không khôi phục CSDL, không `alembic downgrade`, không tạo cũng không dựng lại postgres hay redis.
# =============================================================================
set -euo pipefail

# Chạy trong môi trường TRỐNG, chỉ nhận tag lùi. Biến còn sót trong cửa sổ lệnh (tệp compose hay tệp env khác, tên cụm khác, ảnh
# nginx khác) thắng cả `.env.production` lẫn mặc định của các script con, nên không được lọt vào. Dấu của lượt là PID của chính
# script (`exec` giữ nguyên PID) kèm giờ: mọi lệnh con mang dấu ấy nên nhận ra được kể cả khi script đã chết, mà không lẫn với một
# lượt sau được cấp lại đúng số PID đó.
if [[ "${QLTS_KEEP_DATA_RUN:-}" != "$$-"* ]]; then
    exec env -i HOME="${HOME:-/root}" PATH="$PATH" QLTS_KEEP_DATA_RUN="$$-$(date +%s%N)" QLTS_ROLLBACK_TAG="${QLTS_ROLLBACK_TAG:-}" bash "$0" "$@"
fi

# Không lệnh Docker nào được chạy vô hạn: nó treo mà script này đã chết thì nó vẫn giữ khoá, không lượt nào sau đó chạy được.
# `timeout` tách lệnh con thành nhóm riêng, sống tiếp khi script chết, nên hạn vẫn còn hiệu lực. Đừng đóng khoá cho lệnh con
# thay vì đặt hạn: khoá nhả trong khi nó còn đổi container thì lượt sau chạy chồng lên.
STEP_LIMIT=900  # giây cho một script con
STEP_GRACE=60   # từ TERM tới KILL, để script con kịp dọn thứ nó dựng
DOCKER_LIMIT=60 # giây cho một lệnh Docker gọi thẳng ở đây
STEADY=30       # giây một dịch vụ phải chạy liền thì mới tính là đã lên
DB_LIMIT=300    # giây đợi postgres và redis trả lời
READY_LIMIT=120 # giây đợi ứng dụng tới được cả hai và celery-worker

OPS=/opt/qlts-ops/rollback
LOCK=/run/lock/qlts-deploy.lock
MARKER="$OPS/last-deploy.marker"
LAST_SWITCH="$OPS/last-switch" # lượt đổi bản gần nhất: giờ và tag của nó. RUNBOOK §8.1 cũng ghi tệp này
COMPOSE=(docker compose -f docker-compose.yml --env-file .env.production --profile production)

CHANGED=0
STARTED="" # postgres, redis: cái nào đang dừng mà lượt này đã ra lệnh bật lại
finish() {
    local rc=$?
    [ "$rc" -ne 0 ] || return 0
    if [ "$CHANGED" = 0 ]; then
        if [ -z "$STARTED" ]; then
            echo "Lượt này CHƯA đổi gì." >&2
        else
            echo "Lượt này CHƯA đổi bản nào, chỉ ra lệnh bật lại container đang dừng:$STARTED." >&2
        fi
        return 0
    fi
    # Script con viết cho §8.1: lời chỉ đường của chúng dẫn tới những bước đổi `nginx/` và `.env.production` của kho.
    echo "CHƯA XONG: máy có thể đang ở giữa hai bản, đừng deploy, cũng đừng làm theo lệnh hay mục nào khác mà các dòng ở trên gợi ý." >&2
    if [ -f "$NEW_MANIFEST" ]; then
        echo "Muốn ở bản cũ thì chạy to-old, muốn ở bản mới thì chạy to-new. CSDL đã khôi phục theo §8.1 thì chỉ còn to-old." >&2
    else
        echo "Từ đây chỉ chạy được to-old: chưa lần nào giữ được ảnh của bản mới." >&2
    fi
}
trap finish EXIT
stop() { printf 'DỪNG: %s\n' "$1" >&2; exit 1; }

docker() { timeout -k 5 "$DOCKER_LIMIT" docker "$@" < /dev/null; }

# signal_run <dấu của lượt, nhiều lượt thì a|b> <tín hiệu> [tên lệnh]: gửi cho mọi tiến trình mang dấu ấy, trừ chính script này.
# Đọc lại dấu ngay trước mỗi lần gửi: tiến trình thoát rồi thì số của nó có thể đã thuộc về một lệnh khác. Không gửi theo nhóm
# tiến trình: mỗi `timeout` nằm trong script con lập một nhóm riêng.
signal_run() {
    local mark="QLTS_KEEP_DATA_RUN=($1)" file pid
    for file in $(grep -lszxE "$mark" /proc/[0-9]*/environ); do
        pid="${file//[^0-9]/}"
        [ "$pid" != "$$" ] && grep -qszxE "$mark" "$file" || continue
        [ -z "${3:-}" ] || [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = "$3" ] || continue
        kill "-$2" "$pid" 2>/dev/null || true
    done
}

# step <lệnh…>: chạy một script con. Chạy nền rồi `wait` để Ctrl-C có tác dụng ngay: `timeout` ở nhóm khác nên bàn phím không
# tới nó, còn bash thì đợi lệnh đang chạy xong mới xét tới trap.
#
# Bước đã thoát thì không gì của nó được ở lại giữ khoá. `timeout` thoát theo script con, nên lệnh Docker nào được bảo dừng mà
# không dừng thì không còn ai dừng hẳn nó: Compose 5.3.1 đang vẽ tiến độ ra cửa sổ lệnh mà bị ngắt thì đứng mãi, dù Docker vẫn
# trả lời (đo 40/40 lần, 5.8.1 thì không).
STEP_PID=""
step() {
    local rc=0 started=$SECONDS
    timeout -k "$STEP_GRACE" "$STEP_LIMIT" "$@" < /dev/null &
    STEP_PID=$!
    wait "$STEP_PID" || rc=$?
    STEP_PID=""
    signal_run "$QLTS_KEEP_DATA_RUN" KILL
    [ "$rc" -eq 0 ] || [ $((SECONDS - started)) -lt "$STEP_LIMIT" ] || echo "Quá $STEP_LIMIT giây mà chưa xong, đã dừng: $*" >&2
    return "$rc"
}
# Rớt mạng thì khác: script này chết còn bước đang chạy thì chưa, lượt sau gặp nó ở `lock_busy`.
interrupt() {
    trap '' INT TERM PIPE # Ctrl-C giết cả `tee` đứng sau, nên câu báo dưới đây có thể không còn ai đọc
    if [ -n "$STEP_PID" ]; then
        echo "Đang dừng bước đang chạy, tối đa $STEP_GRACE giây" >&2 || true
        kill "$STEP_PID" 2>/dev/null || true
        wait "$STEP_PID" || true
    fi
    signal_run "$QLTS_KEEP_DATA_RUN" KILL
    exit 130
}
trap interrupt INT TERM

ACTION="${1:-}"
[ "$#" -eq 1 ] || ACTION=""
case "$ACTION" in
    to-old | to-new) ;;
    *) stop "cách dùng: QLTS_ROLLBACK_TAG=<tag lùi> bash scripts/rollback-keep-data.sh to-old | to-new" ;;
esac
cd "$(dirname "$0")/.."

# Khoá bận. Còn một lượt đang sống, deploy hay đổi bản, thì chỉ bảo chờ: giết nó hỏng nặng hơn là đợi. Chỉ còn bước cuối của một
# lượt đã chết thì đợi nó tự xong, quá hạn thì dừng nó như Ctrl-C vẫn làm, rồi lấy khoá đi tiếp: cả hai lệnh về trọn một bản được
# từ mọi chỗ dở dang. Không đưa lệnh `kill` cho người trực gõ: tới lúc gõ, số tiến trình có thể đã thuộc về lệnh khác.
lock_busy() {
    local pid pids run dead="" holders="" state=dead signal
    exec 9>&-
    pids=$(find /proc/[0-9]*/fd -lname "$LOCK" 2>/dev/null | cut -d/ -f3 | sort -un | tr '\n' ' ') || true
    for pid in $pids; do
        [ "$pid" != "$PPID" ] || stop "chính cửa sổ lệnh này đang giữ khoá: nó đã chạy dòng lấy khoá của RUNBOOK §8.1 hay của deploy.sh. Nhả bằng \`exec 9>&-\` rồi chạy lại"
        run=$(grep -az '^QLTS_KEEP_DATA_RUN=' "/proc/$pid/environ" 2>/dev/null | tr -d '\0') || run=""
        run="${run#*=}"
        if [ -z "$run" ]; then
            # Lệnh con ngắn vừa thoát cũng không còn gì để đọc: chỉ ai CÒN giữ khoá mới là lệnh lạ.
            [ -n "$(find "/proc/$pid/fd" -lname "$LOCK" 2>/dev/null)" ] || continue
            state=foreign
        elif [ "$state" = dead ] && [ "${run%%-*}" = "$pid" ]; then
            state=alive # chính script của lượt ấy, không phải lệnh con
        fi
        holders="$holders $pid"
        dead="$dead${dead:+|}$run"
    done
    if [ -n "$holders" ]; then
        echo "Đang giữ khoá (PID, đã chạy bao lâu, lệnh):" >&2
        ps -o pid= -o etime= -o args= -p "${holders# }" 2>/dev/null | cut -c1-200 >&2 || true
        case "$state" in
            foreign) stop "đang có lượt deploy hoặc một lệnh vận hành khác. Chờ nó xong rồi chạy lại, đừng giết nó" ;;
            alive) stop "một lượt đổi bản khác đang chạy. Chờ nó xong rồi chạy lại" ;;
        esac
        CHANGED=1
        echo "Đó là bước cuối của một lượt đổi bản đã chết. Đợi nó tự xong, tối đa $STEP_GRACE giây" >&2
    fi
    exec 9>> "$LOCK"
    for signal in none ${dead:+TERM KILL}; do
        case "$signal" in
            # Chỉ báo cho `timeout`, nó chuyển lời cho cả bước: script con còn phải kịp vô hiệu marker.
            TERM) echo "Chưa xong: dừng nó, tối đa $STEP_GRACE giây nữa" >&2; signal_run "$dead" TERM timeout ;;
            KILL) signal_run "$dead" KILL ;;
        esac
        ! flock -w "$STEP_GRACE" 9 || return 0
    done
    stop "khoá $LOCK vẫn bận. Chạy lại đúng lệnh này"
}

# field <khoá ở cột 1> <số cột> <tệp>: marker và bản kê đều là tệp phân tách bằng tab.
field() { awk -F'\t' -v k="$1" -v n="$2" '$1 == k {print $n}' "$3"; }

# Kiểm tag trước khi lấy khoá: cửa sổ mới mở lại sau khi rớt mạng thì chưa export, mà `lock_busy` có thể dừng bước đang chạy dở.
OLD_TAG="${QLTS_ROLLBACK_TAG:-}"
[ -n "$OLD_TAG" ] || stop "chưa export QLTS_ROLLBACK_TAG (tên thư mục trong $OPS)"
OLD_MANIFEST="$OPS/$OLD_TAG/rollback_manifest_$OLD_TAG.txt"
[ -f "$OLD_MANIFEST" ] || stop "không có bản kê $OLD_MANIFEST"
APP_SERVICES=$(awk -F'\t' '/^#/ || !NF || $1 == "nginx" {next} {printf "%s ", $1}' "$OLD_MANIFEST")
[ -n "$APP_SERVICES" ] || stop "bản kê $OLD_MANIFEST không có dịch vụ ứng dụng nào"
# Bản kê deploy.sh lập ghi cả hai bản: bản nó thay và bản nó đưa lên. Không lấy bản mới từ HEAD: một lượt deploy sau đó dù bị từ
# chối cũng đã kéo HEAD sang bản kế tiếp, là bản chưa từng chạy ở đây.
OLD_SHA=$(field "# git-rev" 2 "$OLD_MANIFEST")
NEW_SHA=$(field "# target-rev" 2 "$OLD_MANIFEST")
for sha in "$OLD_SHA" "$NEW_SHA"; do
    git cat-file -e "$sha^{commit}" \
        || stop "bản kê $OLD_MANIFEST phải ghi hai commit của kho này, mà git-rev là '$OLD_SHA', target-rev là '$NEW_SHA'. Lấy đúng tag deploy.sh Step 3b đã in ra"
done
[ "$OLD_SHA" != "$NEW_SHA" ] || stop "tag $OLD_TAG là của một lượt deploy lại đúng bản đang chạy, không có bản cũ nào để về. Lượt ấy đỏ giữa chừng thì chạy to-new bằng tag của lượt đã đưa bản ấy lên thay một bản khác: pre-${NEW_SHA:0:8}-from-…"
# Nơi giữ bản mới. Đặt tên theo bản chứ không theo tag: lượt deploy đầu đỏ, lượt sau đạt thì cùng một bản có hai tag.
NEW_TAG="kept-$NEW_SHA"
NEW_MANIFEST="$OPS/$NEW_TAG/rollback_manifest_$NEW_TAG.txt"
if [ "$ACTION" = "to-old" ]; then TARGET="$OLD_SHA"; else TARGET="$NEW_SHA"; fi

# Cùng khoá với deploy.sh, giữ tới khi script này thoát: không script con nào tự giữ khoá.
exec 9>> "$LOCK"
flock -n 9 || lock_busy

# Cây riêng, dựng lại mỗi lượt. Đọc thẳng từ kho thì nhận nhầm: HEAD có thể đã sang một bản chưa từng chạy ở đây, và trên đĩa có thể
# có phần ai đang sửa dở. `nginx/` là của bản đích, vì `nginx-apply.sh` so ảnh với nó. Tệp Compose là của bản mới, cả khi về bản cũ:
# postgres và redis đang chạy theo nó, cũng chỉ bộ ấy đã chạy thử. Thư mục phải trùng tên thư mục của kho, vì Compose lấy tên đó
# làm tên cụm.
TREE="$OPS/$OLD_TAG/${PWD##*/}"
rm -rf -- "$TREE/nginx" && mkdir -p -- "$TREE" && cp -r -- scripts docker-compose.rollback.yml "$TREE/" \
    && ln -sfn -- "$PWD/.env.production" "$TREE/.env.production" && git show "$NEW_SHA:docker-compose.yml" > "$TREE/docker-compose.yml" \
    && git archive "$TARGET" nginx/ | tar -x -C "$TREE" || stop "không dựng được cây riêng cho lượt này ở $TREE"
GIT_DIR=$(git rev-parse --absolute-git-dir) # `rollback-preflight.sh` còn hỏi git
export GIT_DIR
cd "$TREE"

# Đọc tên miền trong một shell con: `source` thẳng vào đây thì biến khác của tệp đổi được cách các script con chạy.
DOMAIN=$(set +eu; . ./.env.production; printf %s "${DOMAIN:-}")
[ -n "$DOMAIN" ] || stop ".env.production thiếu DOMAIN"

# Cụm được chọn bằng biến của cửa sổ lệnh thì tới đây biến ấy đã bị bỏ, và Compose nhìn sang một cụm trống. Hỏi postgres vì
# không lượt đổi bản nào đụng tới nó; nginx thì có thể đang không còn container nào.
POSTGRES=$("${COMPOSE[@]}" ps -aq postgres) || stop "Docker báo lỗi, hoặc không trả lời trong $DOCKER_LIMIT giây. Xem \`systemctl status docker\`"
[ -n "$POSTGRES" ] || stop "không thấy container postgres nào trong cụm Compose ${PWD##*/}. Cụm thật đang được chọn bằng COMPOSE_PROJECT_NAME, DOCKER_HOST hay DOCKER_CONTEXT?"
PROJECT=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "${POSTGRES%%$'\n'*}") || stop "không đọc được tên cụm Compose"

# containers <-q|-aq|--format=…> <True|False> <dịch vụ>: container của dịch vụ ấy trong cụm này, True là do `compose run` tạo, False
# là do `up`. `compose ps -a` thì trộn cả hai loại.
containers() {
    docker ps "$1" --no-trunc --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.oneoff=$2" \
        --filter "label=com.docker.compose.service=$3"
}

# Mã container của postgres và redis. Script này không tạo cái nào: thiếu hay thừa thì dừng ngay ở đây, trước các bước tốn thời gian.
# Container của `compose run` không tính, ứng dụng không nối tới nó.
declare -A DATABASE
for service in postgres redis; do
    DATABASE[$service]=$(containers -aq False "$service") || stop "không hỏi được Docker về container của $service"
    case "$service ${DATABASE[$service]}" in
        *$'\n'*) stop "có hơn một container $service, không biết cái nào đang giữ dữ liệu. Đừng xoá cái nào, báo owner" ;;
        "redis ") stop "không có container redis. Dữ liệu của nó nằm ở volume redis_data: tạo lại nó bằng lệnh dưới đây, rồi chạy lại đúng lệnh vừa gõ
(cd $PWD && ${COMPOSE[*]} up -d --no-build --wait redis)" ;;
        "postgres ") stop "không có container postgres, chỉ có container của một lệnh chạy một lần. Đừng tự tạo lại nó, báo owner" ;;
    esac
done

# marker_sha <tệp>: bản mà marker ghi, rỗng khi marker hỏng khuôn. Cùng luật với Step 3b của deploy.sh: dễ hơn thì `to-old` báo
# HOÀN TẤT rồi lượt deploy bản đã sửa lại dừng.
marker_sha() {
    awk -F'\t' -v model="$APP_SERVICES nginx" '
        function hex(s, n) { return length(s) == n && s !~ /[^0-9a-f]/ }
        BEGIN { split(model, names, " "); for (i in names) known[names[i]] }
        /^# marker-version\t/ { versions++; version = $2 }
        /^# deployed-sha\t/ { shas++; sha = $2 }
        /^#/ || !NF { next }
        { rows++; if (!($1 in known) || seen[$1]++ || $2 !~ /^sha256:/ || !hex(substr($2, 8), 64)) bad = 1 }
        END { if (!bad && versions == 1 && (version == "1" || version == "2") && shas == 1 && hex(sha, 40) && rows >= 4) print sha }
    ' "$1"
}

# Bản mà CẢ năm dịch vụ đang chạy trọn: marker ghi bản ấy và mọi container chạy đúng ảnh marker ghi. In rỗng khi không
# trọn bản nào, cũng là lúc deploy.sh dừng ở Step 3b. Không tin riêng marker: máy tắt giữa lúc đổi thì nó còn nguyên bản trước.
# Không so mã container: gạt cần đóng băng tuyển sinh là dựng lại backend bằng chính ảnh ấy, marker giữ mã cũ mà vẫn đúng bản.
running_sha() {
    local sha service cid
    [ -f "$MARKER" ] || return 0
    sha=$(marker_sha "$MARKER")
    [ -n "$sha" ] || return 0
    for service in $APP_SERVICES nginx; do
        cid=$("${COMPOSE[@]}" ps -q "$service") && [ -n "$cid" ] || return 0
        [ "$(docker inspect -f '{{.State.Status}} {{.Image}}' "$cid")" = "running $(field "$service" 2 "$MARKER")" ] || return 0
    done
    printf %s "$sha"
}

# Cờ migration nướng trong backend ĐANG CHẠY. `docker-compose.rollback.yml` đặt nó là `false`, nhưng bản cũ cũng có thể đang chạy
# bằng container của một lượt deploy thường, ví dụ khi lượt deploy bản mới đỏ sau bước migration. Để vậy thì lần khởi động lại kế
# tiếp nó tự chạy migration, gặp mốc lược đồ nó không biết rồi dừng, lặp mãi.
running_flag() {
    local cid
    cid=$("${COMPOSE[@]}" ps -q backend) && [ -n "$cid" ] || return 0
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$cid" | sed -n 's/^RUN_MIGRATIONS_ON_STARTUP=//p'
}

# Đo như người dùng: mã 200 VÀ tải trọn trang. Trang gửi 200 rồi đứt giữa chừng thì curl trả khác 0. `/health` là backend,
# `/login` là giao diện.
WHY=""
pages_ok() {
    local path code
    for path in /health /login; do
        code=$(curl -s -o /dev/null -m 20 -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN$path") \
            && [ "$code" = "200" ] || { WHY="$path ra '$code', phải là 200 và tải trọn trang"; return 1; }
    done
}

# Máy đang CHẠY trọn bản đích chưa: năm container và marker, cờ trong backend của bản cũ, trang web. Chưa thì WHY nói chỗ đầu tiên.
at_target() {
    [ "$(running_sha)" = "$TARGET" ] || { WHY="năm dịch vụ và marker chưa ở trọn bản $TARGET, xem dòng 'marker CHƯA ghi' nếu có ở trên"; return 1; }
    [ "$ACTION" = to-new ] || [ "$(running_flag)" = false ] || { WHY="backend bản cũ đang chạy mà RUN_MIGRATIONS_ON_STARTUP chưa phải false"; return 1; }
    pages_ok
}

# Ngay lúc này cả năm dịch vụ cùng postgres và redis đều đang chạy, và đã chạy liền từ STEADY giây trở lên. Chưa thì WHY nói cái đầu tiên
# chưa đạt. Trang web không nói thay được cho cái nào: nginx chết ngay sau khi trả trang cuối thì không ai thấy, còn `/health` và `/login`
# không hỏi tới postgres hay redis. Hai dịch vụ celery không có healthcheck: cứ vài giây lại chết rồi được dựng lên thì hỏi lúc nào Docker
# cũng nói là đang chạy. Hỏi tất cả trong một lệnh, vì hỏi lần lượt thì cái đã đạt khởi động lại trong lúc đợi cái sau mà không ai thấy.
# Dịch vụ chết lặp với chu kỳ dài hơn STEADY thì phép đo này cũng không thấy.
steady_now() {
    local service services="$APP_SERVICES nginx postgres redis" cids now since states=""
    # shellcheck disable=SC2086
    cids=$("${COMPOSE[@]}" ps -q $services) || cids=""
    now=$(date +%s) # lấy trước khi hỏi: Docker trả lời chậm thì phần chờ ấy không phải là thời gian chạy
    # shellcheck disable=SC2086
    [ -z "$cids" ] || states=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}} {{.State.Status}} {{.State.StartedAt}}' $cids) \
        || states=""
    for service in $services; do
        WHY="$service không chạy liền được $STEADY giây, xem \`docker logs\` của nó"
        since=$(sed -n "s/^$service running //p" <<< "$states") && [ -n "$since" ] && since=$(date -d "$since" +%s) \
            && [ $((now - since)) -ge "$STEADY" ] || return 1
    done
}

# Đợi tới lúc `steady_now` đạt, có hạn.
settled() {
    local deadline=$((SECONDS + 3 * STEADY))
    until steady_now; do
        [ "$SECONDS" -lt "$deadline" ] || return 1
        sleep 2
    done
}

# ask_postgres <câu>: tài khoản và tên CSDL là hai biến của container.
# shellcheck disable=SC2016
ask_postgres() {
    "${COMPOSE[@]}" exec -T postgres sh -c 'psql -X -A -t -U "${POSTGRES_USER:-qlts}" -d "${POSTGRES_DB:-qlts_production}" -c "$1"' sh "$1"
}

# redis và postgres có nhận kết nối mới và trả lời ngay lúc này không. `app_ready` không nói thay được: tiến trình chính của postgres treo thì
# kết nối ứng dụng đã mở vẫn chạy, nó vẫn đáp là tới được, tới lúc cần thêm kết nối mới hỏng. Không đọc `State.Health`: Docker hỏi 10 giây
# một lần, sai năm lần liền mới đổi, nên nó trễ tới gần một phút. redis đang nạp dữ liệu hay không ghi được xuống đĩa thì trả lời câu khác
# `PONG`, mà `redis-cli` vẫn thoát 0.
databases_answer() {
    WHY="redis không trả lời được, xem \`docker logs\` của nó"
    [ "$("${COMPOSE[@]}" exec -T redis redis-cli ping)" = PONG ] || return 1
    WHY="postgres không trả lời được, xem \`docker logs\` của nó"
    [ "$(ask_postgres "SELECT 1")" = 1 ]
}

# Ứng dụng có tới được postgres, redis và celery-worker không. Phải hỏi chính nó: redis đứt khỏi mạng của cụm thì hỏi trong container của
# nó vẫn ra PONG, còn `/health` và `/login` không hỏi tới nó. `/health/detailed` chỉ ra 200 khi cả ba trả lời, và bản nào lùi về được cũng
# có đường ấy. Nó đợi celery-worker đúng một giây, nên trượt một lần chưa nói lên gì: hỏi lại, có hạn. Lời đáp có `down` thì đã nói phần nào
# hỏng. Không có thì xem dịch vụ nào vừa chết, thường là nginx hay backend: hỏi nữa cũng thế, mà câu báo phải nói tên nó.
app_ready() {
    local answer deadline=$((SECONDS + READY_LIMIT))
    until answer=$(curl -s -m 20 -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/health/detailed") && [ "${answer: -3}" = 200 ]; do
        [[ $answer = *'"down"'* ]] || steady_now || return 1
        WHY="ứng dụng chưa tới được đủ postgres, redis và celery-worker: /health/detailed ra ${answer:0:300}"
        [ "$SECONDS" -lt "$deadline" ] || return 1
        sleep 2
    done
}

# Container đã tạo mà chưa chạy: Compose bị ngắt giữa lúc thay container thì để lại một cái như thế. Lần sau Compose 5.8.1 giữ
# nó, không khởi động, rồi báo đỏ, chạy lại bao nhiêu lần cũng vậy, cả lượt deploy sau cũng thế. Container đã DỪNG thì để yên: sau
# một migration đỏ, deploy.sh cần đúng ba container ấy để đi tiếp.
remove_created() {
    local stuck
    # shellcheck disable=SC2086
    stuck=$("${COMPOSE[@]}" ps -aq --status created $APP_SERVICES nginx) || stop "không hỏi được Docker có container nào tạo dở"
    [ -n "$stuck" ] || return 0
    CHANGED=1
    # shellcheck disable=SC2086
    docker rm $stuck || stop "không bỏ được container tạo dở, xem lỗi Docker ở trên"
}

# Bốn dịch vụ ứng dụng còn nguyên như marker ghi không: mỗi dịch vụ đúng một container, đúng ảnh, chưa ai dừng. Đang hỏng mà cứ tự
# khởi động lại thì vẫn là nguyên. Không còn nguyên tức là một lượt deploy hay một lượt đổi bản đã bỏ dở ở đây.
intact() {
    local service cids
    for service in $APP_SERVICES; do
        cids=$(containers -aq False "$service") || stop "không hỏi được Docker về container của $service"
        [ -n "$cids" ] || return 1
        # shellcheck disable=SC2086
        case "$(docker inspect -f '{{.State.Status}} {{.Image}}' $cids)" in
            "running $(field "$service" 2 "$MARKER")" | "restarting $(field "$service" 2 "$MARKER")") ;;
            *) return 1 ;;
        esac
    done
}

# Tag của lượt gần nhất, deploy hay đổi bản. Giờ của một lượt deploy nằm trong tên tag, giờ của lượt đổi bản nằm trong LAST_SWITCH. Bỏ
# qua tag không dùng được: của lượt đổi bản mà bản kê đã bị dọn, và của lượt deploy lại đúng bản đang chạy (không có bản cũ).
latest_tag() {
    local manifest at tag
    {
        if [ -f "$LAST_SWITCH" ] && read -r at tag < "$LAST_SWITCH" && [ -f "$OPS/$tag/rollback_manifest_$tag.txt" ]; then echo "$at $tag"; fi
        for manifest in "$OPS"/pre-*-from-*Z/rollback_manifest_pre-*.txt; do
            tag="${manifest%/*}" tag="${tag##*/}"
            [ "${tag:4:8}" = "${tag:18:8}" ] || printf '%s %s\n' "${tag##*-}" "$tag" # pre-<bản mới>-from-<bản cũ>-<giờ>
        done
    } | sort | tail -n 1 | cut -d ' ' -f 2
}

# postgres, redis: đang dừng thì bật lại đúng container ấy, đang chạy thì để yên, rồi đợi cả hai trả lời. `rollback-up.sh apply` mang
# `--no-deps` nên không tự làm việc này. Không dùng `compose up`: `--no-recreate` chỉ giữ container đang có, thiếu thì nó vẫn tạo mới. Rồi
# hỏi CSDL có đủ migration của bản đích không. Thiếu là nó đã được khôi phục từ một bản sao cũ hơn (RUNBOOK §8.1): đưa bản đích lên lúc ấy
# là chạy mã mới trên lược đồ cũ, mà nhìn container và marker thì không thấy.
databases_ready() {
    local at parents head service deadline=$((SECONDS + DB_LIMIT))
    for service in postgres redis; do
        # Ghi trước khi bật: đỏ hay bị ngắt ở bất cứ chỗ nào sau lệnh ấy thì câu kết vẫn nói tới nó.
        case "$(docker inspect -f '{{.State.Status}}' "${DATABASE[$service]}")" in
            running | restarting) ;;
            *) STARTED="$STARTED $service" ;;
        esac
        docker start "${DATABASE[$service]}" > /dev/null || stop "không bật lại được container $service, xem lỗi Docker ở trên"
    done
    until databases_answer 2> /dev/null; do # đang khởi động thì lỗi nào cũng là thường, chỉ lần hỏi cuối mới để lộ ra
        [ "$SECONDS" -lt "$deadline" ] || databases_answer || stop "đợi $DB_LIMIT giây mà $WHY"
        sleep 2
    done
    # Đòi khoá ngoại nhiều hơn số bảng, lúc bình thường là gần gấp đôi: `pg_restore` dựng chúng sau cùng, nên đứt giữa chừng thì mốc đã
    # có mà nhiều bảng còn trống, khoá ngoại chỉ còn vài cái của những bảng không có trong bản sao.
    at=$(ask_postgres "SELECT version_num FROM alembic_version WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)") \
        && [ -n "$at" ] \
        || stop "không đọc được mốc lược đồ của CSDL, hoặc nó đang khôi phục dở dang. Chưa ai khôi phục nó thì đừng khôi phục: xem lỗi ở trên rồi chạy lại đúng lệnh này. Đang khôi phục dở thì làm cho xong bằng lệnh ở RUNBOOK §8.1, Step 3"
    parents=$(git grep -hEA3 '^down_revision *[:=]' "$TARGET" -- Backend_FastAPI/alembic/versions) || stop "không đọc được các migration của bản $TARGET từ git"
    # Mốc ấy là cha của một migration có trong bản đích, tức là migration đó chưa chạy. `-A3`: danh sách cha có khi trải nhiều dòng.
    for head in $at; do
        case "$parents" in
            *[\"\']"$head"[\"\']*) stop "CSDL đang ở mốc $head, còn thiếu migration của bản $TARGET. Muốn ở bản cũ hơn thì chạy to-old bằng tag của lượt đã đưa bản ấy lên, pre-${TARGET:0:8}-from-…; muốn lên bản ấy thì phải deploy" ;;
        esac
    done
}

# rebuild_nginx <thư mục có nginx/ của bản mới>: dựng lại ảnh nginx của bản mới, dưới tag giữ bản mới, rồi đổi `image` sang nó. Hỏng thì
# `image` còn nguyên. Dựng bằng Compose như lượt deploy: máy chủ chưa chắc có phần bổ trợ mà `docker build` cần.
rebuild_nginx() {
    local tree="$PWD" rc=0 built
    printf 'services:\n  nginx:\n    image: qlts-nginx:%s\n    build: ./nginx\n' "$NEW_TAG" > "$1/docker-compose.yml" && cd -- "$1" || return 1
    step docker compose -f docker-compose.yml build nginx || rc=1
    cd -- "$tree" && [ "$rc" = 0 ] && built=$(docker image inspect -f '{{.Id}}' "qlts-nginx:$NEW_TAG") && image="$built"
}

# Chọn ảnh nginx để giữ cho bản mới. `image` lúc vào là ảnh marker ghi. Nó đã mất, hay được dựng từ một `nginx/` có sửa tay trên máy này, thì
# dựng lại từ `nginx/` của đúng bản ấy trong git: lúc về lại, `nginx-apply.sh` chỉ nhận ảnh khớp với phần đó. Không giữ ảnh đang chạy thay cho
# ảnh đã mất, vì nó có thể dựng từ cây của một bản khác.
#
# Ảnh còn trên máy thì không lỗi nào ở đây được chặn `to-old`: đó là đường cấp cứu. Không so được cũng vẫn giữ ảnh ấy, chỉ báo trước.
# Phép so cần ảnh nền mới thấy tệp thừa, mà ảnh nền ấy có thể đã bị dọn: lấy lại nó trước, đợi mạng tối đa một phút.
keep_nginx() {
    local sources="$OPS/$NEW_TAG/nginx-build" rc=0
    rm -rf -- "$sources" && mkdir -- "$sources" && git archive "$NEW_SHA" nginx/ | tar -x -C "$sources" || rc=1
    if ! docker image inspect "$image" > /dev/null 2>&1; then
        echo "Ảnh nginx mà marker ghi không còn trên máy: đang dựng lại nó từ nginx/ của bản $NEW_SHA"
        [ "$rc" != 0 ] || rebuild_nginx "$sources" || true
        return 0
    fi
    if [ "$rc" = 0 ]; then
        QLTS_NGINX_DOCKERFILE="$sources/nginx/Dockerfile" QLTS_NGINX_NEN_NGAN_SACH=60 step bash scripts/nginx-anh-nen.sh chuan-bi || true
        step bash scripts/nginx-apply.sh --so-anh "$image" "$sources/nginx" || rc=$?
    fi
    case "$rc" in
        0) ;;
        10)
            echo "Ảnh nginx của bản mới không khớp nginx/ của nó trong git, chỗ lệch ở trên: có phần sửa tay trên máy này. Giữ một ảnh dựng lại từ git, phần sửa tay ấy KHÔNG theo sang" >&2
            rebuild_nginx "$sources" || echo "Không dựng lại được, nên giữ ảnh cũ: to-new sẽ từ chối nó" >&2
            ;;
        *) echo "Không so được ảnh nginx của bản mới với nginx/ của nó trong git, lý do ở trên. Vẫn giữ ảnh ấy, nhưng to-new có thể từ chối nó" >&2 ;;
    esac
}

# Giữ bản MỚI trước khi rời nó, như deploy.sh Step 3b giữ bản cũ: gắn tag riêng cho cả năm ảnh rồi ghi bản kê cùng khuôn. Tới lúc
# cần mới đi tìm thì có thể không còn: ảnh hết tên, hết container là Docker gỡ ngay.
keep_new() {
    local service image
    mkdir -p -- "$OPS/$NEW_TAG" || stop "không tạo được $OPS/$NEW_TAG"
    printf '# schema-version\t2\n# scope\tLOCAL-ONLY\n# git-rev\t%s\n# created\t%s\n# marker\t%s\n' \
        "$NEW_SHA" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$MARKER" > "$NEW_MANIFEST.part"
    for service in $APP_SERVICES nginx; do
        image=$(field "$service" 2 "$MARKER")
        [ "$service" != nginx ] || keep_nginx
        docker tag "$image" "qlts-$service:$NEW_TAG" \
            || stop "không giữ được ảnh $service của bản mới ('$image'), nên lùi rồi thì không về lại được. Vẫn muốn lùi thì đổi tên $MARKER rồi chạy lại"
        printf '%s\t%s\t%s\tqlts-%s:%s\tPENDING_DIGEST\n' "$service" "$(field "$service" 3 "$MARKER")" "$image" "$service" "$NEW_TAG" >> "$NEW_MANIFEST.part"
    done
    sync -- "$NEW_MANIFEST.part" && mv -- "$NEW_MANIFEST.part" "$NEW_MANIFEST" || stop "không ghi được $NEW_MANIFEST"
}

# switch_to <tag> <bản kê>: đưa máy về bản đích.
switch_to() {
    local plan="rollback_plan_$1.txt" nginx_image nginx_cid rc=0
    export QLTS_ROLLBACK_TAG="$1" QLTS_ROLLBACK_MANIFEST="$2" QLTS_ROLLBACK_LOCAL_ONLY=1

    # Step 1: kiểm tài sản, lập kế hoạch, lấy sẵn thứ các bước sau cần. CHƯA đổi bản nào. Kế hoạch lập lại mỗi lượt: `plan` không ghi
    # đè, mà máy tắt giữa lúc lập thì còn một kế hoạch dở, `apply` từ chối nó mãi.
    step bash scripts/rollback-preflight.sh || exit 1
    rm -f -- "$plan" "$plan.sha256" && step bash scripts/rollback-up.sh plan || exit 1
    nginx_image=$(field nginx 3 "$2")
    [ -n "$nginx_image" ] || stop "bản kê $2 không có ảnh nginx"
    # Đợi tới Step 3 mới biết thiếu ảnh nền của bản đích thì bốn dịch vụ ứng dụng đã bị thay.
    step bash scripts/nginx-anh-nen.sh chuan-bi || exit 1
    # Cũng vậy với ảnh nginx được dựng từ một `nginx/` có sửa tay: Step 3 từ chối nó, chạy lại bao nhiêu lần cũng thế. Đây là chính phép so ấy.
    step bash scripts/nginx-apply.sh --so-anh "$nginx_image" nginx || rc=$?
    case "$rc $ACTION" in
        "0 "*) ;;
        "10 to-old") stop "ảnh nginx của bản $TARGET không khớp nginx/ của nó trong git, chỗ lệch ở trên, nên script này không về bản ấy được. Ở lại bản mới, đang dở thì chạy to-new, rồi báo owner" ;;
        "10 to-new") stop "ảnh nginx giữ cho bản $TARGET không khớp nginx/ của nó trong git, chỗ lệch ở trên. Về trọn bản cũ bằng to-old, rồi deploy lại bản ấy" ;;
        *) stop "không so được ảnh nginx của bản $TARGET với nginx/ của nó trong git, lý do ở trên. Sửa xong thì chạy lại đúng lệnh này" ;;
    esac
    databases_ready
    remove_created

    # Step 2: bốn dịch vụ ứng dụng. Từ đây tới hết Step 3 có lúc trang web chưa vào được.
    echo "$(date -u +%Y%m%dT%H%M%SZ) $OLD_TAG" > "$LAST_SWITCH.part" && sync -- "$LAST_SWITCH.part" && mv -T -- "$LAST_SWITCH.part" "$LAST_SWITCH" \
        || stop "không ghi được $LAST_SWITCH"
    CHANGED=1
    step bash scripts/rollback-up.sh apply --no-deps || exit 1
    # nginx chỉ hỏi địa chỉ backend / frontend lúc nó khởi động, mà Step 3 chỉ dựng lại nginx khi ảnh khác. Không áp cấu hình
    # nào ở đây; lệnh này hỏng thì Step 3 đo ra. Không có nginx nào đang chạy thì Step 3 tạo mới.
    nginx_cid=$("${COMPOSE[@]}" ps -q nginx)
    if [ -n "$nginx_cid" ] && ! pages_ok; then
        echo "Khởi động lại nginx để nó hỏi lại địa chỉ ứng dụng"
        docker restart -t 10 "$nginx_cid" >/dev/null || echo "không khởi động lại được nginx" >&2
    fi

    # Step 3: nginx.
    QLTS_NGINX_ANH_GHIM="$nginx_image" step bash scripts/nginx-apply.sh "$DOMAIN" || exit 1

    # Step 4: ghi marker. Step 2 chưa ghi được ("marker CHƯA ghi" là đúng) khi nginx còn ảnh kia. Lệnh này trả 0 cả khi marker
    # CHƯA ghi; `at_target` ở cuối script đo lại.
    step bash scripts/rollback-up.sh apply --no-deps || exit 1
}

if at_target; then
    databases_ready
    remove_created
else
    # Phiên deploy đứt giữa migration thì lệnh alembic của nó vẫn chạy tiếp. Đưa ứng dụng lên lúc này là cho mã cũ ghi vào lược đồ
    # đang đổi dở.
    oneoff=$(containers '--format={{.Names}}: {{.Command}}, {{.RunningFor}}' True backend) || stop "không hỏi được Docker có migration nào còn chạy"
    [ -z "$oneoff" ] || stop "backend còn lệnh chạy một lần: $oneoff. Có chữ alembic hay docker-entrypoint.sh thì nó có thể đang chạy migration: chờ nó xong rồi chạy lại, đừng giết nó, cách nhận ra ở RUNBOOK §8.5. Là lệnh khác thì hỏi người mở nó, rồi dừng nó bằng docker stop"

    at=""
    [ ! -f "$MARKER" ] || at=$(marker_sha "$MARKER")
    case "$at" in
        "" | "$OLD_SHA" | "$NEW_SHA") ;;
        # Lấy nhầm tag. Đi tiếp thì bản đang chạy không được giữ lại, mà bản cũ kia cũng chưa chắc đã chạy thử với lược đồ này.
        *) stop "máy đang ở bản $at, không phải bản nào của tag $OLD_TAG. Dùng tag của lượt deploy đã đưa bản ấy lên: pre-${at:0:8}-from-…" ;;
    esac
    # Marker chưa nói hết: một lượt deploy sau tag này có thể đã chạy migration hay đã thay container rồi mới đỏ, mà marker vẫn ghi
    # bản trước nó. Lúc ấy dùng tag này là lùi hai bản một lúc.
    latest=$(latest_tag)
    # So hai bản, bỏ phần giờ: lượt deploy đầu đỏ, lượt sau đạt thì tag nào cũng đưa về đúng hai bản ấy.
    if [ "${OLD_TAG%-*}" != "${latest%-*}" ]; then
        [ -n "$at" ] && intact \
            || stop "máy không còn nguyên như marker ghi, nên chỉ nhận tag của lượt gần nhất: $latest. Chạy to-old bằng tag ấy là lùi xong lượt vừa dở; chỉ dùng $OLD_TAG khi còn muốn lùi xa hơn nữa"
        echo "Sau tag này còn lượt $latest: nó đã kịp chạy migration thì ba điều kiện của §8.5 phải đúng cho cả phần ấy" >&2
    fi
    if [ "$at" = "$NEW_SHA" ]; then
        keep_new
    elif [ "$ACTION" = to-old ] && [ ! -f "$NEW_MANIFEST" ]; then
        echo "Không giữ được ảnh của bản mới, vì marker không ghi nó đang chạy: lùi rồi thì chỉ về lại nó được bằng deploy" >&2
    fi
    if [ "$ACTION" = "to-old" ]; then
        switch_to "$OLD_TAG" "$OLD_MANIFEST"
    else
        [ -f "$NEW_MANIFEST" ] || stop "chưa lần nào giữ được ảnh của bản mới $NEW_SHA: nó chưa lên trọn lần nào, hoặc lúc rời nó marker đã mất hay hỏng. Chỉ về được bản cũ (to-old)"
        switch_to "$NEW_TAG" "$NEW_MANIFEST"
    fi
fi
# Đợi hết rồi mới đo: lần đợi ứng dụng có khi tới READY_LIMIT giây, thứ gì đo trước nó thì không nói được gì về lúc này. `steady_now` đứng cuối
# vì hai phép đo trước nó cũng mất vài giây: một dịch vụ khởi động lại đúng lúc ấy thì chưa phải là xong.
settled && app_ready && at_target && databases_answer && steady_now || stop "$WHY"
echo "HOÀN TẤT: trang web đang chạy trọn bản $TARGET"
