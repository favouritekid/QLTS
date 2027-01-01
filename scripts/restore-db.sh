#!/usr/bin/env bash
# =============================================================================
# restore-db.sh: đưa CSDL về đúng một bản sao, sau khi người trực đã thấy mọi ghi sẽ mất
# =============================================================================
# Dùng ở RUNBOOK §8.1 Step 3, diễn tập ở §5.5. Dừng backend, celery-worker và celery-beat trước.
#
#   bash scripts/restore-db.sh check <bản sao>          # chụp CSDL đang có, kể từng bảng sẽ mất bao nhiêu dòng, in mã xác nhận
#   bash scripts/restore-db.sh restore <bản sao> <mã>   # khôi phục, chỉ khi CSDL vẫn đúng như lúc check
#   bash scripts/restore-db.sh status                   # lượt khôi phục gần nhất đã xong chưa, hỏi từ cửa sổ nào cũng được
#
# <bản sao> là .dump (pg_dump -Fc) hay .sql; tệp .sql.gz thì gunzip -k trước. Làm với một CSDL khác của cùng postgres (diễn tập,
# hay tra lại một bản chụp) thì thêm tên CSDL ấy vào cuối cả ba lệnh; không có tên là CSDL chính.
#
# Đừng thay bằng `pg_restore --clean` hay `psql < bản sao`: bản mới đã thêm bảng có khoá ngoại trỏ vào một bảng cũ thì chúng
# không gỡ được bảng cũ ấy. Lệnh trước đi tiếp, để bảng ấy giữ nguyên dữ liệu đang có; lệnh sau dừng khi đã gỡ gần hết khoá
# ngoại và chỉ mục.
# =============================================================================
set -euo pipefail
export LC_ALL=C # sắp xếp và so theo từng byte
umask 077       # tệp nào ghi ra ở đây cũng có dữ liệu cá nhân

# Không lệnh Docker nào được chạy vô hạn: nó treo mà cửa sổ đã đóng thì nó vẫn giữ khoá, không lượt nào sau đó chạy được.
# Cả vòng hỏi lại không quá 5 phút: lần hỏi cuối bắt đầu muộn nhất ASK_PAUSE giây sau ASK_UNTIL.
ASK_LIMIT=60       # giây cho một câu hỏi
ASK_GRACE=5        # từ TERM tới KILL
ASK_PAUSE=5        # nghỉ giữa hai lần hỏi lại
ASK_UNTIL=230      # quá giây này thì thôi hỏi lại
LOCK_LIMIT=60      # giây đợi một bảng mà phiên khác đang giữ
DUMP_LIMIT=900     # giây cho một lần chụp CSDL hay đọc một bản sao
RESTORE_LIMIT=7200 # giây cho cả lượt khôi phục

OPS=/opt/qlts-ops/rollback
WORK=backups/.restore-db # tệp tạm, xoá khi thoát
COMPOSE=(docker compose -f docker-compose.yml --env-file .env.production)

stop() { printf 'DỪNG: %s\n' "$1" >&2; exit 1; }

docker() { timeout -k "$ASK_GRACE" "${LIMIT:-$ASK_LIMIT}" docker "$@"; }

# in_postgres <lệnh…>: chạy một lệnh của PostgreSQL trong container. Tài khoản và tên CSDL lấy từ chính container, nên cửa sổ
# nào cũng chạy được mà không phải nạp gì trước.
in_postgres() {
    # shellcheck disable=SC2016 # các biến trong nháy đơn là của container
    "${COMPOSE[@]}" exec -T -e PGAPPNAME="${APP:-restore-db}" -e RESTORE_DB="$DB" postgres \
        sh -c 'export PGUSER="${POSTGRES_USER:-qlts}" PGDATABASE="${RESTORE_DB:-${POSTGRES_DB:-qlts_production}}"; exec "$@"' sh "$@"
}

ask() { # ask <câu SQL…>
    local sql args=()
    for sql in "$@"; do args+=(-c "$sql"); done
    in_postgres psql -X -A -t -v ON_ERROR_STOP=1 "${args[@]}" < /dev/null
}

# verdict: lượt $RUN ra sao. $RUN là dấu của riêng nó, câu cuối trước COMMIT ghi dấu ấy vào chú thích của CSDL: mất kết nối sau
# khi PostgreSQL đã nhận COMMIT thì lệnh cũng đỏ mà CSDL đã khôi phục xong. $OLD là dấu có trước nó: còn thấy thì CSDL còn nguyên.
# Không phải dấu nào trong hai dấu ấy thì đã có một lượt khôi phục khác. So bằng md5 vì chú thích đang có có thể là chữ bất kỳ,
# hay để trống. Hai câu riêng, hỏi phiên TRƯỚC rồi mới hỏi dấu: không còn phiên nào thì dấu đọc sau đó là lời cuối.
MARK="md5(coalesce(shobj_description(oid, 'pg_database'), ''))"
THIS_DB="FROM pg_database WHERE datname = current_database()"
verdict() {
    local answer
    answer=$(ask "SELECT 'dang-chay' FROM pg_stat_activity WHERE application_name LIKE 'restore-db-%' LIMIT 1" \
        "SELECT CASE $MARK WHEN md5('$RUN') THEN 'xong' WHEN '$OLD' THEN 'nguyen' ELSE 'luot-khac' END $THIS_DB") || answer=khong-ro
    case "$answer" in
        *xong) echo xong ;;
        dang-chay*) echo dang-chay ;;
        *) echo "$answer" ;;
    esac
}

# conclude <câu trả lời>: chỉ `xong` mới thoát 0.
conclude() {
    echo "$1"
    case "$1" in
        xong) echo "KHÔI PHỤC XONG. Làm tiếp từ bước ngay sau bước khôi phục, hay từ bước còn dở"; exit 0 ;;
        nguyen) stop "KHÔI PHỤC ĐỎ, CSDL còn nguyên như trước. Sửa lỗi nó đã báo rồi chạy lại đúng lệnh ấy. Cửa sổ giữ khoá đã đóng lần nào thì làm lại TỪ ĐẦU: từ Step 0 của RUNBOOK §8.1, hay từ bước 0 mà deploy.sh in ra" ;;
        luot-khac) stop "CSDL KHÔNG phải của lượt này: một lượt KHÁC (khôi phục, deploy, đổi bản), hay ứng dụng bản mới được mở lại, đã đổi nó sau đó, hoặc không đọc được dấu vết của các lượt ấy. ĐỪNG làm tiếp dựa trên lượt này: hỏi người đã chạy lượt kia. Vẫn phải lùi thì làm lại từ Step 1 của RUNBOOK §8.1, hay từ bước 1 mà deploy.sh in ra, ngay trong cửa sổ đang giữ khoá này; bước ấy cũng dừng thì báo owner" ;;
        *) stop "CHƯA BIẾT đã khôi phục hay chưa: phiên khôi phục còn chạy, hoặc postgres không trả lời. ĐỪNG khôi phục lại, ĐỪNG mở ứng dụng: đợi rồi hỏi lại bằng $STATUS" ;;
    esac
}

# Ba dịch vụ ghi vào CSDL và mọi lệnh chạy một lần dựng từ chúng phải đang dừng: còn ghi thì mã xác nhận không đứng yên. Đây cũng
# là chỗ thấy được có người đã mở lại ứng dụng trong lúc khoá rảnh. Không hỏi bằng `compose ps`: nó bỏ qua container của
# `compose run`.
writers_stopped() {
    local cid project service names running=""
    cid=$("${COMPOSE[@]}" ps -q postgres) && [ -n "$cid" ] && project=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$cid") \
        || stop "không thấy container postgres nào đang chạy, hoặc Docker không trả lời"
    for service in backend celery-worker celery-beat; do
        names=$(docker ps --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$service" --format '{{.Names}}') \
            || stop "không hỏi được Docker $service đang chạy hay đang dừng"
        running="$running${names:+ ${names//$'\n'/ }}"
    done
    [ -z "$running" ] || stop "còn container ghi vào CSDL đang chạy:$running. Dừng backend, celery-worker và celery-beat bằng lệnh ở RUNBOOK §8.1 Step 3 rồi chạy lại; container chạy một lần thì có thể là migration, chờ nó xong, đừng giết. Đã dừng rồi mà nay lại chạy là có người vừa mở lại ứng dụng"
}

# rows <tên> <tệp SQL> <tên tệp để báo>: ghi ra $WORK/<tên>.rows mọi dòng dữ liệu "bảng<TAB>dòng ấy", đã sắp xếp, và ra
# $WORK/<tên>.columns các cột của từng bảng. Không so cả tệp SQL được: đầu tệp có một mã ngẫu nhiên, còn thứ tự dòng thì pg_dump không hứa.
# Tệp bị cụt vẫn chạy được như một tệp SQL, nên phải thấy dòng cuối của pg_dump; pg_restore cũng ghi dòng ấy.
rows() {
    [[ "$(tail -n 10 -- "$2")" == *"PostgreSQL database dump complete"* ]] || { echo "$3 bị cụt" >&2; return 1; }
    : > "$WORK/$1.columns"
    awk -v columns="$WORK/$1.columns" '
        data && $0 == "\\." { data = 0; next }
        data { print table "\t" $0; next }
        /^COPY .* FROM stdin;$/ {
            data = 1; table = $2
            sub(/^[^(]*\(/, ""); sub(/\) FROM stdin;$/, ""); print table "\t" $0 > columns
        }' < "$2" | sort -S 256M -T "$WORK" > "$WORK/$1.rows" && sort -o "$WORK/$1.columns" "$WORK/$1.columns"
}

# read_backup: mở bản sao ĐÚNG MỘT LẦN, chép nội dung SQL của nó ra $WORK/old.sql. Xem có bị cụt không, tính mã xác nhận, rồi nạp đều từ tệp
# ấy: mở lại bản sao ở bước nào là nó có thể đã bị thay, và CSDL nhận một thứ chưa ai đối soát.
read_backup() {
    case "$BACKUP" in
        *.dump) LIMIT=$DUMP_LIMIT in_postgres pg_restore -f - --no-owner --no-acl < "$BACKUP" ;;
        *.sql) cat -- "$BACKUP" ;;
        *) echo "chỉ nhận bản sao .dump hay .sql: $BACKUP" >&2; false ;;
    esac > "$WORK/old.sql" && rows old "$WORK/old.sql" "$BACKUP" || return 1
    [ -s "$WORK/old.columns" ] || { echo "không thấy bảng nào trong $BACKUP" >&2; return 1; }
}

# measure <tệp>: chụp CSDL đang có ra tệp ấy, rồi tính CODE từ mọi dòng của nó và của bản sao mà read_backup vừa đọc: bên nào đổi
# một ô cũng ra mã khác.
measure() {
    LIMIT=$DUMP_LIMIT in_postgres pg_dump --clean --if-exists < /dev/null > "$1" && rows now "$1" "$1" || return 1
    CODE=$({ echo "$DB"; cat "$WORK"/{now,old}.{columns,rows}; } | sha256sum | cut -c1-12)
}

# version <now|old>: mốc lược đồ của bên ấy, nhiều mốc thì cách nhau dấu phẩy.
version() { awk -F '\t' '$1 == "public.alembic_version" { print $2 }' "$WORK/$1.rows" | paste -sd , -; }

# fits_old_code <mốc của bản sao>: mã cũ của tag lùi có chạy đúng trên lược đồ ấy không. Lúc lùi, backend không tự migrate, nên lấy
# nhầm bản sao là mã cũ lên trên một lược đồ lạ mà không gì báo: bản sao phải ở đúng mốc cuối của bản cũ. Hỏi lúc check, và hỏi lại lúc
# status: có khi check chạy ở cửa sổ chưa đặt tag.
fits_old_code() {
    local sha parents at versions=Backend_FastAPI/alembic/versions tag="${QLTS_ROLLBACK_TAG:-}" manifest
    [ -z "$NAME" ] || return 0 # mã cũ không chạy trên CSDL khác
    [ -n "$tag" ] || { echo "Cửa sổ này chưa đặt QLTS_ROLLBACK_TAG, nên chưa so mốc của bản sao với bản cũ"; return 0; }
    # Lượt deploy để bản kê trong thư mục của tag, chỉ §8.1 Step 2 chép nó về đây.
    manifest="rollback_manifest_$tag.txt"
    [ -e "$manifest" ] || manifest="$OPS/$tag/$manifest"
    # `-A3`: danh sách cha có khi trải nhiều dòng.
    [ -n "$1" ] && sha=$(sed -n 's/^# git-rev\t//p' "$manifest") && parents=$(git grep -hEA3 '^down_revision *[:=]' "$sha" -- "$versions") \
        || { echo "không đọc được mốc của bản sao, hay các migration của bản cũ theo bản kê $manifest" >&2; return 1; }
    [ "$1" != "${QLTS_RESTORE_VERSION:-}" ] || { echo "Nhận bản sao ở mốc $1 theo QLTS_RESTORE_VERSION, dù bản cũ $sha có thể không ở mốc ấy"; return 0; }
    for at in ${1//,/ }; do
        if ! git grep -qE "^revision *[:=].*[\"']$at[\"']" "$sha" -- "$versions"; then
            echo "bản sao ở mốc $at mà bản cũ $sha không có: thường là chọn nhầm bản sao, hay đặt nhầm tag. Nó chỉ đúng khi máy đã lùi theo RUNBOOK §8.5 trước lượt deploy muốn lùi, tức là bản cũ ấy đã chạy sẵn trên lược đồ này, hoặc khi khôi phục để quay lại bản mới. Đúng một trong hai thì chạy: export QLTS_RESTORE_VERSION=$1 rồi chạy lại lệnh vừa rồi" >&2
        elif [[ "$parents" == *[\"\']"$at"[\"\']* ]]; then
            echo "bản sao ở mốc $at, cũ hơn bản cũ $sha: nó chụp từ trước khi bản ấy lên. Chọn lại bản sao, hay tag" >&2
        else
            continue
        fi
        return 1
    done
}

HAS='function has(list, name) { return index(", " list ", ", ", " name ", ") }' # hàm awk: danh sách cột có cột ấy không

# only_in <now|old> <cờ của comm>: những dòng chỉ có ở một bên. Bảng mà hai bên khác cột thì `comm` không so được: hai dòng y hệt nhau
# có khi là giá trị của hai cột khác nhau, còn bản mới thêm một cột thì dòng nào cũng khác. Bảng ấy lấy mọi dòng, mỗi dòng chỉ còn các
# cột chung, `report` so sau. Mỗi giá trị ở cột riêng của một bên là một dòng mang tên bảng.cột, kèm các cột chung để biết nó của ai.
only_in() {
    comm "$2" "$WORK/now.rows" "$WORK/old.rows" | awk -F '\t' -v mine="$1" "$HAS"'
        side == "now" { now[$1] = $2; next }
        side == "old" { old[$1] = $2; next }
        !($1 in now) || !($1 in old) || now[$1] == old[$1] { if (side == "comm") print; next }
        side == "comm" { next }
        {
            n = split(mine == "now" ? now[$1] : old[$1], name, ", ")
            for (i = 1; i <= n; i++) value[name[i]] = $(i + 1)
            shared = ""
            m = split(now[$1], common, ", ")
            for (i = 1; i <= m; i++) if (has(old[$1], common[i])) shared = shared "\t" value[common[i]]
            print $1 shared
            for (i = 1; i <= n; i++)
                if (!has(mine == "now" ? old[$1] : now[$1], name[i]) && value[name[i]] != "\\N") print $1 "." name[i] "\t" value[name[i]] shared
        }' side=now "$WORK/now.columns" side=old "$WORK/old.columns" side=comm - side=all "$WORK/$1.rows" | sort -S 256M -T "$WORK" > "$WORK/$1.only"
}

# heads: tên các ô của từng loại dòng mà `only_in now` ghi ra.
heads() {
    awk -F '\t' "$HAS"'
        side == "old" { old[$1] = $2; next }
        !($1 in old) || old[$1] == $2 { print; next }
        {
            shared = ""
            n = split($2, name, ", ")
            for (i = 1; i <= n; i++) if (has(old[$1], name[i])) shared = shared ", " name[i]
            print $1 "\t" substr(shared, 3)
            for (i = 1; i <= n; i++) if (!has(old[$1], name[i])) print $1 "." name[i] "\t" name[i] shared
        }' side=old "$WORK/old.columns" side=now "$WORK/now.columns" | sort > "$WORK/heads"
}

# report <tệp>: in số dòng của từng bảng, ghi chính những dòng sẽ mất ra tệp ấy. Không in nội dung dòng nào.
report() {
    only_in now -23 && only_in old -13 && comm -23 "$WORK/now.only" "$WORK/old.only" > "$WORK/lost" || return 1
    echo "SẼ MẤT, vì chỉ có ở CSDL đang chạy (số dòng, bảng; tên ba phần là số giá trị ở một cột mà bản sao không có):"
    cut -f 1 "$WORK/lost" | uniq -c | grep . || echo "      không có dòng nào"
    echo "SẼ QUAY LẠI như trong bản sao, vì đã bị sửa hay xoá sau lúc chụp nó:"
    comm -13 "$WORK/now.only" "$WORK/old.only" | cut -f 1 | uniq -c | grep . || echo "      không có dòng nào"
    heads && { join -t $'\t' <(cut -f 1 "$WORK/lost" | uniq) "$WORK/heads" && cat "$WORK/lost"; } > "$1"
}

# save_state <mốc lược đồ của bản sao>: để cửa sổ khác hỏi được về đúng lượt này bằng `status`.
save_state() {
    printf '%s\n' "$RUN" "$OLD" "$DB" "$BACKUP" "$(date '+%H:%M %d-%m-%Y')" "$1" > "$STATE.part" && mv -f -- "$STATE.part" "$STATE"
}

# unchanged <vì sao>: lượt này dừng khi chưa đổi gì, nên `status` lại phải nói về lượt trước nó.
unchanged() {
    if [ -e "$WORK/state" ]; then mv -f -- "$WORK/state" "$STATE"; else rm -f -- "$STATE"; fi
    stop "CHƯA ĐỔI GÌ: $1"
}

# replay: mọi thứ gửi cho psql, trong MỘT giao dịch, nên lỗi hay đứt trước COMMIT thì CSDL vẫn nguyên như trước. Giữ mọi bảng rồi
# mới đo: từ lúc đo tới lúc COMMIT không ai ghi chen vào được. $WORK/stage là chỗ nó đang làm: chưa tới `send` thì chưa đổi gì.
#
# Chỉ giữ được bảng đã có lúc ấy. Bảng mà phiên khác tạo sau đó không có trong lần đo, mà gỡ lược đồ là gỡ cả nó. Nên gỡ xong thì so: thứ
# vừa bị gỡ phải đã có từ trước lúc giữ bảng, không thì huỷ cả giao dịch.
replay() {
    local deadline
    echo lock > "$WORK/stage"
    cat << SQL
SET client_min_messages = warning; SET lock_timeout = '${LOCK_LIMIT}s'; SET idle_in_transaction_session_timeout = '$((2 * DUMP_LIMIT))s'; BEGIN;
DO \$\$ DECLARE t regclass; BEGIN
    PERFORM set_config('restore_db.seen', ARRAY(SELECT oid FROM pg_class)::text, true);
    FOR t IN SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p') LOOP
        EXECUTE 'LOCK TABLE ' || t || ' IN SHARE ROW EXCLUSIVE MODE';
    END LOOP;
END \$\$;
SET application_name = '$RUN-locked';
SQL
    deadline=$(($(date +%s) + LOCK_LIMIT + 30))
    until [ "$(ask "SELECT 'locked' FROM pg_stat_activity WHERE application_name = '$RUN-locked'")" = locked ]; do
        # Không giữ được bảng thì psql đã thoát: dòng trống này không còn ai nhận, hàm dừng ngay ở đó.
        [ "$(date +%s)" -lt "$deadline" ] && echo && sleep 1 || return 1
    done
    echo measure > "$WORK/stage" && { read_backup && measure "$WORK/now.sql"; } >&2 || return 1
    [ "$CODE" = "$WANT" ] || { echo changed > "$WORK/stage"; return 1; }
    save_state "$(version old)" && echo send > "$WORK/stage" || return 1
    cat << 'SQL'
DROP SCHEMA public CASCADE; CREATE SCHEMA public;
DO $$ DECLARE seen oid[] := current_setting('restore_db.seen'); BEGIN
    IF EXISTS (SELECT FROM pg_locks WHERE pid = pg_backend_pid() AND mode = 'AccessExclusiveLock' AND relation <> ALL (seen)) THEN
        RAISE EXCEPTION 'có bảng vừa được tạo trong lúc khôi phục, lần check chưa kể tới nó: chạy lại check';
    END IF;
END $$;
SQL
    cat -- "$WORK/old.sql" && echo "COMMENT ON DATABASE \"$DB\" IS '$RUN'; COMMIT;"
}

ACTION="${1:-}" BACKUP="${2:-}" WANT="" NAME="" LIMIT="" # LIMIT: đừng lấy của cửa sổ lệnh
case "$ACTION $#" in
    "check 2" | "check 3") NAME="${3:-}" ;;
    "restore 3" | "restore 4") WANT="$3" NAME="${4:-}" ;;
    "status 1" | "status 2") NAME="${2:-}" ;;
    *) stop "cách dùng: bash scripts/restore-db.sh check <bản sao> | restore <bản sao> <mã xác nhận> | status" ;;
esac
[[ "$NAME" =~ ^[A-Za-z0-9_]*$ ]] || stop "tên CSDL chỉ có chữ, số và dấu gạch dưới: $NAME"

# Cửa sổ đang giữ khoá thì không mở lại tệp khoá: mở lại là nhả ra trong chốc lát, đủ cho một lượt khác chen vào.
{ [ /proc/self/fd/9 -ef /run/lock/qlts-deploy.lock ] || exec 9>>/run/lock/qlts-deploy.lock; } && flock -n 9 || { echo "Khoá deploy đang bận: có lượt deploy hoặc đổi bản khác đang chạy. Chờ nó xong — DỪNG"; exit 1; }

[ "$ACTION" = status ] || BACKUP=$(realpath -e -- "$BACKUP") || stop "không có bản sao ấy"
cd "$(dirname "$0")/.."

# Mỗi CSDL có dấu riêng: khôi phục vào một CSDL khác không được làm `status` nói CSDL chính đã xong. Gõ rõ tên CSDL chính thì vẫn là nó.
if [ -n "$NAME" ]; then
    MAIN=$(DB="" ask "SELECT current_database()") || stop "postgres không trả lời: xem lỗi ở trên"
    [ "$NAME" != "$MAIN" ] || NAME=""
fi
DB="$NAME" STATE="backups/restore-db${NAME:+.$NAME}.state" STATUS="bash scripts/restore-db.sh status${NAME:+ $NAME}"

if [ "$ACTION" = status ]; then
    { read -r RUN && read -r OLD && read -r DB && read -r BACKUP && read -r AT && read -r VERSION; } < "$STATE" \
        || stop "không có $STATE, hoặc nó hỏng: chưa lượt khôi phục nào của script này đổi gì trong CSDL ${NAME:-chính}, hoặc tệp ấy đã bị xoá"
    echo "Lượt khôi phục gần nhất: $DB, từ $BACKUP, bắt đầu $AT${VERSION:+, mốc lược đồ $VERSION}"
    # Khoá đã rảnh một lúc thì việc khác chen vào được, và không việc nào dưới đây đụng tới dấu trong CSDL. Lượt deploy hay đổi bản
    # nào cũng để lại một trong hai tệp này trước khi đổi gì. Backend của bản mới được mở lại, hay migration gõ tay, thì không để
    # lại tệp nào mà đưa mốc lược đồ đi khỏi mốc của bản sao.
    newer=$(find backups "$OPS" -maxdepth 1 \( -name '*.trang-thai' -o -name last-switch \) -newer "$STATE") && [ -z "$newer" ] || conclude luot-khac
    answer=$(verdict)
    [ "$answer" != xong ] \
        || answer=$(ask "SELECT CASE string_agg(version_num, ',' ORDER BY version_num COLLATE \"C\") WHEN '$VERSION' THEN 'xong' ELSE 'luot-khac' END FROM alembic_version") || answer=khong-ro
    [ "$answer" != xong ] || fits_old_code "$VERSION" || stop "CSDL đã khôi phục trọn, nhưng bản sao ấy chưa qua được phép so với bản cũ của tag, lý do ở ngay trên. ĐỪNG đưa mã cũ lên: sửa đúng lý do ấy, hoặc làm lại bước khôi phục bằng đúng bản sao"
    conclude "$answer"
fi

writers_stopped
DB=$(ask "SELECT current_database()") && [[ "$DB" =~ ^[A-Za-z0-9_]+$ ]] || stop "postgres không trả lời, hoặc không có CSDL ấy: xem lỗi ở trên"
trap 'rm -rf -- "$WORK"' EXIT
rm -rf -- "$WORK" && mkdir -p -- "$WORK"

if [ "$ACTION" = check ]; then
    capture="backups/before_restore_$(date +%Y%m%d_%H%M%S)"
    echo "Đang đọc $BACKUP, rồi chụp $DB để so"
    # So mốc trước khi chụp: nhầm bản sao hay nhầm tag thì biết ngay, khỏi đợi chụp xong cả CSDL.
    read_backup && fits_old_code "$(version old)" && measure "$capture.sql" \
        && echo "Mốc lược đồ: CSDL đang có $(version now), bản sao $(version old)" && report "$capture.lost" \
        || { rm -f -- "$capture".*; stop "chưa có mã xác nhận, lý do ở trên. CSDL còn nguyên"; }
    echo "Đã chụp CSDL đang có ra $PWD/$capture.sql: đổi ý sau khi khôi phục thì khôi phục lại được bằng chính tệp ấy.
Từng dòng sẽ mất nằm ở $PWD/$capture.lost, kèm tên cột của các bảng ấy. Hai tệp đều có dữ liệu cá nhân.
Mã xác nhận: $CODE. Trích ra những gì phải nhập lại, rồi mới chạy:"
    printf 'bash scripts/restore-db.sh restore %q %s\n' "$BACKUP" "$CODE${3:+ $3}"
    exit 0
fi

RUN="restore-db-$(date +%s%N)"
# Cửa sổ của lượt trước đã đóng mà phiên của nó có thể còn chạy. Nó COMMIT trong lúc lượt này chờ thì câu "còn nguyên" ở dưới là
# sai.
OLD=$(ask "SELECT $MARK $THIS_DB") && [ "$(verdict)" = nguyen ] \
    || stop "CHƯA BẮT ĐẦU: postgres không trả lời, hoặc một lượt khôi phục trước còn chạy hay vừa mới xong. Đợi rồi chạy lại đúng lệnh này"
[ ! -e "$STATE" ] || cp -p -- "$STATE" "$WORK/state"
save_state "" || stop "CHƯA BẮT ĐẦU: không ghi được $STATE"
echo "Đang khôi phục $DB từ $BACKUP. Cửa sổ này đóng giữa chừng thì mở cửa sổ khác, lấy lại khoá deploy rồi chạy: $STATUS"
if replay | LIMIT=$RESTORE_LIMIT APP="$RUN" in_postgres psql -X -q -v ON_ERROR_STOP=1 > /dev/null; then conclude xong; fi
case "$(cat "$WORK/stage")" in
    lock) unchanged "không giữ được mọi bảng, có phiên khác đang dùng chúng quá $LOCK_LIMIT giây, hoặc postgres không trả lời. Đóng phiên ấy rồi chạy lại đúng lệnh này" ;;
    measure) unchanged "không chụp được CSDL đang có, hoặc không đọc được bản sao, lỗi ở trên. Sửa xong thì chạy lại đúng lệnh này" ;;
    changed) unchanged "CSDL và bản sao không còn đúng như lúc check ra mã ấy: có ghi mới mà bạn chưa thấy, mã là của bản sao khác, hoặc lượt trước đã khôi phục xong rồi (hỏi bằng $STATUS). Chạy lại check rồi đối soát lại" ;;
esac
echo "Lệnh khôi phục đỏ. Đang hỏi lại CSDL, tối đa 5 phút, đừng ngắt" >&2
deadline=$(($(date +%s) + ASK_UNTIL))
while answer=$(verdict 2> /dev/null); [[ "$answer" != @(xong|nguyen|luot-khac) ]] && [ "$(date +%s)" -lt "$deadline" ]; do sleep "$ASK_PAUSE"; done
conclude "$answer"
