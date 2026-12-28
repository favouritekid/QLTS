#!/usr/bin/env bash
# =============================================================================
# rollback-keep-data.sh: đổi bản đang chạy mà GIỮ NGUYÊN dữ liệu
# =============================================================================
# Ba điều kiện để được dùng nằm ở RUNBOOK §8.5, đọc trước.
#
#   export QLTS_ROLLBACK_TAG=<tên thư mục trong /opt/qlts-ops/rollback>
#   bash scripts/rollback-keep-data.sh to-old         # về bản CŨ mà tag ấy ghi lại
#   bash scripts/rollback-keep-data.sh to-new         # về bản MỚI vừa rời (bản ở HEAD), bằng ảnh còn trên máy
#   bash scripts/rollback-keep-data.sh before-deploy  # trả tệp trên đĩa về HEAD, ngay trước khi deploy bản khác
#
# `to-old` và `to-new` chạy lại được từ MỌI chỗ dừng dở (bước đỏ, Docker treo, rớt mạng, tắt máy): mỗi lệnh tự đưa cả năm
# dịch vụ, thư mục `nginx/` và cờ migration về trọn một bản. Chỉ dòng `HOÀN TẤT` mới là xong: `ĐẠT` ở giữa là lời của từng
# script con.
#
# Script này chỉ xếp thứ tự và đo. Bốn dịch vụ ứng dụng và marker do `rollback-up.sh` đổi, nginx do `nginx-apply.sh` đổi.
# Không khôi phục CSDL, không `alembic downgrade`.
# =============================================================================
set -euo pipefail

# Chạy trong môi trường TRỐNG, chỉ nhận tag lùi. Biến còn sót trong cửa sổ lệnh (cờ migration cũ, tệp compose hay tệp env
# khác, tên cụm khác) thắng cả `.env.production` lẫn mặc định của các script con, nên không được lọt vào. Biến đánh dấu mang
# PID của chính script (`exec` giữ nguyên PID): giá trị cũ còn sót không bỏ qua được bước này, và mọi lệnh con của lượt này nhận
# ra được bằng dấu ấy, kể cả khi script đã chết.
if [ "${QLTS_KEEP_DATA_PID:-}" != "$$" ]; then
    exec env -i HOME="${HOME:-/root}" PATH="$PATH" QLTS_KEEP_DATA_PID="$$" QLTS_ROLLBACK_TAG="${QLTS_ROLLBACK_TAG:-}" bash "$0" "$@"
fi

# Không lệnh Docker nào được chạy vô hạn: nó treo mà script này đã chết thì nó vẫn giữ khoá, không lượt nào sau đó chạy được.
# `timeout` tách lệnh con thành nhóm riêng, sống tiếp khi script chết, nên hạn vẫn còn hiệu lực. Đừng đóng khoá cho lệnh con
# thay vì đặt hạn: khoá nhả trong khi nó còn đổi container thì lượt sau chạy chồng lên.
STEP_LIMIT=900  # giây cho một script con
STEP_GRACE=60   # từ TERM tới KILL, để script con kịp dọn thứ nó dựng
DOCKER_LIMIT=60 # giây cho một lệnh Docker gọi thẳng ở đây

OPS=/opt/qlts-ops/rollback
LOCK=/run/lock/qlts-deploy.lock
MARKER="$OPS/last-deploy.marker"
FLAG=RUN_MIGRATIONS_ON_STARTUP
COMPOSE=(docker compose -f docker-compose.yml --env-file .env.production --profile production)

CHANGED=0
INDEX_LOCKED="" # khác rỗng khi lượt này đang giữ `index.lock` của git, xem `prepare`
finish() {
    local rc=$?
    [ -z "$INDEX_LOCKED" ] || release_index
    [ "$rc" -ne 0 ] || return 0
    if [ "$CHANGED" = 0 ]; then
        echo "Lượt này CHƯA đổi gì." >&2
    else
        echo "CHƯA XONG: máy có thể đang ở giữa hai bản, đừng deploy. Muốn ở bản cũ thì chạy to-old, muốn ở bản mới thì chạy to-new: cả hai đều chạy được từ đây." >&2
    fi
}
trap finish EXIT
stop() { printf 'DỪNG: %s\n' "$1" >&2; exit 1; }
release_index() { rm -rf -- "$INDEX_NEXT" "$INDEX.lock"; INDEX_LOCKED=""; }

docker() { timeout -k 5 "$DOCKER_LIMIT" docker "$@" < /dev/null; }

# signal_run <PID của lượt, nhiều lượt thì a|b> <tín hiệu> [tên lệnh]: gửi cho mọi tiến trình mang dấu của lượt ấy, trừ chính
# script này. Đọc lại dấu ngay trước mỗi lần gửi: tiến trình thoát rồi thì số của nó có thể đã thuộc về một lệnh khác. Không gửi
# theo nhóm tiến trình: mỗi `timeout` nằm trong script con lập một nhóm riêng.
signal_run() {
    local mark="QLTS_KEEP_DATA_PID=($1)" file pid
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
    signal_run "$$" KILL
    [ "$rc" -eq 0 ] || [ $((SECONDS - started)) -lt "$STEP_LIMIT" ] || echo "Quá $STEP_LIMIT giây mà chưa xong, đã dừng: $*" >&2
    return "$rc"
}
# Rớt mạng thì khác: script này chết còn bước đang chạy thì chưa, lượt sau gặp nó ở `lock_busy`.
interrupt() {
    trap '' INT TERM
    if [ -n "$STEP_PID" ]; then
        echo "Đang dừng bước đang chạy, tối đa $STEP_GRACE giây" >&2
        kill "$STEP_PID" 2>/dev/null || true
        wait "$STEP_PID" || true
    fi
    signal_run "$$" KILL
    exit 130
}
trap interrupt INT TERM

ACTION="${1:-}"
[ "$#" -eq 1 ] || ACTION=""
case "$ACTION" in
    to-old | to-new | before-deploy) ;;
    *) stop "cách dùng: QLTS_ROLLBACK_TAG=<tag lùi> bash scripts/rollback-keep-data.sh to-old | to-new | before-deploy" ;;
esac
cd "$(dirname "$0")/.."

# Khoá bận. Còn một lượt đang sống, deploy hay đổi bản, thì chỉ bảo chờ: giết nó hỏng nặng hơn là đợi. Chỉ còn bước cuối của một
# lượt đã chết thì đợi nó tự xong, quá hạn thì dừng nó như Ctrl-C vẫn làm, rồi lấy khoá đi tiếp: `to-old`, `to-new` về trọn một
# bản được từ mọi chỗ dở dang. Không đưa lệnh `kill` cho người trực gõ: tới lúc gõ, số tiến trình có thể đã thuộc về lệnh khác.
lock_busy() {
    local pid pids owner dead="" holders="" state=dead signal
    exec 9>&-
    pids=$(find /proc/[0-9]*/fd -lname "$LOCK" 2>/dev/null | cut -d/ -f3 | sort -un | tr '\n' ' ') || true
    for pid in $pids; do
        owner=$(grep -az '^QLTS_KEEP_DATA_PID=' "/proc/$pid/environ" 2>/dev/null | tr -d '\0') || owner=""
        if [ -z "$owner" ]; then
            # Lệnh con ngắn vừa thoát cũng không còn gì để đọc: chỉ ai CÒN giữ khoá mới là lệnh lạ.
            [ -n "$(find "/proc/$pid/fd" -lname "$LOCK" 2>/dev/null)" ] || continue
            state=foreign
        elif [ "$state" = dead ] && [[ " $pids" == *" ${owner#*=} "* ]]; then
            state=alive
        fi
        holders="$holders $pid"
        dead="$dead${dead:+|}${owner#*=}"
    done
    if [ -n "$holders" ]; then
        echo "Đang giữ khoá (PID, đã chạy bao lâu, lệnh):" >&2
        ps -o pid= -o etime= -o args= -p "${holders# }" 2>/dev/null | cut -c1-200 >&2 || true
        case "$state" in
            foreign) stop "đang có lượt deploy hoặc một lệnh vận hành khác. Chờ nó xong rồi chạy lại, đừng giết nó" ;;
            alive) stop "một lượt đổi bản khác đang chạy. Chờ nó xong rồi chạy lại" ;;
        esac
        [ "$ACTION" != before-deploy ] || stop "lượt đổi bản trước đã chết mà bước cuối của nó còn chạy. Chạy to-old hoặc to-new tới dòng HOÀN TẤT trước"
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

# Cùng khoá với deploy.sh, giữ tới khi script này thoát: ba script con không tự giữ khoá nào.
exec 9>> "$LOCK"
flock -n 9 || lock_busy

# Khoá trên đang ở trong tay nên không lượt nào khác còn sống: thư mục tạm, và `index.lock` mang tên script này, là của một lượt
# đã chết. Dọn riêng từng thứ: người trực có thể đã xoá tay tệp khoá.
INDEX=$(git rev-parse --absolute-git-dir)/index
INDEX_MARK=rollback-keep-data.sh
INDEX_NEXT="$INDEX.$INDEX_MARK" # thư mục tạm: `index` và `nginx/` của bản đích
rm -rf -- "$INDEX_NEXT"
! grep -qsxF "$INDEX_MARK" "$INDEX.lock" || rm -f -- "$INDEX.lock"

OLD_TAG="${QLTS_ROLLBACK_TAG:-}"
[ -n "$OLD_TAG" ] || stop "chưa export QLTS_ROLLBACK_TAG (tên thư mục trong $OPS)"
OLD_MANIFEST="$OPS/$OLD_TAG/rollback_manifest_$OLD_TAG.txt"
[ -f "$OLD_MANIFEST" ] || stop "không có bản kê $OLD_MANIFEST"
APP_SERVICES=$(awk -F'\t' '/^#/ || !NF || $1 == "nginx" {next} {printf "%s ", $1}' "$OLD_MANIFEST")
[ -n "$APP_SERVICES" ] || stop "bản kê $OLD_MANIFEST không có dịch vụ ứng dụng nào"
OLD_SHA=$(field "# git-rev" 2 "$OLD_MANIFEST")
NEW_SHA=$(git rev-parse HEAD)
git cat-file -e "$OLD_SHA^{commit}" || stop "bản kê ghi git-rev '$OLD_SHA', không phải commit nào của kho này"
[ "$OLD_SHA" != "$NEW_SHA" ] || stop "tag $OLD_TAG ghi đúng bản đang ở HEAD, không phải bản cũ"

# Đọc tên miền trong một shell con: `source` thẳng vào đây thì biến khác của tệp đổi được cách các script con chạy.
DOMAIN=$(set +eu; . ./.env.production; printf %s "${DOMAIN:-}")
[ -n "$DOMAIN" ] || stop ".env.production thiếu DOMAIN"

# Cụm được chọn bằng biến của cửa sổ lệnh thì tới đây biến ấy đã bị bỏ, và Compose nhìn sang một cụm trống. Hỏi postgres vì
# không lượt đổi bản nào đụng tới nó; nginx thì có thể đang không còn container nào.
POSTGRES=$("${COMPOSE[@]}" ps -aq postgres) || stop "Docker báo lỗi, hoặc không trả lời trong $DOCKER_LIMIT giây. Xem \`systemctl status docker\`"
[ -n "$POSTGRES" ] || stop "không thấy container postgres nào trong cụm Compose mặc định của thư mục này. Cụm thật đang được chọn bằng COMPOSE_PROJECT_NAME, DOCKER_HOST hay DOCKER_CONTEXT?"

# `nginx/` phải không có gì nằm ngoài hai bản này: `prepare` thay cả cây lẫn phần đã `git add`. Xét RIÊNG hai nơi: sửa,
# `git add`, rồi trả cây về như cũ thì `git diff HEAD` không thấy gì. Xét TỪNG TỆP: lượt trước dừng dở thì mỗi tệp đang ở một
# trong hai bản. Git ghi tệp trước, ghi index sau, nên tắt máy giữa hai việc thì tệp chỉ có ở một bản còn nằm lại như tệp
# ngoài git. Tệp THIẾU (`d`) thì không có gì để mất: tắt máy ngay sau khi `prepare` dời thư mục đi là thiếu hết.
check_nginx_tree() {
    local where vs_new vs_old lost file blob
    for where in "" --cached; do
        vs_new=$(git diff $where --no-renames --diff-filter=d --name-only "$NEW_SHA" -- nginx/) || stop "không so được nginx/ với $NEW_SHA"
        vs_old=$(git diff $where --no-renames --diff-filter=d --name-only "$OLD_SHA" -- nginx/) || stop "không so được nginx/ với $OLD_SHA"
        lost=$(comm -12 <(sort <<< "$vs_new") <(sort <<< "$vs_old") | sed '/^$/d')
        [ -z "$lost" ] || stop "nginx/ có phần sửa tay chưa commit${where:+ (đã git add)}: $lost"
    done
    lost=$(git ls-files --others -- nginx/) || stop "không liệt kê được tệp ngoài git trong nginx/"
    while IFS= read -r file; do
        [ -n "$file" ] || continue
        blob=$(git hash-object -- "$file") || stop "không đọc được $file"
        case " $(git rev-parse -q --verify "$NEW_SHA:$file") $(git rev-parse -q --verify "$OLD_SHA:$file") " in
            *" $blob "*) ;;
            *) stop "nginx/ có tệp ngoài git: $file" ;;
        esac
    done <<< "$lost"
}

# nginx_at <bản>: `nginx/` đúng y bản ấy chưa, cả cây, cả phần đã `git add`, và không tệp nào ngoài git.
nginx_at() {
    local others
    git diff --quiet "$1" -- nginx/ && git diff --cached --quiet "$1" -- nginx/ && others=$(git ls-files --others -- nginx/) && [ -z "$others" ]
}

# marker_sha <tệp>: bản mà marker ghi, rỗng khi marker hỏng khuôn. Cùng luật với Step 3b của deploy.sh: dễ hơn thì
# `before-deploy` báo HOÀN TẤT rồi deploy lại dừng.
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

# Cờ migration mà backend ĐANG CHẠY mang. Biến được nướng vào container lúc TẠO, nên cờ trong tệp nói gì cũng không đổi được nó,
# kể cả khi container ấy khởi động lại.
running_flag() {
    local cid
    cid=$("${COMPOSE[@]}" ps -q backend) && [ -n "$cid" ] || return 0
    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$cid" | sed -n "s/^$FLAG=//p"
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

# files_at <bản> <giá trị cờ>: tệp trên đĩa đã đúng bản ấy chưa. Chưa thì WHY nói chỗ đầu tiên.
files_at() {
    nginx_at "$1" || { WHY="nginx/ còn khác $1"; return 1; }
    [ "$(grep "^$FLAG=" .env.production)" = "$FLAG=$2" ] || { WHY="$FLAG trong .env.production còn khác $2"; return 1; }
}

# Máy đang CHẠY trọn bản đích chưa: năm container và marker, cờ trong backend đang chạy, trang web. Chưa thì WHY nói chỗ đầu tiên.
at_target() {
    [ "$(running_sha)" = "$TARGET" ] || { WHY="năm dịch vụ và marker chưa ở trọn bản $TARGET, xem dòng 'marker CHƯA ghi' nếu có ở trên"; return 1; }
    [ "$(running_flag)" = "$TARGET_FLAG" ] || { WHY="backend đang chạy với $FLAG khác $TARGET_FLAG"; return 1; }
    pages_ok
}

# prepare <bản> <giá trị cờ>: ba thứ phải đúng trước lần `up` kế tiếp, của script này hay của deploy.sh. Chưa đụng container
# nào đang chạy.
#   * `nginx/`: cổng nội dung của `nginx-apply.sh` so ảnh nginx với cây này. Lấy bản đích ra một chỗ riêng, kiểm lại (lập kế
#     hoạch mất cả phút), rồi tráo bằng hai lần đổi tên. Không ghi thẳng lên cây đang có: ai lưu tệp trước lần đổi tên thứ nhất
#     thì phần ấy theo thư mục cũ sang chỗ cất, ai lưu vào giữa hai lần thì lần thứ hai bị từ chối. Tệp chỉ có ở bản kia cũng
#     không sót lại (`git restore` chỉ xoá tệp nó đang biết). Đẩy xuống đĩa TRƯỚC khi đổi tên: mất điện thì tên mới còn mà tệp
#     rỗng ruột, lượt sau tưởng đó là phần sửa tay.
#   * Phần đã `git add` thì không dời đi được như thế, nên giữ khoá index của git từ trước lần kiểm ấy tới khi đặt xong index mới,
#     đúng giao thức của git: `git add` của người khác bị từ chối, thay vì chen vào giữa rồi bị index mới đè mất.
#   * Cờ migration: ảnh cũ không biết mốc lược đồ mới, để nó tự chạy migration thì nó dừng ngay, lặp mãi, cả trang web mất.
#     Ghi vào TỆP: thiếu trong tệp thì lần `up` sau dựng lại backend không có cờ.
#   * Container đã tạo mà chưa chạy: Compose bị ngắt giữa lúc thay container thì để lại một cái như thế. Lần sau Compose 5.8.1
#     giữ nó, không khởi động, rồi báo đỏ, chạy lại bao nhiêu lần cũng vậy. Container đã DỪNG thì để yên: sau một migration đỏ,
#     deploy.sh cần đúng ba container ấy để đi tiếp.
# `nginx/` trước: trả về HEAD mà dừng giữa chừng thì cờ false còn sót không làm hỏng lượt deploy sau, `nginx/` cũ thì có.
prepare() {
    local line kept stuck
    line=$(grep "^$FLAG=" .env.production) || line=""
    case "$line" in
        "" | "$FLAG=true" | "$FLAG=false") ;;
        *) stop ".env.production phải có nhiều nhất MỘT dòng $FLAG, giá trị true hoặc false" ;;
    esac
    if ! nginx_at "$1"; then
        (set -C && echo "$INDEX_MARK" > "$INDEX.lock") 2>/dev/null || stop "không giữ được $INDEX.lock: một lệnh git đang chạy, hoặc đã bị ngắt giữa chừng. Chắc không còn lệnh git nào thì xoá tệp ấy rồi chạy lại"
        INDEX_LOCKED=1
        mkdir -- "$INDEX_NEXT" && cp -p -- "$INDEX" "$INDEX_NEXT/index" || stop "không tạo được $INDEX_NEXT"
        (umask 022 && GIT_INDEX_FILE="$INDEX_NEXT/index" git --work-tree="$INDEX_NEXT" restore --source="$1" --staged --worktree -- nginx/) || stop "không lấy được nginx/ của $1, xem lỗi git ở trên"
        sync -f -- "$INDEX_NEXT" || stop "không đẩy được nginx/ của $1 xuống đĩa"
        check_nginx_tree
        kept="$OPS/nginx-$(date -u +%Y%m%dT%H%M%SZ)-$$"
        mkdir -- "$kept" || stop "không tạo được $kept"
        echo "Cất nginx/ hiện có vào $kept"
        CHANGED=1
        [ ! -e nginx ] || mv -T -- nginx "$kept/nginx" || stop "không dời được nginx/ sang $kept"
        mv -T -- "$INDEX_NEXT/nginx" nginx || stop "không đặt được nginx/ mới: có người vừa ghi vào đúng chỗ ấy"
        mv -T -- "$INDEX_NEXT/index" "$INDEX" || stop "không đặt được index mới của git"
        release_index
    fi
    CHANGED=1
    sed -i "s/^$FLAG=.*\$/$FLAG=$2/" .env.production
    [ -n "$line" ] || printf '\n%s=%s\n' "$FLAG" "$2" >> .env.production
    files_at "$1" "$2" || stop "$WHY"
    # shellcheck disable=SC2086
    stuck=$("${COMPOSE[@]}" ps -aq --status created $APP_SERVICES nginx) || stop "không hỏi được Docker có container nào tạo dở"
    # shellcheck disable=SC2086
    [ -z "$stuck" ] || docker rm $stuck || stop "không bỏ được container tạo dở, xem lỗi Docker ở trên"
}

# switch_to <tag> <bản kê>: đưa máy về bản đích.
switch_to() {
    local plan="rollback_plan_$1.txt" nginx_image nginx_cid left="$MARKER.stale-$(date -u +%Y%m%dT%H%M%SZ)-$$"
    export QLTS_ROLLBACK_TAG="$1" QLTS_ROLLBACK_MANIFEST="$2" QLTS_ROLLBACK_LOCAL_ONLY=1

    # Step 1: kiểm tài sản + lập kế hoạch. CHƯA đổi gì. `plan` không ghi đè nên có tệp rồi thì dùng lại; `apply` tự kiểm ảnh
    # và G4 lần nữa. Dừng giữa lúc lập thì còn một kế hoạch dở mà `apply` luôn từ chối ⇒ bắt ngay ở đây.
    step bash scripts/rollback-preflight.sh || exit 1
    [ -e "$plan" ] || [ -e "$plan.sha256" ] || step bash scripts/rollback-up.sh plan || exit 1
    [ -f "$plan" ] && [ -f "$plan.sha256" ] && [ "$(sha256sum < "$plan" | awk '{print $1}')" = "$(cat "$plan.sha256")" ] \
        || stop "kế hoạch $plan ghi dở hoặc bị sửa. Xoá nó và $plan.sha256 rồi chạy lại"
    nginx_image=$(field nginx 3 "$2")
    [ -n "$nginx_image" ] || stop "bản kê $2 không có ảnh nginx"

    # Step 2: tệp trên đĩa và container tạo dở.
    prepare "$TARGET" "$TARGET_FLAG"

    # Step 3: bốn dịch vụ ứng dụng. Từ đây tới hết Step 4 có lúc trang web chưa vào được.
    # Chép marker ra trước: hai bản dùng chung một ảnh nginx thì ngay lần `apply` này cả năm ảnh đã khớp bản đích, và marker của
    # bản đang rời bị ghi đè chứ không được đổi tên. Mất nó thì `to-new` không còn biết dựng lại bản mới từ ảnh nào.
    [ ! -f "$MARKER" ] || { cp -p -- "$MARKER" "$left" && sync -- "$left"; } || stop "không chép được $MARKER sang $left"
    step bash scripts/rollback-up.sh apply || exit 1
    # nginx chỉ hỏi địa chỉ backend / frontend lúc nó khởi động, mà Step 4 chỉ dựng lại nginx khi ảnh khác. Không áp cấu hình
    # nào ở đây; lệnh này hỏng thì Step 4 đo ra. Không có nginx nào đang chạy thì Step 4 tạo mới.
    nginx_cid=$("${COMPOSE[@]}" ps -q nginx)
    if [ -n "$nginx_cid" ] && ! pages_ok; then
        echo "Khởi động lại nginx để nó hỏi lại địa chỉ ứng dụng"
        docker restart -t 10 "$nginx_cid" >/dev/null || echo "không khởi động lại được nginx" >&2
    fi

    # Step 4: nginx.
    QLTS_NGINX_ANH_GHIM="$nginx_image" step bash scripts/nginx-apply.sh "$DOMAIN" || exit 1

    # Step 5: ghi marker. Step 3 chưa ghi được ("marker CHƯA ghi" là đúng) khi nginx còn ảnh kia. Lệnh này trả 0 cả khi marker
    # CHƯA ghi; `at_target` ở cuối script đo lại.
    step bash scripts/rollback-up.sh apply --no-deps || exit 1
}

# has_image <mã ảnh>: ảnh còn trên máy không. Chỉ nói "không" khi Docker trả lời được danh sách ảnh: Docker treo mà coi như mất
# ảnh thì `newest_marker` bỏ qua bộ ảnh đúng và lấy bộ đời trước.
has_image() {
    local all
    ! docker image inspect "$1" > /dev/null 2>&1 || return 0
    all=$(docker image ls -aq --no-trunc) && [[ "$all" != *"$1"* ]] || stop "không hỏi được Docker ảnh $1 còn trên máy không"
    return 1
}

# Marker để dựng lại bản MỚI: `rollback-up.sh` đổi tên marker cũ thành `.stale-…`, `switch_to` chép ra một bản cũng mang tên ấy. Lấy
# bản mới nhất theo giờ ghi BÊN TRONG: tên tệp không nói được giờ (đổi tên bằng tay thì là `.stale-tay`). Bản hỏng khuôn hay mất
# ảnh thì bỏ qua, không để nó che bản tốt phía sau.
newest_marker() {
    local marker service image at best="" best_at=""
    for marker in "$MARKER" "$MARKER".stale-*; do
        grep -qsF "$NEW_SHA" "$marker" || continue
        [ "$(marker_sha "$marker")" = "$NEW_SHA" ] || { echo "Bỏ qua $marker: hỏng khuôn" >&2; continue; }
        for service in $APP_SERVICES nginx; do
            image=$(field "$service" 2 "$marker")
            [ -n "$image" ] || { echo "Bỏ qua $marker: không ghi ảnh của $service" >&2; continue 2; }
            has_image "$image" || { echo "Bỏ qua $marker: ảnh của $service không còn trên máy" >&2; continue 2; }
        done
        at=$(field "# deployed-at" 2 "$marker")
        [[ "$at" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || at=""
        [ -n "$best" ] && [[ ! "$at" > "$best_at" ]] || { best="$marker" best_at="$at"; }
    done
    printf %s "$best"
}

# Dựng bản kê cho bản MỚI, cùng khuôn bản kê deploy.sh ghi. Đặt NEW_TAG, NEW_MANIFEST.
make_new_manifest() {
    local source service image
    source=$(newest_marker) || exit 1
    [ -n "$source" ] || stop "không marker nào ghi bản $NEW_SHA mà còn đủ năm ảnh trên máy: chỉ về được bản cũ (to-old)"
    NEW_TAG="to-new-$(date -u +%Y%m%dT%H%M%SZ)-$$"
    NEW_MANIFEST="$OPS/$NEW_TAG/rollback_manifest_$NEW_TAG.txt"
    mkdir -- "$OPS/$NEW_TAG" || stop "không tạo được $OPS/$NEW_TAG"
    printf '# schema-version\t2\n# scope\tLOCAL-ONLY\n# git-rev\t%s\n# target-rev\t%s\n# created\t%s\n# marker\t%s\n' \
        "$NEW_SHA" "$OLD_SHA" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$source" > "$NEW_MANIFEST"
    for service in $APP_SERVICES nginx; do
        image=$(field "$service" 2 "$source")
        docker tag "$image" "qlts-$service:$NEW_TAG" || stop "không gắn được tag cho ảnh bản mới của $service ($image)"
        printf '%s\t%s\t%s\tqlts-%s:%s\tPENDING_DIGEST\n' "$service" "$(field "$service" 3 "$source")" "$image" "$service" "$NEW_TAG" >> "$NEW_MANIFEST"
    done
}

check_nginx_tree

if [ "$ACTION" = "before-deploy" ]; then
    RUNNING=$(running_sha)
    [ -n "$RUNNING" ] || stop "năm dịch vụ chưa ở trọn một bản nên deploy.sh sẽ dừng. Chạy to-old hoặc to-new tới dòng HOÀN TẤT trước"
    prepare "$NEW_SHA" true
    # Trang web hỏng thì không chặn: deploy bản đã sửa chính là cách chữa. Nhưng phải nói ra.
    pages_ok && WHY="trang web vào được" || WHY="nhưng TRANG WEB ĐANG HỎNG: $WHY"
    echo "HOÀN TẤT: deploy được rồi. Tệp trên đĩa đã về HEAD. Năm dịch vụ đang ở trọn bản $RUNNING, $WHY"
    exit 0
fi

if [ "$ACTION" = "to-old" ]; then TARGET="$OLD_SHA" TARGET_FLAG=false; else TARGET="$NEW_SHA" TARGET_FLAG=true; fi
if at_target; then
    prepare "$TARGET" "$TARGET_FLAG"
elif [ "$ACTION" = "to-old" ]; then
    switch_to "$OLD_TAG" "$OLD_MANIFEST"
else
    make_new_manifest
    switch_to "$NEW_TAG" "$NEW_MANIFEST"
fi
at_target && files_at "$TARGET" "$TARGET_FLAG" || stop "$WHY"
echo "HOÀN TẤT: trang web đang chạy trọn bản $TARGET"
