#!/usr/bin/env bash
# =============================================================================
# Diễn tập ĐỔI BẢN GIỮ DỮ LIỆU bằng chính script trong kho: scripts/rollback-keep-data.sh
# =============================================================================
#   bash dien-tap-lui.sh L|D|E|R|K|C|F      (root, runner GitHub dùng một lần)
#
#   L  Đường thẳng, gõ đúng khối lệnh RUNBOOK §8.5 trong cửa sổ lệnh thật khi kho đang có đủ thứ dở dang: về bản cũ, về bản mới,
#      chạy lại. Rồi về bản cũ và chạy deploy.sh THẬT ngay, không trả lại gì. Cả ca chính cửa sổ ấy đang giữ khoá deploy.
#   D  Mất điện (SIGKILL cả phiên) ở bốn chỗ giữa lúc Compose thay container, một lần kèm khởi động lại Docker.
#   E  Bước nginx đỏ; ảnh nginx của bản cũ từng được dựng từ nginx/ có sửa tay; bản cũ không lên nổi; celery-beat chết lặp; lượt
#      deploy bản mới đỏ khi đã thay cả năm container.
#   R  Cửa sổ lệnh thật: rớt mạng, Ctrl-C ở bốn chỗ (một lần lệnh gõ kèm `| tee`); script chết mà bước cuối còn chạy; Docker treo.
#   K  Kho bị sửa giữa chừng; thiếu ảnh nền nginx mà không có mạng; cờ sai nằm trong container, lược đồ có mốc bản cũ không biết;
#      CSDL cũ hơn bản đích; container đã dừng phải còn nguyên; marker hỏng; HEAD đã sang bản kế tiếp có tệp Compose khác, tên ảnh thường đã trỏ sang
#      ảnh khác.
#   C  Hai bản CHUNG một ảnh nginx, như hai bản thật gần nhất; bản cũ hỏng riêng trang đăng nhập; postgres và redis đang dừng; lượt
#      deploy sau đỏ khi đã thay backend; lùi xa hơn lượt gần nhất.
#   F  Đóng băng tuyển sinh lúc HEAD đã sang bản kế tiếp (§8.1 Step 1, có dựng lại ảnh nginx): nginx chạy ảnh lạ, ảnh nginx của bản
#      mới mất. Lùi, về lại, mở băng theo §6.1b, lùi lần nữa; rồi cùng tình huống ấy mà chưa lùi lần nào.
#   G  Khối gạt cần MỚI của §6.1b (giữ nguyên ảnh nginx): đóng, mở, chạy lại; cây có sửa tay; đang dở một lượt deploy thì nginx từ
#      chối, khối dừng, backend vẫn đóng; rồi đóng nốt nginx theo §8.1 Step 1.
#
# Dựng cụm giống máy chủ thật: /opt/qlts, Compose đủ dịch vụ (trừ certbot), gunicorn + nginx + chứng thư tự ký, ảnh dựng sẵn từ hai
# SHA ghim, bản kê + sổ marker đúng khuôn deploy.sh. Dữ liệu bịa toàn bộ. Tên miền .test. Hai bản CÙNG lược đồ, KHÁC `nginx/` (trừ C).
#
# Kho PUBLIC ⇒ log chỉ có số đếm, 0/1, tên dịch vụ, ID ảnh, trạng thái container. Địa chỉ mạng Docker bị che. Không in tệp env.
#
# Mỗi phép kiểm một dòng `KIEM|<mã>|DAT` / `KIEM|<mã>|HONG|<lý do>`; số đo `DO|<mã>|<giá trị>`; cuối cùng `TONG|…`. Có HONG ⇒ thoát 1.
set -euo pipefail

# ── chặn hai tầng (script này chiếm /opt/qlts và cổng 80/443) ───────────────────────────────────────────────────────────
KICH_BAN="${1:-}"
case "$KICH_BAN" in L | D | E | R | K | C | F | G) ;; *) echo "dùng: $0 L|D|E|R|K|C|F|G" >&2; exit 2 ;; esac
[ "${CHO_PHEP_DIEN_TAP_LUI:-0}" = "1" ] || { echo "thiếu CHO_PHEP_DIEN_TAP_LUI=1" >&2; exit 2; }
[ "${GITHUB_ACTIONS:-}" = "true" ] && [ "${RUNNER_ENVIRONMENT:-}" = "github-hosted" ] \
    || { echo "chỉ chạy trên runner GitHub dùng một lần" >&2; exit 2; }
[ "$(id -u)" = "0" ] || { echo "cần chạy bằng root" >&2; exit 2; }
{ [ ! -e /opt/qlts ] && [ ! -e /opt/qlts-ops ]; } || { echo "máy này đã có /opt/qlts — KHÔNG phải máy dùng một lần" >&2; exit 2; }
: "${SHA_CU:?}" "${SHA_MOI:?}" "${SHA_ANH_MOI:?}" "${TEN_MIEN_THU:?}" "${GITHUB_WORKSPACE:?}" "${RUNNER_TEMP:?}"

MOC_CU="${MOC_CU:?}" MOC="${MOC_MOI:?}" # mốc lược đồ của bản cũ, của bản mới
[ "$MOC" != "$MOC_CU" ] || { echo "lượt này phải là hai bản khác lược đồ" >&2; exit 2; }
readonly MOC_CU MOC_MOI
readonly DA=/opt/qlts OPS=/opt/qlts-ops/rollback CSDL=qlts_dientap
readonly CC="$GITHUB_WORKSPACE/tests-e2e/lui-ban"
readonly NK="$RUNNER_TEMP/bien-ban/$KICH_BAN" RA="$RUNNER_TEMP/ra"
readonly CA="$RA/chung-thu/fullchain.pem"
readonly DICH_VU="backend celery-beat celery-worker frontend nginx"
# Bản mới của diễn tập = mã đang rà + một commit chỉ đổi `nginx/`. Kịch bản C bỏ commit ấy.
NGINX_BAN_MOI="11-qlts-kiem-bien.sh|1" NGINX_KHAC="ADM"
if [ "$KICH_BAN" = C ]; then
    SHA_MOI=$(git -C "$GITHUB_WORKSPACE" -c safe.directory='*' rev-parse "$SHA_MOI^")
    NGINX_BAN_MOI="10-qlts-kiem-bien.sh|0" NGINX_KHAC=""
fi
readonly DOI_BAN="$DA/scripts/rollback-keep-data.sh" KHOA=/run/lock/qlts-deploy.lock

mkdir -p "$NK" "$RA/chung-thu"
KQ="$NK/ket-qua.txt"
: > "$KQ"
STT=0 SO_HONG=0 RC=0 GIAY=0 TEP="" TAG="" PID_DO="" PID_POST="" CS="" CS_PY="" CAN_GAT=false
declare -A ANH_MOI # mã năm ảnh của bản mới, đọc lúc nó vừa lên trọn

# Mọi script nginx đọc biến này; chứng thư tự ký ⇒ không kiểm chuỗi tin cậy (curl chạy TRONG container nginx).
export NGINX_PROBE_STRICT_TLS=0
export CURL_CA_BUNDLE="$CA"

# ── khung ghi kết quả ───────────────────────────────────────────────────────────────────────────────────────────────────
ghi() { printf '%s\n' "$*" | tee -a "$KQ"; }
loc() { sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/\r/\n/g; s/([0-9]{1,3}\.){3}[0-9]{1,3}/<dia-chi>/g'; }
muc() { ghi ""; ghi "## $(date -u +%H:%M:%S) $*"; }
so() { ghi "DO|$1|$2"; }
kiem() { # kiem <mã> <thực tế> <mong đợi>
    if [ "$2" = "$3" ]; then
        ghi "KIEM|$1|DAT"
    else
        ghi "KIEM|$1|HONG|thực tế=$2, cần=$3"
        SO_HONG=$((SO_HONG + 1))
    fi
}
khac() { # khac <mã> <thực tế> <giá trị KHÔNG được bằng>
    if [ "$2" != "$3" ]; then ghi "KIEM|$1|DAT"; else ghi "KIEM|$1|HONG|bằng $3"; SO_HONG=$((SO_HONG + 1)); fi
}
co_dong() { # co_dong <mã> <chuỗi cố định> — đầu ra của bước vừa chạy phải có chuỗi ấy
    if grep -qF -- "$2" "$TEP"; then ghi "KIEM|$1|DAT"; else ghi "KIEM|$1|HONG|không thấy «$2»"; SO_HONG=$((SO_HONG + 1)); fi
}

# chay <tên> <hạn giây> <lệnh…>: đặt RC, GIAY, TEP. Hết hạn = bấm Ctrl-C (INT cho cả nhóm), 30 giây sau mới cưỡng bức.
chay() {
    local ten="$1" han="$2" t0=$SECONDS
    shift 2
    STT=$((STT + 1))
    TEP="$NK/$(printf '%02d' "$STT")-$ten.log"
    RC=0
    timeout --signal=INT --kill-after=30 "$han" "$@" > "$TEP.tho" 2>&1 < /dev/null || RC=$?
    GIAY=$((SECONDS - t0))
    loc < "$TEP.tho" > "$TEP"
    rm -f -- "$TEP.tho"
    ghi "BUOC|$STT|$ten|rc=$RC|${GIAY}s"
}

# Ai đang giữ cổng 80/443 của máy CI — chỉ in cổng, trạng thái, tên chương trình; KHÔNG in địa chỉ.
ai_giu_cong() {
    local d
    while read -r d; do [ -z "$d" ] || so "cong-bi-giu" "$d"; done < <(ss -Htanp '( sport = :80 or sport = :443 )' 2>/dev/null \
        | awk '{n = split($4, p, ":"); t = "?"; if ($NF ~ /^users:/) {t = $NF; sub(/^users:\(\("/, "", t); sub(/".*$/, "", t)} print p[n], $1, t}' | sort | uniq -c)
}

chan_doan() {
    ai_giu_cong
    ghi "-- trạng thái container"
    docker ps -a --format '{{.Names}} {{.State}} {{.Status}}' | tee -a "$KQ"
    local c
    c=$(docker ps -aq --filter "label=com.docker.compose.project=qlts" --filter "label=com.docker.compose.service=backend" | sed -n 1p)
    if [ -n "$c" ]; then
        ghi "-- nhật ký backend (đã che địa chỉ, 45 dòng cuối)"
        docker logs --tail 45 "$c" 2>&1 | loc | cut -c1-260 || true
    fi
}
phai() { # bước dựng cụm — hỏng thì dừng hẳn, không đo tiếp trên một cụm dở
    [ "$RC" -eq 0 ] && return 0
    ghi "DUNG|$1|rc=$RC"
    tail -n 60 "$TEP" | cut -c1-260
    chan_doan
    exit 1
}
xong() {
    local rc=$?
    [ -z "$PID_DO" ] || kill "$PID_DO" 2>/dev/null || true
    [ -z "$PID_POST" ] || kill "$PID_POST" 2>/dev/null || true
    [ -z "$CS_PY" ] || kill "$CS_PY" 2>/dev/null || true
    [ "$rc" -eq 0 ] || ghi "THOAT|rc=$rc"
}
trap xong EXIT

# ── Docker / CSDL / HTTP ────────────────────────────────────────────────────────────────────────────────────────────────
DC=(docker compose -f docker-compose.yml --env-file .env.production --profile production)
# Lệnh cuối của mọi đường ống phải đọc hết đầu vào: thoát sớm thì lệnh đứng trước chết vì SIGPIPE, `pipefail` cho cả kịch bản thoát 141.
cid() { # container của dịch vụ, không tính container của lệnh chạy một lần: `compose ps -a` có thể kể cả nó
    "${DC[@]}" ps -aq "$1" | xargs -r docker inspect -f '{{if eq (index .Config.Labels "com.docker.compose.oneoff") "False"}}{{.Id}}{{end}}' | sed '/^$/d; q'
}
anh_dang_chay() { docker inspect -f '{{.Image}}' "$(cid "$1")"; }
sql() { docker exec -i "$(cid postgres)" psql -X -q -At -v ON_ERROR_STOP=1 -U qlts -d "$CSDL" -c "$1" < /dev/null; }
moc() { sql "SELECT string_agg(version_num, ',' ORDER BY version_num) FROM alembic_version"; }
van_tay_deploy() { # vân tay lược đồ theo đúng câu hỏi của deploy.sh
    local cau; cau=$(git show "$SHA_MOI:scripts/deploy.sh" | awk '/^_DCG_SQL_VAN_TAY="/ {t = 1} t {print} t && /ORDER BY 1"$/ {t = 0}')
    ( eval "$cau"; sql "$_DCG_SQL_VAN_TAY" )
}
van_tay_lech() { # van_tay_lech <nhãn>: khôi phục đúng rồi thì vân tay ấy vẫn lệch bản chụp trước migration ở bao nhiêu mục. Chỉ ghi lại
    van_tay_deploy > "$RA/vt-sau"
    so "$1.van-tay-lech" "$({ diff "$RA/vt-4c" "$RA/vt-sau" || true; } | awk -F'|' '/^</ {sub(/^< /, "", $1); n[$1]++} END {for (k in n) printf "%s=%d ", k, n[k]}')trong $(wc -l < "$RA/vt-4c") dòng"
}
khoa_ngoai() { sql "SELECT count(*) FROM pg_constraint WHERE confrelid <> 0"; }
phien_khoi_phuc() { sql "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'khoi-phuc-%'"; }
ghim_bang() { # ghim_bang <giây>: một phiên khác giữ bảng lead, để lượt khôi phục đứng lại giữa giao dịch
    docker exec -i "$(cid postgres)" psql -X -q -At -U qlts -d "$CSDL" -c "BEGIN; LOCK TABLE lead IN ACCESS SHARE MODE; SELECT pg_sleep($1); COMMIT" > /dev/null 2>&1 < /dev/null &
    PID_GHIM=$!
    kiem "ghim-bang.da-giu" "$(doi_den 15 '[ "$(sql "SELECT count(*) FROM pg_locks l JOIN pg_class k ON k.oid = l.relation WHERE k.relname = '"'"'lead'"'"' AND l.mode = '"'"'AccessShareLock'"'"' AND l.granted")" != 0 ]')" 1
}
nha_bang() { kill "$PID_GHIM" 2> /dev/null || true; wait "$PID_GHIM" 2> /dev/null || true; sql "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE query LIKE 'BEGIN; LOCK TABLE lead%'" > /dev/null; }
khoi_phuc_nen() { # khoi_phuc_nen <nhãn>: chạy khối Step 3 trong một phiên riêng, đợi tới lúc nó đã vào CSDL
    STT=$((STT + 1))
    TEP_NEN="$NK/$(printf '%02d' "$STT")-$1.log"
    setsid bash "$RA/step-3" "$RA/truoc.dump" > "$RA/nen" 2>&1 < /dev/null &
    NEN=$!
    kiem "$1.dang-khoi-phuc" "$(doi_den 60 '[ "$(phien_khoi_phuc)" != 0 ]')" 1
}
nhat_ky_nen() { TEP="$TEP_NEN"; loc < "$RA/nen" > "$TEP"; } # khối chạy nền đã hết: các phép kiểm sau đọc lời của chính nó
van_tay_csdl() { # đếm từng loại đối tượng, và từng ô của các bảng mà tác vụ nền không ghi. Không so chữ của lược đồ: khôi phục xong thì PostgreSQL viết lại vài CHECK
    { sql "SELECT contype, count(*) FROM pg_constraint WHERE connamespace = 'public'::regnamespace GROUP BY 1 ORDER BY 1"
        sql "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'"
        sql "SELECT count(*) FROM pg_sequences WHERE schemaname = 'public'"
        sql "SELECT count(*) FROM pg_proc WHERE pronamespace = 'public'::regnamespace"
        sql "SELECT count(*), md5(string_agg(tgname, ' ' ORDER BY tgname)) FROM pg_trigger WHERE NOT tgisinternal"
        sql "SELECT md5(string_agg(table_name || '.' || column_name || ' ' || data_type, ' ' ORDER BY table_name, ordinal_position)) FROM information_schema.columns WHERE table_schema = 'public'"
        for t in alembic_version lead admission_profile fee payment casbin_rule; do sql "SELECT '$t', count(*), md5(string_agg(x::text, '|' ORDER BY x::text)) FROM $t x"; done; } | sha256sum
}
so_bang() { sql "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"; }
so_quyen() { sql "SELECT count(*) FROM casbin_rule"; }
ma_http() { curl -s -o /dev/null -w '%{http_code}' --max-time 15 --cacert "$CA" --resolve "$TEN_MIEN_THU:443:127.0.0.1" "https://$TEN_MIEN_THU$1" || true; }
# backend sống + frontend sống, qua đúng nginx đang phục vụ. 401 = backend trả lời (ẩn danh), 200 = trang đăng nhập.
ba_ma() { printf '%s %s %s' "$(ma_http /health)" "$(ma_http /login)" "$(ma_http /api/me/navigation)"; }
ma_post() { curl -s -o /dev/null -w '%{http_code}' --max-time 15 --cacert "$CA" --resolve "$TEN_MIEN_THU:443:127.0.0.1" -X POST "https://$TEN_MIEN_THU$1" || true; }
dem_nhat_ky() { docker logs "$(cid backend)" 2>&1 | awk -v k="$1" 'index($0, k) {n++} END {print n + 0}'; }

# Đo gián đoạn đúng như người dùng thấy: mỗi giây gọi backend và frontend qua tên miền.
bat_do() {
    DO_TEP="$NK/gian-doan-$1.txt"
    : > "$DO_TEP"
    (
        while :; do
            printf '%s %s %s\n' "$(date +%s)" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --cacert "$CA" --resolve "$TEN_MIEN_THU:443:127.0.0.1" "https://$TEN_MIEN_THU/api/me/navigation" || true)" \
                "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --cacert "$CA" --resolve "$TEN_MIEN_THU:443:127.0.0.1" "https://$TEN_MIEN_THU/login" || true)" >> "$DO_TEP"
            sleep 1
        done
    ) &
    PID_DO=$!
}
tat_do() { # in: tổng số giây gián đoạn = từ lần hỏng đầu tới lần tốt đầu tiên sau lần hỏng cuối; số lần hỏng / số lần đo
    [ -n "$PID_DO" ] || return 0
    sleep 3
    kill "$PID_DO" 2>/dev/null || true
    wait "$PID_DO" 2>/dev/null || true
    PID_DO=""
    so "gian-doan-$1" "$(awk '
        { n++; hong = ($2 != "401" || $3 != "200"); if (hong) { h++; if (!dau) dau = $1; cuoi = $1; can = 1 } else if (can) { sau = $1; can = 0 } }
        END { if (!h) print "0 giay (" n " lan do)"; else printf "%d giay (%d lan hong / %d lan do)%s\n", (can ? cuoi : sau) - dau, h, n, (can ? " VAN CON HONG LUC NGUNG DO" : "") }' "$DO_TEP")"
}

# ── dựng cụm ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
tao_env() {
    umask 077
    {
        echo "DOMAIN=$TEN_MIEN_THU"
        echo "NEXT_PUBLIC_API_URL=https://$TEN_MIEN_THU"
        echo "NEXT_PUBLIC_SOCKET_URL=https://$TEN_MIEN_THU"
        echo "FRONTEND_URL=https://$TEN_MIEN_THU"
        echo "PUBLIC_BACKEND_URL=https://$TEN_MIEN_THU"
        echo "SMS_PUBLIC_BASE_URL=https://$TEN_MIEN_THU"
        echo "CORS_ORIGINS=https://$TEN_MIEN_THU"
        echo "NGINX_ADMISSION_FROZEN=false"
        echo "ADMISSION_FROZEN=false"
        echo "SOCKET_PROXY_KEY=$(openssl rand -hex 32)"
        echo "APP_ENV=production"
        echo "LOG_LEVEL=INFO"
        echo "TIMEZONE=Asia/Ho_Chi_Minh"
        echo "POSTGRES_USER=qlts"
        echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
        echo "POSTGRES_DB=$CSDL"
        echo "ALLOW_DOCKER_INTERNAL_NETWORK=true"
        echo "SECRET_KEY=$(openssl rand -hex 48)"
        echo "JWT_SECRET_KEY=$(openssl rand -hex 48)"
        echo "JWT_ALGORITHM=HS256"
        echo "ACCESS_TOKEN_EXPIRE_MINUTES=60"
        echo "REFRESH_TOKEN_EXPIRE_DAYS=30"
        echo "DEVICE_FINGERPRINT_SALT=$(openssl rand -hex 32)"
        echo "MFA_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')"
        echo "MFA_BACKUP_CODE_PEPPER=$(openssl rand -hex 32)"
        echo "MFA_BACKUP_CODE_V2_WRITER_ENABLED=false"
        echo "MFA_ENFORCE_ROLES=[]"
        echo "CSRF_PROTECTION_ENABLED=true"
        echo "HIBP_CHECK_ENABLED=false"
        echo "AUTO_SYNC_TEMPLATES=false"
        echo "GUNICORN_WORKERS=2"
        echo "RUN_MIGRATIONS_ON_STARTUP=true" # máy chủ thật có sẵn đúng dòng này (đo 25-12)
        echo "SENTRY_DSN="
        echo "MAIL_SERVER=127.0.0.1"
        echo "MAIL_PORT=1"
        echo "MAIL_USERNAME=thu"
        echo "MAIL_PASSWORD=$(openssl rand -hex 12)"
        echo "MAIL_FROM=thu@example.invalid"
        echo "MAIL_STARTTLS=false"
        echo "MAIL_SSL_TLS=false"
        echo "ZALO_ENABLED=false"
        echo "ZALO_BOT_ENABLED=false"
        echo "ADMISSION_FEE_GATE_MODE=legacy"
    } > "$DA/.env.production"
    umask 022
}

tao_chung_thu() {
    openssl req -x509 -nodes -newkey rsa:2048 -days 3 -keyout "$RA/chung-thu/privkey.pem" -out "$CA" \
        -subj "/CN=$TEN_MIEN_THU" -addext "subjectAltName=DNS:$TEN_MIEN_THU,DNS:www.$TEN_MIEN_THU" 2>/dev/null
    cp "$CA" "$RA/chung-thu/chain.pem"
    docker volume create --label com.docker.compose.project=qlts --label com.docker.compose.volume=certbot_certs qlts_certbot_certs >/dev/null
    docker run --rm -v qlts_certbot_certs:/dich -v "$RA/chung-thu:/nguon:ro" redis:7-alpine sh -c \
        "mkdir -p /dich/live/$TEN_MIEN_THU && cp /nguon/*.pem /dich/live/$TEN_MIEN_THU/ && chmod 0644 /dich/live/$TEN_MIEN_THU/*.pem"
    grep -q " $TEN_MIEN_THU\$" /etc/hosts || echo "127.0.0.1 $TEN_MIEN_THU" >> /etc/hosts
}

alembic_mot_lan() { # alembic_mot_lan <tên bước> <tham số alembic…> — đúng hình lệnh Step 6 của deploy.sh
    local ten="$1"
    shift
    chay "$ten" 1200 "${DC[@]}" run --rm -T --name "dt-mig-$STT-$$" --no-deps --entrypoint alembic backend "$@"
}

nhan_anh() { # nhan_anh cu|moi — ảnh mà `up` (không có -f rollback) sẽ dùng
    local s
    for s in backend celery-worker celery-beat frontend; do docker tag "dt-$s:$1" "qlts-$s:latest"; done
}

dung_nginx() {
    chay "nginx-anh-nen" 330 bash scripts/nginx-anh-nen.sh chuan-bi
    phai "nginx-anh-nen"
    chay "nginx-build" 600 "${DC[@]}" build nginx
    phai "nginx-build"
}

ghi_marker() { # ghi_marker <sha đang chạy> <asset-tag> — khuôn v2 của deploy.sh Step 8c
    local tam s c
    tam=$(mktemp "$OPS/.marker.XXXXXXXXXX")
    {
        printf '# marker-version\t2\n# deployed-sha\t%s\n# deployed-at\t%s\n# asset-tag\t%s\n' "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$2"
        for s in $DICH_VU; do
            c=$(docker inspect -f '{{.Id}}' "$(cid "$s")")
            printf '%s\t%s\t%s\n' "$s" "$(docker inspect -f '{{.Image}}' "$c")" "$c"
        done
    } > "$tam"
    chmod 600 "$tam"
    mv -f -- "$tam" "$OPS/last-deploy.marker"
}
marker_sha() { awk -F'\t' '$1 == "# deployed-sha" {print $2}' "$OPS/last-deploy.marker" 2>/dev/null || true; }

# Ghim năm ảnh ĐANG CHẠY vào tag lùi + bản kê — khuôn deploy.sh Step 3b.
ghim_ban_cu() {
    local s c a kd="$OPS"
    TAG="pre-${SHA_MOI:0:8}-from-${SHA_CU:0:8}-$(date -u +%Y%m%dT%H%M%SZ)"
    mkdir -m 700 -- "$kd/$TAG"
    {
        printf '# schema-version\t2\n# scope\tLOCAL-ONLY - chua publish GHCR/offsite\n# git-rev\t%s\n# target-rev\t%s\n# created\t%s\n# marker\t%s\n' \
            "$SHA_CU" "$SHA_MOI" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$OPS/last-deploy.marker"
        for s in $DICH_VU; do
            c=$(docker inspect -f '{{.Id}}' "$(cid "$s")")
            a=$(docker inspect -f '{{.Image}}' "$c")
            docker tag "$a" "qlts-$s:$TAG"
            printf '%s\t%s\t%s\t%s\t%s\n' "$s" "$c" "$a" "qlts-$s:$TAG" "PENDING_DIGEST"
        done
    } > "$kd/$TAG/rollback_manifest_$TAG.txt"
    chmod 600 "$kd/$TAG/rollback_manifest_$TAG.txt"
    export QLTS_ROLLBACK_TAG="$TAG"
    BAN_KE="$kd/$TAG/rollback_manifest_$TAG.txt"
}
dung_tag() { TAG="$1" BAN_KE="$OPS/$1/rollback_manifest_$1.txt"; export QLTS_ROLLBACK_TAG="$1"; }
ghim_luot_sau() { # tag mà Step 3b của một lượt deploy bản KẾ TIẾP để lại, lúc bản mới đang chạy trọn
    local SHA_CU="$SHA_MOI" SHA_MOI
    SHA_MOI=$(git -c user.name=thu -c user.email=thu@example.invalid commit-tree -p "$SHA_CU" -m "ban ke tiep" "$SHA_CU^{tree}")
    ghim_ban_cu
}
anh_ban_ke() { awk -F'\t' -v s="$1" '$1 == s {print $3}' "$BAN_KE"; }


dung_ban_cu() {
    muc "Dựng bản CŨ + dữ liệu giả"
    git config --global --add safe.directory '*'
    chay "clone" 300 git clone -q --no-hardlinks "$GITHUB_WORKSPACE" "$DA"; phai clone
    mkdir -p /opt/qlts-ops && chown root:root /opt/qlts-ops && mkdir -m 700 "$OPS"
    cd "$DA"
    git checkout -q --detach "$SHA_CU"
    # Ảnh ứng dụng dựng từ SHA_ANH_MOI, cây mã là SHA_MOI: hai mã ấy không được khác nhau ở thứ nào đi vào ảnh ứng dụng hay vào tệp
    # Compose của lượt deploy thường.
    kiem "anh.dung-dung-ma-ung-dung" "$(git diff --name-only "$SHA_ANH_MOI" "$SHA_MOI" -- Backend_FastAPI frontend docker-compose.yml \
        ':!Backend_FastAPI/tests' | wc -l)" 0
    kiem "nginx-hai-ban-khac-noi-dung" "$(git diff --no-renames --name-status "$SHA_CU" "$SHA_MOI" -- nginx/ | cut -c1 | sort | tr -d '\n')" "$NGINX_KHAC"
    tao_env
    local g
    for g in "$RUNNER_TEMP"/anh/*.tar.zst; do
        zstd -dcq "$g" | docker load -q >/dev/null
        rm -f -- "$g"
    done
    nhan_anh cu
    chay "nen" 300 "${DC[@]}" up -d --wait --wait-timeout 240 postgres redis; phai nen
    tao_chung_thu
    dung_nginx
    alembic_mot_lan "alembic-cu" upgrade head; phai alembic-cu
    kiem "cu.moc" "$(moc)" "$MOC_CU"
    chmod 0777 "$RA"
    chay "nap" 600 "${DC[@]}" run --rm -T --no-deps --user 0 --entrypoint bash -e CHO_PHEP_DIEN_TAP_LUI=1 -e PYTHONPATH=/app \
        -v "$DA/Backend_FastAPI/tests:/app/tests:ro" -v "$CC:/cc:ro" -v "$RA:/ra" backend \
        -c 'pip install -q --root-user-action=ignore --disable-pip-version-check pytest==8.4.2 pytest-asyncio==1.2.0 && python -B /cc/nap_lui_ban.py'
    phai nap
    grep '^NAP ' "$TEP" | tee -a "$KQ"
    chay "up-cu" 600 "${DC[@]}" up -d --no-build --wait --wait-timeout 540 backend celery-worker celery-beat frontend; phai up-cu
    ai_giu_cong
    chay "nginx-cu" 600 bash scripts/nginx-apply.sh "$TEN_MIEN_THU"
    if [ "$RC" -ne 0 ] && grep -qF "address already in use" "$TEP"; then
        # Thử lại CHỈ ở khâu dựng cụm (chưa có nginx nào từng chạy ⇒ cổng do máy CI giữ). Ở khâu đổi bản thì không: hỏng là số đo thật.
        ai_giu_cong
        "${DC[@]}" rm -sf nginx > /dev/null 2>&1 # container không mở được cổng thì bật lại sẽ thiếu mạng, không thấy backend
        sleep 10
        chay "nginx-cu-lan-2" 600 bash scripts/nginx-apply.sh "$TEN_MIEN_THU"
    fi
    phai nginx-cu
    ghi_marker "$SHA_CU" "chua-co"
    kiem "cu.qua-ten-mien" "$(ba_ma)" "200 200 401"
    BANG=$(so_bang) QUYEN=$(so_quyen)
    so "cu.so-bang" "$BANG"
    so "cu.so-quyen" "$QUYEN"
}

len_ban_moi() { # len_ban_moi <nhãn> — trình tự deploy.sh: dừng ứng dụng → migration một lần → backend+celery → frontend → nginx → marker
    local s
    git checkout -q --detach "$SHA_MOI"
    nhan_anh moi
    dung_nginx
    if [ "$KICH_BAN" = C ]; then # `nginx/` không đổi: dựng lại có ra đúng ảnh đang chạy không thì tuỳ bộ đệm. Ghi lại, rồi cho chung hẳn
        so "$1.nginx-dung-lai-ra-cung-anh" "$([ "$(docker image inspect -f '{{.Id}}' qlts-nginx:local)" = "$(anh_dang_chay nginx)" ] && echo co || echo khong)"
        docker tag "$(anh_dang_chay nginx)" qlts-nginx:local
    fi
    chay "$1-dung-app" 120 "${DC[@]}" stop -t 20 backend celery-worker celery-beat; phai "$1-dung-app"
    alembic_mot_lan "$1-alembic" upgrade head; phai "$1-alembic"
    chay "$1-up" 600 "${DC[@]}" up -d --no-build --wait --wait-timeout 540 backend celery-worker celery-beat; phai "$1-up"
    chay "$1-up-fe" 300 "${DC[@]}" up -d --no-build --no-deps --wait --wait-timeout 240 frontend; phai "$1-up-fe"
    chay "$1-nginx" 600 bash scripts/nginx-apply.sh "$TEN_MIEN_THU"; phai "$1-nginx"
    ghi_marker "$SHA_MOI" "$TAG"
    kiem "$1.moc" "$(moc)" "$MOC"
    if [ "$1" = moi ]; then # migration thật vừa chạy: đếm lại một lần, từ đây lùi hay về lại đều phải giữ nguyên
        so "$1.so-bang-cu-roi-moi" "$BANG $(so_bang)"
        khac "$1.luoc-do-da-doi" "$(so_bang)" "$BANG"
        BANG=$(so_bang) QUYEN=$(so_quyen)
    fi
    kiem "$1.so-bang" "$(so_bang)" "$BANG"
    kiem "$1.so-quyen" "$(so_quyen)" "$QUYEN"
    kiem "$1.qua-ten-mien" "$(ba_ma)" "200 200 401"
    for s in backend celery-worker celery-beat frontend; do
        kiem "$1.anh-$s" "$(anh_dang_chay "$s")" "$(docker image inspect -f '{{.Id}}' "dt-$s:moi")"
    done
    kiem "$1.nginx-dang-chay" "$(ban_nginx)" "$NGINX_BAN_MOI"
    # Tệp Compose lùi bản không có mặt trong lượt deploy thường ⇒ backend lại tự chạy migration lúc khởi động.
    kiem "$1.co-trong-backend" "$(co_backend)" true
}

cai_script() { # script của kho, chỉ thêm hai biến của chứng thư TỰ KÝ vào môi trường trống của nó. Máy thật không cần.
    git show "$SHA_MOI:scripts/rollback-keep-data.sh" \
        | sed 's|exec env -i HOME=|exec env -i NGINX_PROBE_STRICT_TLS=0 CURL_CA_BUNDLE="$CURL_CA_BUNDLE" HOME=|' > "$DOI_BAN"
    [ "$(git diff --numstat "$SHA_MOI" -- scripts/rollback-keep-data.sh | cut -f1,2 | xargs)" = "1 1" ] || { ghi "DUNG|bản cài khác bản trong kho không đúng một dòng"; exit 1; }
    lay_moc_kho
}

dung_ban_moi_de_doi() { # bản cũ → ghim → bản mới → cài script đang rà
    dung_ban_cu
    muc "Ghim bản cũ, đưa bản MỚI lên đúng trình tự deploy.sh"
    ghim_ban_cu
    BANG_CU="$BANG" QUYEN_CU="$QUYEN" V_CU=$(van_tay_het) CSDL_CU=$(van_tay_csdl)
    chay sao-luu 300 bash -c '"$@" > "$0"' "$RA/truoc.dump" "${DC[@]}" exec -T postgres pg_dump -U qlts -Fc "$CSDL"; phai sao-luu
    chay sao-luu-sql 300 bash -c '"$@" > "$0"' "$RA/truoc.sql" "${DC[@]}" exec -T postgres pg_dump --clean --if-exists -U qlts "$CSDL"; phai sao-luu-sql
    van_tay_deploy > "$RA/vt-4c"
    len_ban_moi moi
    if [ "$KICH_BAN" = C ]; then
        kiem "moi.chung-anh-nginx" "$(anh_dang_chay nginx)" "$(anh_ban_ke nginx)"
    else
        khac "moi.anh-nginx-khac-ma" "$(anh_dang_chay nginx)" "$(anh_ban_ke nginx)"
    fi
    cai_script
    local s
    for s in $DICH_VU; do ANH_MOI[$s]=$(anh_dang_chay "$s"); done
    V0=$(van_tay_het)
    CSDL0=$(ma_csdl)
    SO_CONTAINER=$(so_container)
    so "so-container" "$SO_CONTAINER"
    so "so-tep-trong-kho" "$(tr -dc '\0' < "$RA/ds-kho" | wc -c)"
}

# ── đo trạng thái thật ──────────────────────────────────────────────────────────────────────────────────────────────────
id_moi_container() { local s; for s in $DICH_VU; do docker inspect -f '{{.Id}}' "$(cid "$s")"; done | sha256sum; }
van_tay_het() { # số hàng của MỌI bảng nghiệp vụ, trừ bảng do tác vụ nền tự ghi
    sql "SELECT string_agg(t || '=' || n, ' ' ORDER BY t) FROM (SELECT table_name t, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) c FROM %I', table_name), false, true, '')))[1]::text n
         FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name !~ '^(notification|audit|user_session|user_activity|login_history|trusted_device|kpi|outbox|event)') x" | sha256sum
}
co_backend() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$(cid backend)" | sed -n 's/^RUN_MIGRATIONS_ON_STARTUP=//p'; }
bien_nginx() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$(cid nginx)" | sed -n 's/^NGINX_ADMISSION_FROZEN=//p'; }
# nginx ĐANG CHẠY mang cấu hình bản nào: tên tệp kiểm biến trong ảnh | số dòng mốc của bản mới trong cấu hình nó đọc được.
ban_nginx() {
    printf '%s|%s' "$(docker exec "$(cid nginx)" ls /docker-entrypoint.d | grep 'qlts-kiem-bien' | xargs)" \
        "$(docker exec "$(cid nginx)" nginx -T 2>/dev/null | grep -cxF '# dien tap: ban moi' || true)"
}
ma_csdl() { docker inspect -f '{{.Id}}' "$(cid postgres)" "$(cid redis)" | xargs; }
trang_thai_csdl() { docker inspect -f '{{.State.Status}}' "$(cid postgres)" "$(cid redis)" | xargs; }
# Mọi tệp trong kho, cả index của git: nội dung, quyền, giờ sửa. Thêm tệp nào cũng là khác.
chup_kho() {
    {
        find . -path ./.git -prune -o -type f -print0
        find .git -maxdepth 1 -name 'index*' -print0
    } | LC_ALL=C sort -z > "$RA/ds-kho"
    xargs -0 -a "$RA/ds-kho" stat -c '%a %y %n' && xargs -0 -a "$RA/ds-kho" sha256sum
}
lay_moc_kho() { chup_kho > "$RA/kho-goc"; }
kho_khac() { chup_kho | diff "$RA/kho-goc" - | awk '/^[<>]/ {print $NF}' | sort -u | sed -n 1,5p | xargs; } # tên tệp đã khác so với mốc
con_lai() { grep -lsz '^QLTS_KEEP_DATA_RUN=' /proc/[0-9]*/environ 2>/dev/null | cut -d/ -f3 || true; } # tiến trình của script đổi bản và mọi lệnh con
cho_ranh() { # cho_ranh [hạn giây]: đợi tới khi không ai giữ khoá đổi bản; in số giây, 0 là rảnh ngay lần hỏi đầu
    local t0=$SECONDS
    ! flock -n "$KHOA" true || { echo 0; return 0; } # SECONDS là giây nguyên: chỉ cần đồng hồ nhảy giây giữa hai lần đọc là ra 1
    while ! flock -n "$KHOA" true; do [ $((SECONDS - t0)) -lt "${1:-600}" ] || { echo "qua-han"; return 0; }; sleep 1; done
    echo $((SECONDS - t0))
}
trong() { [ "$1" -le "$2" ] 2>/dev/null && echo dung || echo "sai($1)"; } # trong <giây> <trần>
marker_khop_anh() { # số hàng của marker có ảnh đúng với container đang chạy: thứ Step 3b của deploy.sh đòi đủ năm
    local s n=0 a
    for s in $DICH_VU; do
        a=$(docker inspect -f '{{.Image}}' "$("${DC[@]}" ps -q "$s")" 2>/dev/null) || a=""
        [ -z "$a" ] || [ "$(awk -F'\t' -v s="$s" '$1 == s {print $2}' "$OPS/last-deploy.marker" 2>/dev/null)" != "$a" ] || n=$((n + 1))
    done
    echo "$n"
}
marker_khop() { # số hàng của marker có ảnh VÀ mã container đúng với container đang chạy
    local s n=0
    for s in $DICH_VU; do
        [ "$(awk -F'\t' -v s="$s" '$1 == s {print $2 " " $3}' "$OPS/last-deploy.marker" 2>/dev/null)" != "$(docker inspect -f '{{.Image}} {{.Id}}' "$("${DC[@]}" ps -q "$s")" 2>/dev/null)" ] || n=$((n + 1))
    done
    echo "$n"
}
ten_container() { docker ps -a --filter label=com.docker.compose.project=qlts --format '{{.Names}}' | grep -cxE 'qlts-(backend|celery-beat|celery-worker|frontend|nginx)-1' || true; } # lệnh gõ tay trong sổ gọi container bằng tên
so_anh_moi_da_giu() { # số ảnh của bản mới đang được giữ dưới tag riêng, đúng mã
    local s n=0
    for s in $DICH_VU; do [ "$(docker image inspect -f '{{.Id}}' "qlts-$s:kept-$SHA_MOI" 2>/dev/null)" != "${ANH_MOI[$s]}" ] || n=$((n + 1)); done
    echo "$n"
}
so_container() { docker ps -aq --filter label=com.docker.compose.project=qlts --filter label=com.docker.compose.oneoff=False | wc -l; }

do_tron() { # do_tron <nhãn> <cu|moi>: máy ở TRỌN một bản, đọc từ máy chứ không từ dòng chữ script in ra
    local n="$1" s can sha nginx
    if [ "$2" = cu ]; then sha="$SHA_CU" nginx="10-qlts-kiem-bien.sh|0"; else sha="$SHA_MOI" nginx="$NGINX_BAN_MOI"; fi
    for s in $DICH_VU; do
        if [ "$2" = cu ]; then can=$(anh_ban_ke "$s"); else can="${ANH_MOI[$s]}"; fi
        kiem "$n.anh-$s" "$(anh_dang_chay "$s")" "$can"
        kiem "$n.so-lan-tu-khoi-dong-$s" "$(docker inspect -f '{{.RestartCount}}' "$(cid "$s")")" 0
    done
    kiem "$n.co-trong-backend" "$(co_backend)" false
    khac "$n.bo-qua-migration" "$(dem_nhat_ky 'Skipping Alembic migrations')" 0
    kiem "$n.khong-chay-migration" "$(dem_nhat_ky 'Running Alembic migrations')" 0
    kiem "$n.kho-nguyen-tung-byte" "$(kho_khac)" ""
    kiem "$n.khong-chep-tep-env" "$(find "$OPS" -name '.env*' ! -type l | wc -l)" 0
    kiem "$n.postgres-redis-khong-bi-dung-lai" "$(ma_csdl)|$(trang_thai_csdl)" "$CSDL0|running running"
    kiem "$n.moc" "$(moc)" "$MOC"
    kiem "$n.anh-co-tep-migration-moi" "$(docker exec "$(cid backend)" sh -c "ls alembic/versions" | grep -c "^$MOC_MOI" || true)" "$([ "$2" = cu ] && echo 0 || echo 1)"
    kiem "$n.so-bang" "$(so_bang)" "$BANG"
    kiem "$n.so-quyen" "$(so_quyen)" "$QUYEN"
    kiem "$n.qua-ten-mien" "$(ba_ma)" "200 200 401"
    chay "$n-celery" 90 "${DC[@]}" exec -T celery-worker celery -A app.celery_app inspect ping -t 15
    kiem "$n.celery-tra-loi" "$RC$(grep -c 'pong' "$TEP" || true)" "01"
    kiem "$n.marker" "$(marker_sha)" "$sha"
    kiem "$n.marker-khop-container" "$(marker_khop)" 5
    kiem "$n.nginx-dang-chay" "$(ban_nginx)" "$nginx"
    kiem "$n.can-gat-dong-bang-giu-nguyen" "$(bien_nginx)" "$CAN_GAT"
    kiem "$n.con-giu-du-anh-ban-moi" "$(so_anh_moi_da_giu)" 5
    kiem "$n.khong-thua-container" "$(so_container)|$(ten_container)" "$SO_CONTAINER|5"
    kiem "$n.khong-con-tien-trinh" "$(con_lai | wc -l)" 0
    kiem "$n.khoa-ranh" "$(cho_ranh)" 0
    kiem "$n.du-lieu-nguyen-ven" "$(van_tay_het)" "$V0"
}

# ── gọi script đổi bản ──────────────────────────────────────────────────────────────────────────────────────────────────
doi_ban() { chay "$1" 1000 env -C / bash "$DOI_BAN" "$2"; } # đứng ở / để chắc nó không dựa vào thư mục đang đứng. QLTS_ROLLBACK_TAG đã export ở ghim_ban_cu
dat_ve() { # dat_ve <nhãn> <to-old|to-new> [bản, khi dùng tag của lượt khác]: bước vừa chạy phải thoát 0 và báo HOÀN TẤT đúng bản
    local sha="${3:-$SHA_CU}"
    [ "$2" = to-old ] || sha="$SHA_MOI"
    kiem "$1.thoat-0" "$RC" 0
    co_dong "$1.in-dat" "HOÀN TẤT: trang web đang chạy trọn bản $sha"
    so "$1.giay" "$GIAY"
    [ "$RC" = 0 ] || { tail -n 40 "$TEP" | cut -c1-260; chan_doan; return 0; }
    local s nho=99999 tuoi
    for s in backend celery-worker celery-beat frontend; do
        tuoi=$(($(date +%s) - $(date -d "$(docker inspect -f '{{.State.StartedAt}}' "$(cid "$s")")" +%s)))
        [ "$tuoi" -ge "$nho" ] || nho=$tuoi
    done
    so "$1.dich-vu-moi-len-nhat-giay" "$nho"
    kiem "$1.bon-dich-vu-chay-lien-du-30-giay" "$([ "$nho" -ge 30 ] && echo du || echo "$nho")" du
}
doi_ban_hai_lan_len_lai() { # doi_ban_hai_lan_len_lai <nhãn> <lệnh> <bản đích> <ảnh nginx bản đích>
    local t0=$SECONDS
    chay_nen "$1" "$2"
    kiem "$1.nginx-da-doi" "$(doi_den 600 "[ \"\$(anh_dang_chay nginx)\" = $4 ]")" 1
    docker restart -t 2 "$(cid celery-worker)" > /dev/null # để script phải đợi nó đủ 30 giây
    kiem "$1.chi-con-doi" "$(doi_den 60 "[ \"\$(marker_sha)\" = $3 ]")" 1
    sleep 3
    docker restart -t 2 "$(cid celery-beat)" > /dev/null # cái đã chạy đủ lâu lại khởi động lại trong lúc script đợi cái kia
    kiem "$1.script-van-dang-doi" "$(kill -0 "$NEN" 2> /dev/null && echo 1)" 1
    RC=0; wait "$NEN" || RC=$?
    GIAY=$((SECONDS - t0))
    loc < "$RA/nen" > "$TEP"
    ghi "BUOC|$STT|$1|rc=$RC|${GIAY}s"
    dat_ve "$1" "$2"
}
doi_ban_dat() { doi_ban "$1" "$2"; dat_ve "$@"; }
doi_ban_dung() { # doi_ban_dung <nhãn> <lệnh> <chuỗi phải thấy>: phải thoát KHÁC 0 và không đổi gì
    local truoc
    truoc=$(id_moi_container)
    doi_ban "$1" "$2"
    khac "$1.tu-dung" "$RC" 0
    co_dong "$1.noi-ro" "$3"
    co_dong "$1.bao-chua-doi-gi" "Lượt này CHƯA đổi gì."
    kiem "$1.khong-doi-container" "$(id_moi_container)" "$truoc"
    kiem "$1.kho-nguyen-tung-byte" "$(kho_khac)" ""
}
do_dang() { # do_dang <nhãn>: máy đang dở dang. Kho vẫn nguyên; deploy.sh THẬT chỉ được đi tiếp khi năm dịch vụ còn khớp marker
    local s cu=0 khop
    for s in $DICH_VU; do [ "$(anh_dang_chay "$s" 2>/dev/null)" != "$(anh_ban_ke "$s")" ] || cu=$((cu + 1)); done
    so "$1.dich-vu-o-anh-cu" "$cu/5"
    so "$1.marker" "$(marker_sha | cut -c1-8)"
    so "$1.trang-web" "$(ba_ma)"
    so "$1.so-container" "$(so_container)"
    kiem "$1.kho-nguyen-tung-byte" "$(kho_khac)" ""
    khop=$(marker_khop_anh)
    so "$1.marker-khop-anh" "$khop/5"
    deploy_that "$1-deploy"
    if [ "$khop" = 5 ]; then toi_lenh_dung_anh "$1-deploy"; else
        kiem "$1-deploy.dung-truoc-khi-dung-anh" "$(grep -c 'DIEN-TAP: toi lenh dung anh' "$TEP" || true)" 0
        s=$(grep -oE 'backend KHÔNG chạy để kiểm|G2 ĐỎ|THIẾU marker|LỆCH marker|không thấy container đang chạy' "$TEP" | sort -u | paste -sd,)
        so "$1-deploy.dung-o" "$s"
        khac "$1-deploy.dung-o-cong-cua-no" "$s" ""
    fi
}
# deploy_that <nhãn>: deploy.sh THẬT trên cây đang có, chỉ chặn đúng lệnh dựng ảnh của Step 4: tới đó là mọi cổng trước nó đã cho qua.
deploy_that() {
    local truoc
    if [ ! -x "$RA/bin-deploy/docker" ]; then
        mkdir -p "$RA/bin-deploy"
        {
            printf '#!/usr/bin/env bash\nreadonly THAT=%q\n' "$(command -v docker)"
            cat << 'VO'
case " $* " in *" compose "*" build "*) echo "DIEN-TAP: toi lenh dung anh" >&2; exit 97 ;; esac
exec "$THAT" "$@"
VO
        } > "$RA/bin-deploy/docker"
        chmod 755 "$RA/bin-deploy/docker"
    fi
    truoc=$(id_moi_container)
    chay "$1" 300 env PATH="$RA/bin-deploy:$PATH" SHA_MONG_DOI="$SHA_MOI" bash scripts/deploy.sh
    khac "$1.dung-giua-chung" "$RC" 0
    kiem "$1.khong-doi-container" "$(id_moi_container)" "$truoc"
    lay_moc_kho # deploy.sh tự ghi tệp của nó vào kho
}
toi_lenh_dung_anh() { co_dong "$1.toi-lenh-dung-anh" "DIEN-TAP: toi lenh dung anh"; }
chen_script() { # chen_script <tên> <thân>: thay một script con bằng vỏ này; bản thật nằm cạnh nó với đuôi .that.sh
    mv "scripts/$1.sh" "scripts/$1.that.sh"
    printf '#!/usr/bin/env bash\n%s\n' "$2" > "scripts/$1.sh"
}
tra_script() { mv -f "scripts/$1.that.sh" "scripts/$1.sh"; }

vua_tao() { # đợi Compose TẠO container thay cho dịch vụ ấy: dừng ngay lúc này thì container cũ còn, container mới chưa chạy
    local ten # so TÊN tạm `<mã cũ>_qlts-<dv>-1`, không so nhãn: container đo của nginx-verify.sh chạy từ ảnh Compose dựng nên cũng mang nhãn `nginx`
    while read -r ten; do case "$ten" in *"_qlts-$1-1") return 0 ;; esac; done < <(timeout 120 docker events \
        --filter type=container --filter event=create --format '{{.Actor.Attributes.name}}')
    return 1
}
doi_den() { # doi_den <hạn giây> <điều kiện>: in 1 khi điều kiện đúng, 0 khi quá hạn
    local t0=$SECONDS
    until eval "$2" > /dev/null 2>&1; do [ $((SECONDS - t0)) -lt "$1" ] || { echo 0; return 0; }; sleep 0.1; done
    echo 1
}
readonly DANG_THU_NGINX='[ -n "$("${DC[@]}" --profile candidate ps -q nginx-candidate)" ]'
NEN=""
chay_nen() { # chay_nen <nhãn> <lệnh>: chạy script trong một phiên riêng, PID của nó ở NEN
    STT=$((STT + 1))
    TEP="$NK/$(printf '%02d' "$STT")-$1.log"
    setsid bash "$DOI_BAN" "$2" > "$RA/nen" 2>&1 < /dev/null &
    NEN=$!
}
giet_khi() { # giet_khi <nhãn> <lệnh> <điều kiện>: chạy, đợi điều kiện đúng rồi SIGKILL cả PHIÊN (`timeout` tự tách nhóm), như mất điện
    local trung
    chay_nen "$1" "$2"
    trung=$(doi_den 120 "$3")
    pkill -KILL -s "$NEN" || true
    RC=0; wait "$NEN" 2>/dev/null || RC=$?
    doi_den 5 "! pgrep -s $NEN" > /dev/null
    loc < "$RA/nen" > "$TEP"
    kiem "$1.giet-dung-luc" "$trung|$RC|$(pgrep -c -s "$NEN" || true)" "1|137|0"
    kiem "$1.chua-in-dat" "$(grep -c 'HOÀN TẤT' "$TEP" || true)" 0
}
giet_rieng_script() { # giet_rieng_script <nhãn>: SIGKILL chỉ script, bước nó đang gọi thì để nguyên
    kill -KILL "$NEN" || true
    wait "$NEN" 2>/dev/null || true
    loc < "$RA/nen" > "$TEP"
    kiem "$1.script-da-chet" "$(kill -0 "$NEN" 2>/dev/null && echo con || echo chet)" chet
    khac "$1.buoc-cuoi-con-chay" "$(con_lai | wc -l)" 0
}
tiep_quan() { # tiep_quan <nhãn>: bước vừa chạy phải tự lo xong bước cuối của lượt đã chết, không bắt người trực gõ gì thêm
    co_dong "$1.noi-ro" "Đó là bước cuối của một lượt đổi bản đã chết. Đợi nó tự xong"
    so "$1.phai-bao-no-dung" "$(grep -c 'Chưa xong: dừng nó' "$TEP" || true)"
    kiem "$1.khong-dua-lenh-kill" "$(grep -c kill "$TEP" || true)" 0
    kiem "$1.khong-con-tien-trinh" "$(con_lai | wc -l)" 0
    kiem "$1.khoa-ranh" "$(flock -n "$KHOA" true && echo ranh || echo ban)" ranh
}
tiep_quan_khi_docker_treo() { # tiep_quan_khi_docker_treo <nhãn> <lệnh>: dọn được bước cũ rồi dừng ở Docker, và không nói là chưa đổi gì
    doi_ban "$1" "$2"
    kiem "$1.tu-dung" "$RC" 1
    so "$1.giay" "$GIAY"
    tiep_quan "$1"
    co_dong "$1.noi-dung-benh" "hoặc không trả lời trong 60 giây"
    co_dong "$1.co-the-dang-do" "CHƯA XONG"
}

# ── cửa sổ lệnh thật (pty) ──────────────────────────────────────────────────────────────────────────────────────────────
dau_nhac() { { grep -aoE '<<[0-9]+>>' "$CS/man-hinh" || true; } | wc -l; }
bam() { # bam <lệnh điều khiển của cua-so.py>
    kill -0 "$CS_PY" 2>/dev/null || { ghi "DUNG|cửa sổ lệnh đã mất"; exit 1; }
    printf '%s\n' "$1" > "$CS/lenh"
}
cua_so_mo() { # cua_so_mo <tên>: một cửa sổ mới, như người trực vừa nối vào máy
    [ -z "$CS_PY" ] || { kill "$CS_PY" 2>/dev/null || true; wait "$CS_PY" 2>/dev/null || true; }
    CS="$RA/cua-so-$1"
    mkdir -m 700 -- "$CS"
    mkfifo "$CS/lenh"
    : > "$CS/man-hinh"
    setsid env -i -C / HOME=/root PATH="$PATH" TERM=xterm-256color LANG=C.UTF-8 CURL_CA_BUNDLE="$CURL_CA_BUNDLE" \
        python3 "$CC/cua-so.py" "$CS" > "$CS/loi" 2>&1 < /dev/null &
    CS_PY=$!
    [ "$(doi_den 15 '[ "$(dau_nhac)" != 0 ]')" = 1 ] || { ghi "DUNG|không mở được cửa sổ lệnh"; tail -n 5 "$CS/loi"; exit 1; }
}
bat_dau_go() { # bat_dau_go <nhãn> <lệnh>: gõ lệnh, không đợi nó xong
    STT=$((STT + 1))
    TEP="$NK/$(printf '%02d' "$STT")-$1.log"
    GO_TEN="$1" GO_STT="$STT" GO_TEP="$TEP" GO_N=$(dau_nhac) GO_VT=$(stat -c %s "$CS/man-hinh") GO_T0=$SECONDS
    bam "go $2"
}
ket_thuc_go() { # ket_thuc_go <hạn giây>: đợi dấu nhắc trở lại; đặt RC, GIAY, TEP như `chay`
    RC=124
    [ "$(doi_den "$1" "[ \"\$(dau_nhac)\" -gt $GO_N ]")" = 0 ] || RC=$(grep -aoE '<<[0-9]+>>' "$CS/man-hinh" | tail -1 | tr -d '<>')
    GIAY=$((SECONDS - GO_T0)) TEP="$GO_TEP"
    tail -c +$((GO_VT + 1)) "$CS/man-hinh" | loc > "$TEP"
    ghi "BUOC|$GO_STT|$GO_TEN|rc=$RC|${GIAY}s"
}
go() { bat_dau_go "$1" "$3"; ket_thuc_go "$2"; } # go <nhãn> <hạn giây> <lệnh>
cua_so_vao() { cua_so_mo "$1"; go "$1-vao" 15 "cd /opt/qlts && export QLTS_ROLLBACK_TAG=\"$TAG\""; }
ctrl_c() { # ctrl_c <nhãn> <số lần bấm>: bấm, đợi dấu nhắc; phải trở lại trong 1 phút và không để lại tiến trình nào
    local i t0=$SECONDS
    for i in $(seq 1 "$2"); do bam ctrl-c; sleep 0.3; done
    ket_thuc_go 90
    so "$1.dau-nhac-tro-lai-sau-giay" "$((SECONDS - t0))"
    kiem "$1.dau-nhac-trong-1-phut" "$(trong $((SECONDS - t0)) 62)" dung
    kiem "$1.ma-thoat" "$RC" 130
    co_dong "$1.bao-dang-dung" "Đang dừng bước đang chạy"
    kiem "$1.khong-con-tien-trinh" "$(con_lai | wc -l)" 0
    kiem "$1.khoa-ranh" "$(cho_ranh 20)" 0
}

# ── L ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
khoi_so() { # khoi_so <tệp ra>: khối lệnh của §8.5, đã điền tag
    awk '/^### 8\.5\./ {t = 1; next} t && /^##/ {exit} t' Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md \
        | awk '/^```bash/ && !x {g = 1; next} /^```/ {if (g) x = 1; g = 0} g && !/^#/' | sed "s|\"<tag ấy>\"|\"$TAG\"|" > "$1"
    kiem "so.khoi-lenh-dung-khuon" "$(grep -cxF -e 'cd /opt/qlts || exit 1' -e "export QLTS_ROLLBACK_TAG=\"$TAG\"" \
        -e 'bash scripts/rollback-keep-data.sh to-old' "$1")|$(wc -l < "$1")" "3|3"
}
kich_ban_L() {
    local truoc p
    dung_ban_moi_de_doi

    muc "Một lệnh vận hành khác đang giữ khoá: bảo chờ, không đưa lệnh kill"
    flock "$KHOA" sleep 15 &
    p=$!
    kiem "khoa-cua-lenh-khac.da-giu" "$(doi_den 5 '! flock -n "$KHOA" true')" 1
    doi_ban_dung khoa-cua-lenh-khac to-old "đang có lượt deploy hoặc một lệnh vận hành khác. Chờ nó xong rồi chạy lại, đừng giết nó"
    kiem "khoa-cua-lenh-khac.khong-dua-lenh-kill" "$(grep -c kill "$TEP" || true)" 0
    wait "$p" || true

    muc "Kế hoạch ghi dở từ lượt trước, ở cả hai chiều: các lượt dưới đây phải tự lập lại"
    mkdir -p -- "$OPS/$TAG/qlts"
    printf 'do\n' > "$OPS/$TAG/qlts/rollback_plan_$TAG.txt"
    printf 'do\n' > "$OPS/$TAG/qlts/rollback_plan_kept-$SHA_MOI.txt.sha256"

    muc "Kho đang có đủ thứ dở dang: nginx.conf sửa tay khác phần đã git add, tệp ngoài git, tệp bị ignore, khoá index, hai dòng cờ"
    cp -p .env.production "$RA/env-truoc"
    printf '# da git add\n' >> nginx/nginx.conf
    git add nginx/nginx.conf
    printf '# tren dia\n' >> nginx/nginx.conf
    : > nginx/templates/la.template
    : > nginx/thu.log
    : > .git/index.lock
    printf 'RUN_MIGRATIONS_ON_STARTUP=True\n' >> .env.production
    kiem "do-dang.git-thay-du" "$(git status --porcelain --untracked-files=all --ignored -- nginx/ | cut -c1-2 | LC_ALL=C sort | tr -d ' \n')" "!!??MM"
    lay_moc_kho

    muc "Về bản cũ: gõ ĐÚNG khối lệnh của sổ, trong một cửa sổ còn sót bảy biến trỏ sang chỗ khác"
    khoi_so "$RA/khoi-so"
    cua_so_mo thang
    go cua-so-tostop 15 "stty -a | grep -o '.tostop'"
    so "cua-so.tostop" "$(grep -oxE '.?tostop' "$TEP" | sed -n 1p)"
    go bien-sot 15 "export RUN_MIGRATIONS_ON_STARTUP=true NGINX_ADMISSION_FROZEN=true QLTS_ENV_FILE=khac.env QLTS_COMPOSE_ENV_FILE=khac.env QLTS_COMPOSE_EXTRA='-p khac' COMPOSE_PROJECT_NAME=khac QLTS_NGINX_DOCKERFILE=/khong/co"
    go so-dong-1 15 "$(sed -n 1p "$RA/khoi-so")"
    go so-dong-2 15 "$(sed -n 2p "$RA/khoi-so")"
    go giu-khoa-8-1 15 "exec 9>>$KHOA && flock -n 9"
    go tu-giu-khoa 60 "$(sed -n 3p "$RA/khoi-so")"
    kiem "tu-giu-khoa.tu-choi" "$RC" 1
    co_dong "tu-giu-khoa.noi-ai-giu" "chính cửa sổ lệnh này đang giữ khoá"
    co_dong "tu-giu-khoa.noi-cach-nha" "\`exec 9>&-\` rồi chạy lại"
    co_dong "tu-giu-khoa.chua-doi-gi" "Lượt này CHƯA đổi gì."
    go nha-khoa-8-1 15 "exec 9>&-"
    bat_do ve-cu
    go ve-cu 1000 "$(sed -n 3p "$RA/khoi-so")"
    dat_ve ve-cu to-old
    tat_do ve-cu
    do_tron ve-cu cu

    muc "Chạy lại khi đã ở bản cũ: không đụng container nào"
    truoc=$(id_moi_container)
    go ve-cu-lan-2 300 "bash scripts/rollback-keep-data.sh to-old"
    dat_ve ve-cu-lan-2 to-old
    kiem "ve-cu-lan-2.khong-doi-container" "$(id_moi_container)" "$truoc"

    muc "Về lại bản mới trong cùng cửa sổ, bằng ảnh còn trên máy"
    bat_do ve-moi
    go ve-moi 1000 "bash scripts/rollback-keep-data.sh to-new"
    dat_ve ve-moi to-new
    tat_do ve-moi
    do_tron ve-moi moi
    truoc=$(id_moi_container)
    go ve-moi-lan-2 300 "bash scripts/rollback-keep-data.sh to-new"
    dat_ve ve-moi-lan-2 to-new
    kiem "ve-moi-lan-2.khong-doi-container" "$(id_moi_container)" "$truoc"

    muc "Dọn phần dở dang, về bản cũ, rồi deploy.sh THẬT chạy ngay: tới được lệnh dựng ảnh mà không phải trả lại gì"
    rm -- .git/index.lock nginx/templates/la.template nginx/thu.log
    git restore --source=HEAD --staged --worktree -- nginx/
    cat "$RA/env-truoc" > .env.production
    lay_moc_kho
    doi_ban_dat ve-cu-lan-3 to-old
    do_tron ve-cu-lan-3 cu
    kiem "ve-cu-lan-3.cay-nginx-la-cua-head" "$(git status --porcelain --untracked-files=all --ignored -- nginx/ | wc -l)" 0
    deploy_that deploy-ngay-sau-khi-lui
    toi_lenh_dung_anh deploy-ngay-sau-khi-lui

    muc "Lên lại bản mới theo đúng trình tự deploy.sh"
    len_ban_moi len-lai
    kiem "len-lai.du-lieu-nguyen-ven" "$(van_tay_het)" "$V0"

    muc "§8.1 Step 3, NGUYÊN lệnh của sổ, bản sao bị cắt cụt như rớt mạng: CSDL phải còn nguyên như trước"
    local bang_moi="$BANG" quyen_moi="$QUYEN" v_moi="$V0" truoc
    for p in $DICH_VU; do ANH_MOI[$p]=$(anh_dang_chay "$p"); done
    lay_moc_kho
    { echo "export POSTGRES_DB=$CSDL" # cửa sổ mới, chưa nạp tệp env: máy diễn tập chỉ khác tên CSDL
        so_van_hanh | awk '/^# Step 3: Restore DB/ {t = 1} t && /^$/ {exit} t' | sed 's|^BAN_SAO=prod_.*|BAN_SAO="$1"|'; } > "$RA/step-3"
    kiem "8-1.lenh-dung-khuon" "$(grep -cxF 'BAN_SAO="$1"' "$RA/step-3")|$(grep -cF 'BEGIN; DROP SCHEMA public CASCADE' "$RA/step-3")" "1|1"
    sql "UPDATE lead SET full_name = full_name || '-hong'"
    head -c $(($(stat -c %s "$RA/truoc.dump") - 300)) "$RA/truoc.dump" > "$RA/truoc-cut.dump"
    truoc=$(van_tay_csdl)
    chay 8-1-dut 600 bash "$RA/step-3" "$RA/truoc-cut.dump"
    khac "8-1-dut.do" "$RC" 0
    kiem "8-1-dut.khong-bao-xong" "$(grep -c 'KHÔI PHỤC XONG' "$TEP" || true)" 0
    co_dong "8-1-dut.noi-chay-lai" "chạy lại cả bước này"
    kiem "8-1-dut.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"

    muc "Khối ấy lúc một lệnh vận hành khác đang giữ khoá: tự dừng, chưa chạm CSDL"
    flock "$KHOA" sleep 20 &
    p=$!
    kiem "8-1-khoa-ban.da-giu" "$(doi_den 5 '! flock -n "$KHOA" true')" 1
    chay 8-1-khoa-ban 60 bash "$RA/step-3" "$RA/truoc.dump"
    kiem "8-1-khoa-ban.thoat" "$RC" 1
    co_dong "8-1-khoa-ban.noi-ro" "Khoá deploy đang bận"
    kiem "8-1-khoa-ban.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"
    wait "$p" || true

    muc "Đang khôi phục thì lượt khác không chen vào được; rồi cửa sổ lệnh mất: khoá tự nhả, mà phiên trong CSDL còn chạy nên gõ lại khối ngay thì nó chưa bắt đầu; phiên ấy hết thì CSDL nguyên như trước"
    ghim_bang 50
    khoi_phuc_nen 8-1-mat-dien
    kiem "8-1-mat-dien.dang-giu-khoa" "$(flock -n "$KHOA" true && echo ranh || echo ban)" ban
    doi_ban_dung 8-1-mat-dien-to-old to-old "đang có lượt deploy hoặc một lệnh vận hành khác"
    pkill -KILL -s "$NEN" || true
    wait "$NEN" 2> /dev/null || true
    nhat_ky_nen
    kiem "8-1-mat-dien.khoa-ranh" "$(cho_ranh 20)" 0
    kiem "8-1-mat-dien.phien-con-chay" "$(phien_khoi_phuc)" 1
    chay 8-1-go-lai-ngay 90 bash "$RA/step-3" "$RA/truoc.dump"
    kiem "8-1-go-lai-ngay.thoat" "$RC" 1
    co_dong "8-1-go-lai-ngay.noi-ro" "CHƯA BẮT ĐẦU: postgres không trả lời, hoặc phiên của một lượt khôi phục trước còn chạy"
    kiem "8-1-go-lai-ngay.khong-ket-luan-gi" "$(grep -c 'KHÔI PHỤC' "$TEP" || true)" 0
    nha_bang
    kiem "8-1-mat-dien.phien-tu-het" "$(doi_den 60 '[ "$(phien_khoi_phuc)" = 0 ]')" 1
    kiem "8-1-mat-dien.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"

    muc "postgres chết giữa lúc khôi phục rồi lên lại: khối tự hỏi lại CSDL và nói đúng là còn nguyên"
    ghim_bang 50
    khoi_phuc_nen 8-1-postgres-chet
    docker kill "$(cid postgres)" > /dev/null
    sleep 15
    kiem "8-1-postgres-chet.khoi-van-dang-hoi" "$(kill -0 "$NEN" 2> /dev/null && echo 1)" 1
    docker start "$(cid postgres)" > /dev/null
    RC=0; wait "$NEN" || RC=$?
    nha_bang
    nhat_ky_nen
    kiem "8-1-postgres-chet.thoat" "$RC" 1
    co_dong "8-1-postgres-chet.noi-dung" "KHÔI PHỤC ĐỎ, CSDL còn nguyên như trước"
    kiem "8-1-postgres-chet.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"

    muc "postgres chết hẳn quá năm phút: khối nói là CHƯA BIẾT và in lệnh hỏi; bật lại postgres rồi chạy ĐÚNG lệnh ấy thì có câu trả lời"
    ghim_bang 50
    khoi_phuc_nen 8-1-chua-biet
    docker stop -t 1 "$(cid postgres)" > /dev/null
    RC=0; wait "$NEN" || RC=$?
    nha_bang 2> /dev/null || true
    nhat_ky_nen
    kiem "8-1-chua-biet.thoat" "$RC" 1
    co_dong "8-1-chua-biet.noi-ro" "CHƯA BIẾT đã khôi phục hay chưa"
    kiem "8-1-chua-biet.khong-bao-xong-khong-bao-nguyen" "$(grep -cE 'KHÔI PHỤC (XONG|ĐỎ)' "$TEP" || true)" 0
    docker start "$(cid postgres)" > /dev/null
    kiem "8-1-chua-biet.postgres-len-lai" "$(doi_den 60 'sql "SELECT 1"')" 1
    awk '/^[(]cd / {t = 1} t' "$TEP" > "$RA/lenh-hoi"
    chay 8-1-chua-biet-hoi 90 env -C / bash "$RA/lenh-hoi"
    kiem "8-1-chua-biet-hoi.tra-loi" "$RC|$(tail -n 1 "$TEP")" "0|nguyen"
    kiem "8-1-chua-biet.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"
    CSDL0=$(ma_csdl)

    muc "Lệnh khôi phục CŨ của sổ (pg_restore --clean) lên CSDL có bảng mới: chỉ ghi lại kết quả"
    lenh_cu() { chay "$1" 600 bash -c 'cat "$0" | "$@"' "$2" "${DC[@]}" exec -T postgres pg_restore -U qlts -d "$CSDL" --clean --if-exists --no-owner --no-acl; }
    lenh_cu 8-1-lenh-cu "$RA/truoc.dump"
    so "8-1-lenh-cu.ma-thoat" "$RC"
    so "8-1-lenh-cu.so-loi" "$(grep -c 'pg_restore: error' "$TEP" || true)"
    so "8-1-lenh-cu.lead-con-ban-hong" "$(sql "SELECT count(*) FILTER (WHERE full_name LIKE '%-hong') || ' trong ' || count(*) FROM lead")"
    so "8-1-lenh-cu.moc-va-so-bang" "$(moc) $(so_bang)"

    muc "Lệnh cũ ấy mà đứt: mốc đọc được, khoá ngoại chỉ còn của bảng mới, không lệnh đổi bản nào được đi tiếp"
    lenh_cu 8-1-cu-dut "$RA/truoc-cut.dump"
    khac "8-1-cu-dut.do" "$RC" 0
    kiem "8-1-cu-dut.moc-van-doc-duoc" "$(moc)" "$MOC_CU"
    khac "8-1-cu-dut.con-khoa-ngoai-cua-bang-moi" "$(khoa_ngoai)" 0
    so "8-1-cu-dut.khoa-ngoai-va-so-bang" "$(khoa_ngoai) $(so_bang)"
    so "8-1-cu-dut.trang-web" "$(ba_ma)"
    doi_ban_dung 8-1-cu-dut-to-old to-old "không đọc được mốc lược đồ của CSDL, hoặc nó đang khôi phục dở dang"
    doi_ban_dung 8-1-cu-dut-to-new to-new "không đọc được mốc lược đồ của CSDL, hoặc nó đang khôi phục dở dang"

    muc "§8.1 Step 3, NGUYÊN lệnh của sổ, chạy trọn: CSDL trùng bản sao. Năm container còn nguyên bản mới: không lệnh nào đưa bản mới lên"
    chay 8-1-sach 600 bash "$RA/step-3" "$RA/truoc.dump"; phai 8-1-sach
    kiem "8-1-sach.trung-ban-sao" "$(van_tay_csdl)" "$CSDL_CU"
    kiem "8-1-sach.moc" "$(moc)" "$MOC_CU"
    van_tay_lech 8-1-sach
    kiem "8-1-sach.so-bang" "$(so_bang)" "$BANG_CU"
    kiem "8-1-sach.du-lieu" "$(van_tay_het)" "$V_CU"
    so "8-1-sach.khoa-ngoai-va-so-bang" "$(khoa_ngoai) $(so_bang)"
    sql "UPDATE lead SET full_name = full_name || '-hong'"
    mkdir -p "$RA/bin-mat"
    printf '#!/usr/bin/env bash
case " $* " in *" -e PGAPPNAME="*) %q "$@"; echo "DIEN-TAP: mat loi dap" >&2; exit 1 ;; esac
exec %q "$@"
' "$(command -v docker)" "$(command -v docker)" > "$RA/bin-mat/docker"
    chmod 755 "$RA/bin-mat/docker"
    chay 8-1-mat-loi-dap 600 env PATH="$RA/bin-mat:$PATH" bash "$RA/step-3" "$RA/truoc.dump"
    kiem "8-1-mat-loi-dap.thoat" "$RC" 0
    co_dong "8-1-mat-loi-dap.da-mat" "DIEN-TAP: mat loi dap"
    co_dong "8-1-mat-loi-dap.van-ket-luan-xong" "KHÔI PHỤC XONG"
    kiem "8-1-mat-loi-dap.trung-ban-sao" "$(van_tay_csdl)" "$CSDL_CU"
    so "8-1-sach.trang-web" "$(ba_ma)"
    doi_ban_dung 8-1-to-new to-new "CSDL đang ở mốc $MOC_CU, còn thiếu migration của bản $SHA_MOI"
    MOC="$MOC_CU" BANG="$BANG_CU" QUYEN="$QUYEN_CU" V0="$V_CU"
    doi_ban_dat 8-1-ve-cu to-old
    do_tron 8-1-ve-cu cu
    doi_ban_dung 8-1-to-new-lan-2 to-new "CSDL đang ở mốc $MOC_CU, còn thiếu migration của bản $SHA_MOI"

    muc "Muốn bản mới thì deploy: migration chạy lại từ đầu trên CSDL vừa khôi phục"
    MOC="$MOC_MOI" BANG="$bang_moi" QUYEN="$quyen_moi" V0="$v_moi"
    len_ban_moi 8-1-len-lai
    kiem "8-1-len-lai.du-lieu-nguyen-ven" "$(van_tay_het)" "$V0"

    muc "§8.1 Step 3 với bản sao .sql mà lượt deploy nào cũng để lại, bị cắt cụt: CSDL phải còn nguyên như trước"
    for p in $DICH_VU; do ANH_MOI[$p]=$(anh_dang_chay "$p"); done
    lay_moc_kho
    sql "UPDATE lead SET full_name = full_name || '-hong'"
    head -c $(($(stat -c %s "$RA/truoc.sql") - 300)) "$RA/truoc.sql" > "$RA/truoc-cut.sql"
    truoc=$(van_tay_csdl)
    chay 8-1-sql-dut 600 bash "$RA/step-3" "$RA/truoc-cut.sql"
    khac "8-1-sql-dut.do" "$RC" 0
    co_dong "8-1-sql-dut.noi-chay-lai" "chạy lại cả bước này"
    kiem "8-1-sql-dut.csdl-nguyen-nhu-truoc" "$(van_tay_csdl)" "$truoc"

    muc "Lệnh psql mà deploy.sh từng gợi ý, bản sao còn trọn: chỉ ghi lại kết quả, rồi không lệnh đổi bản nào được đi tiếp"
    chay 8-1-sql-lenh-cu 600 bash -c 'cat "$0" | "$@"' "$RA/truoc.sql" "${DC[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U qlts "$CSDL"
    so "8-1-sql-lenh-cu.ma-thoat" "$RC"
    so "8-1-sql-lenh-cu.moc" "$(moc)"
    so "8-1-sql-lenh-cu.khoa-ngoai-va-so-bang" "$(khoa_ngoai) $(so_bang)"
    so "8-1-sql-lenh-cu.trang-web" "$(ba_ma)"
    doi_ban_dung 8-1-sql-lenh-cu-to-old to-old "không đọc được mốc lược đồ của CSDL, hoặc nó đang khôi phục dở dang"

    muc "§8.1 Step 3 với bản sao .sql ấy, chạy trọn trên CSDL đang dở: trùng bản sao, rồi về được trọn bản cũ"
    chay 8-1-sql-sach 600 bash "$RA/step-3" "$RA/truoc.sql"; phai 8-1-sql-sach
    kiem "8-1-sql-sach.trung-ban-sao" "$(van_tay_csdl)" "$CSDL_CU"
    kiem "8-1-sql-sach.moc" "$(moc)" "$MOC_CU"
    co_dong "8-1-sql-sach.bao-xong" "KHÔI PHỤC XONG"
    van_tay_lech 8-1-sql-sach
    kiem "8-1-sql-sach.so-bang" "$(so_bang)" "$BANG_CU"
    kiem "8-1-sql-sach.du-lieu" "$(van_tay_het)" "$V_CU"
    MOC="$MOC_CU" BANG="$BANG_CU" QUYEN="$QUYEN_CU" V0="$V_CU"
    doi_ban_dat 8-1-sql-ve-cu to-old
    do_tron 8-1-sql-ve-cu cu
}

# ── D ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
kich_ban_D() {
    local tag_truoc
    dung_ban_moi_de_doi

    muc "1. Mất điện khi container backend bản cũ vừa tạo, chưa chạy; Docker khởi động lại, rồi về bản cũ"
    giet_khi d1 to-old 'vua_tao backend'
    kiem "d1.con-hai-container-backend" "$("${DC[@]}" ps -aq backend | wc -l)" 2
    chay d1-khoi-dong-lai-docker 120 systemctl restart docker; phai d1-khoi-dong-lai-docker
    so "d1.trang-web-vao-lai-duoc" "$(doi_den 90 '[ "$(ba_ma)" = "200 200 401" ]')"
    do_dang d1
    doi_ban_dat d1-ve-cu to-old
    do_tron d1-ve-cu cu

    muc "2. Mất điện khi đang thử nginx của bản mới, rồi về bản mới"
    giet_khi d2 to-new "$DANG_THU_NGINX"
    do_dang d2
    doi_ban_dat d2-ve-moi to-new
    do_tron d2-ve-moi moi

    muc "3. Mất điện khi container nginx bản cũ vừa tạo, chưa chạy, rồi về bản cũ"
    giet_khi d3 to-old 'vua_tao nginx'
    kiem "d3.con-hai-container-nginx" "$("${DC[@]}" ps -aq nginx | wc -l)" 2
    do_dang d3
    doi_ban_dat d3-ve-cu to-old
    do_tron d3-ve-cu cu

    muc "4. Mất điện khi container nginx bản mới vừa tạo, chưa chạy, rồi thôi, về bản cũ"
    giet_khi d4 to-new 'vua_tao nginx'
    kiem "d4.con-hai-container-nginx" "$("${DC[@]}" ps -aq nginx | wc -l)" 2
    do_dang d4
    doi_ban_dat d4-ve-cu to-old
    do_tron d4-ve-cu cu

    muc "5. Làm §8.1 tới hết Step 4 rồi chuyển sang §8.5: bốn ảnh cũ đã lên, marker đã bỏ, và sau tag ấy còn một lượt deploy"
    doi_ban_dat d5-ve-moi to-new
    do_tron d5-ve-moi moi
    tag_truoc="$TAG"
    ghim_luot_sau
    dung_tag "$tag_truoc"
    lui_8_1_toi_step_4 d5
    do_dang d5
    doi_ban_dat d5-ve-cu to-old
    do_tron d5-ve-cu cu
}

# ── E ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
tag_hong() { # tag_hong <dịch vụ> <ảnh>: sang tag của một lượt deploy SAU cùng hai bản ấy, y như tag tốt, riêng ảnh của dịch vụ này bị thay
    local s a
    TAG_TOT="$TAG" BAN_KE_TOT="$BAN_KE"
    dung_tag "${TAG%-*}-$(date -u +%Y%m%dT%H%M%SZ)"
    mkdir -m 700 -- "$OPS/$TAG"
    a=$(docker image inspect -f '{{.Id}}' "$2")
    sed "s|:$TAG_TOT|:$TAG|; s|^\($1\t[^\t]*\t\)[^\t]*|\1$a|" "$BAN_KE_TOT" > "$BAN_KE"
    for s in $DICH_VU; do docker tag "$(anh_ban_ke "$s")" "qlts-$s:$TAG"; done
}
tag_tot() { dung_tag "$TAG_TOT"; }
so_van_hanh() { git show "$SHA_MOI:Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md"; }
chuyen_han_sang_tag() { # chuyen_han_sang_tag <nhãn> <tag cũ hơn>: NGUYÊN hai lệnh của §8.5, trong cửa sổ đang mang tag của lượt gần nhất
    so_van_hanh | grep '^- Báo `chỉ nhận tag của lượt gần nhất`' | grep -oE '`(export QLTS_ROLLBACK_TAG=|echo )[^`]+`' | tr -d '`' | sed "s/<tag cũ hơn>/$2/" > "$RA/chuyen-han"
    kiem "$1.hai-lenh-trong-so" "$(wc -l < "$RA/chuyen-han")" 2
    chay "$1" 10 bash "$RA/chuyen-han"; phai "$1"
}
lui_8_1_toi_step_4() { # lui_8_1_toi_step_4 <nhãn>: §8.1 từ Step 2 tới hết Step 4 bằng tag đang đặt, không khôi phục CSDL; dòng để dấu lấy NGUYÊN từ sổ
    local b
    so_van_hanh | grep -E '^echo .* > /opt/qlts-ops/rollback/last-switch$' > "$RA/de-dau"
    kiem "$1.mot-dong-de-dau-trong-so" "$(wc -l < "$RA/de-dau")" 1
    export QLTS_ROLLBACK_MANIFEST="$BAN_KE" QLTS_ROLLBACK_LOCAL_ONLY=1
    for b in scripts/rollback-preflight.sh "scripts/rollback-up.sh plan" "$RA/de-dau" "scripts/rollback-up.sh apply"; do
        # shellcheck disable=SC2086
        chay "$1-8-1" 300 bash $b; phai "$1-8-1"
    done
    unset QLTS_ROLLBACK_MANIFEST QLTS_ROLLBACK_LOCAL_ONLY
    kiem "$1.marker-da-bo" "$([ -e "$OPS/last-deploy.marker" ] && echo con || echo khong)" khong
    rm -- "rollback_plan_$TAG.txt" "rollback_plan_$TAG.txt.sha256" "rollback_apply_$TAG.log"
}
kich_ban_E() {
    local i
    dung_ban_moi_de_doi

    muc "1. Bước nginx đỏ khi đang về bản cũ: trang web vẫn vào được, rồi thôi lùi, về bản mới"
    chen_script nginx-verify 'echo "tiem: do hanh vi do" >&2; exit 1'
    bat_do e1
    doi_ban e1 to-old
    khac "e1.do" "$RC" 0
    co_dong "e1.dung-o-buoc-nginx" "KHÔNG thay container đang phục vụ"
    co_dong "e1.noi-ro" "CHƯA XONG"
    tat_do e1
    kiem "e1.trang-web-van-vao-duoc" "$(ba_ma)" "200 200 401"
    tra_script nginx-verify
    do_dang e1
    doi_ban_dat e1-ve-moi to-new
    do_tron e1-ve-moi moi

    muc "1b. Ảnh nginx của bản cũ từng được dựng từ nginx/ có sửa tay: chạy lại vẫn đỏ mà trang web vẫn vào được; về bản mới thì trọn"
    printf 'FROM qlts-nginx:%s\nRUN printf "# sua tay\\n" >> /etc/nginx/nginx.conf\n' "$TAG" | docker build -q -t dt-nginx:sua-tay - > /dev/null
    tag_hong nginx dt-nginx:sua-tay
    for i in 1 2; do
        doi_ban "e1b-lan-$i" to-old
        khac "e1b-lan-$i.do" "$RC" 0
        co_dong "e1b-lan-$i.dung-o-cong-noi-dung" "candidate KHÔNG mang cấu hình của cây nguồn hiện tại"
        co_dong "e1b-lan-$i.noi-ro" "CHƯA XONG"
        kiem "e1b-lan-$i.trang-web-van-vao-duoc" "$(ba_ma)" "200 200 401"
    done
    do_dang e1b
    doi_ban_dat e1b-ve-moi to-new
    do_tron e1b-ve-moi moi
    tag_tot

    muc "2. Bản cũ không lên nổi, rồi về bản mới"
    printf 'FROM dt-backend:cu\nENTRYPOINT ["false"]\n' | docker build -q -t dt-backend:hong - > /dev/null
    tag_hong backend dt-backend:hong
    bat_do e2
    doi_ban e2 to-old
    khac "e2.do" "$RC" 0
    so "e2.giay" "$GIAY"
    co_dong "e2.noi-ro" "CHƯA XONG"
    do_dang e2
    doi_ban_dat e2-ve-moi to-new
    tat_do e2
    do_tron e2-ve-moi moi

    muc "2b. celery-beat của bản cũ cứ 12 giây lại chết: không có healthcheck nên Docker luôn nói là đang chạy, vẫn không được báo xong"
    tag_tot
    printf 'FROM dt-celery-beat:cu\nENTRYPOINT ["sh", "-c", "sleep 12; exit 1"]\n' | docker build -q -t dt-celery-beat:hong - > /dev/null
    tag_hong celery-beat dt-celery-beat:hong
    doi_ban e2b to-old
    khac "e2b.do" "$RC" 0
    so "e2b.giay" "$GIAY"
    co_dong "e2b.noi-ten-dich-vu" "celery-beat không chạy liền được 30 giây"
    co_dong "e2b.noi-ro" "CHƯA XONG"
    kiem "e2b.trang-web-van-vao-duoc" "$(ba_ma)" "200 200 401"
    khac "e2b.da-tu-khoi-dong-lai" "$(docker inspect -f '{{.RestartCount}}' "$(cid celery-beat)")" 0
    doi_ban_dat e2b-ve-moi to-new
    do_tron e2b-ve-moi moi

    muc "3. Tag tốt vẫn lùi được sau bốn lần dở"
    tag_tot
    doi_ban_dat e3-ve-cu to-old
    do_tron e3-ve-cu cu

    muc "4. Lượt deploy bản mới đỏ khi đã thay cả năm container, marker còn ghi bản cũ, mà bản cũ không lên nổi: báo trước, và chỉ nhắc to-old"
    cp -p "$OPS/last-deploy.marker" "$RA/marker-cu"
    doi_ban_dat e4-ve-moi to-new
    cp -p "$RA/marker-cu" "$OPS/last-deploy.marker"
    mv -- "$OPS/kept-$SHA_MOI" "$RA/kept-cat-di"
    tag_hong backend dt-backend:hong
    doi_ban e4 to-old
    khac "e4.do" "$RC" 0
    co_dong "e4.bao-truoc" "Không giữ được ảnh của bản mới"
    co_dong "e4.chi-nhac-to-old" "Từ đây chỉ chạy được to-old"
    kiem "e4.khong-xui-chay-to-new" "$(grep -c 'chạy to-new' "$TEP" || true)" 0
    do_dang e4
    doi_ban_dung e4-to-new to-new "chưa lần nào giữ được ảnh của bản mới $SHA_MOI"
    tag_tot # cùng hai bản ấy, chỉ khác giờ: nhận ngay dù máy đang dở dang
    doi_ban_dat e4-ve-cu to-old
    kiem "e4-ve-cu.khong-nhac-con-luot-sau" "$(grep -c 'Sau tag này còn lượt' "$TEP" || true)" 0
    do_tron e4-ve-cu cu
}

# ── C ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
kich_ban_C() {
    local truoc tag_truoc tag_sau
    dung_ban_moi_de_doi

    muc "1. Về bản cũ: marker bản mới bị đè ngay lần đổi đầu; rồi về bản mới"
    doi_ban_dat c1-ve-cu to-old
    do_tron c1-ve-cu cu
    doi_ban_dat c1-ve-moi to-new
    do_tron c1-ve-moi moi

    muc "2. Bản cũ lên trọn mà riêng trang đăng nhập hỏng: đỏ; deploy.sh THẬT vẫn nhận vì marker khớp; về bản mới"
    docker build -q -t dt-frontend:hong - > /dev/null << 'DF'
FROM dt-frontend:cu
CMD ["node", "-e", "require('http').createServer((q, s) => { s.statusCode = q.url.startsWith('/login') ? 500 : 200; s.end('x') }).listen(3000, '0.0.0.0')"]
DF
    tag_hong frontend dt-frontend:hong
    doi_ban c2 to-old
    khac "c2.do" "$RC" 0
    co_dong "c2.noi-ro" "CHƯA XONG"
    kiem "c2.rieng-trang-dang-nhap-hong" "$(ba_ma)" "200 500 401"
    kiem "c2.marker-da-la-ban-cu" "$(marker_sha)|$(marker_khop)" "$SHA_CU|5"
    co_dong "c2.noi-trang-nao-hong" "✗ GET /login (proxy → frontend) → 500"
    deploy_that c2-deploy
    toi_lenh_dung_anh c2-deploy
    doi_ban_dat c2-ve-moi to-new
    do_tron c2-ve-moi moi

    muc "3. Tag tốt vẫn lùi được"
    tag_tot
    doi_ban_dat c3-ve-cu to-old
    do_tron c3-ve-cu cu

    muc "4. postgres và redis đang dừng: bật lại đúng hai container ấy rồi đi tiếp"
    chay c4-dung-csdl 60 "${DC[@]}" stop postgres redis; phai c4-dung-csdl
    kiem "c4.truoc" "$(trang_thai_csdl)" "exited exited"
    doi_ban_dat c4-ve-moi to-new
    do_tron c4-ve-moi moi

    muc "4b. Máy đã ở trọn bản mới mà postgres và redis dừng: bật lại đúng hai container ấy, năm dịch vụ kia để yên"
    truoc=$(id_moi_container)
    chay c4b-dung-csdl 60 "${DC[@]}" stop postgres redis; phai c4b-dung-csdl
    kiem "c4b.truoc" "$(trang_thai_csdl)" "exited exited"
    so "c4b.trang-web-luc-csdl-dung" "$(ba_ma)"
    doi_ban_dat c4b to-new
    kiem "c4b.csdl-la-hai-container-cu" "$(ma_csdl)|$(trang_thai_csdl)" "$CSDL0|running running"
    kiem "c4b.khong-doi-container" "$(id_moi_container)" "$truoc"

    muc "4c. Container redis bị xoá hẳn: dừng, chưa đổi gì, không tự dựng cái khác; dựng lại bằng ĐÚNG lệnh script in ra thì đi tiếp được"
    docker rm -f "$(cid redis)" > /dev/null
    doi_ban_dung c4c to-old "không có container redis"
    kiem "c4c.khong-tu-dung-cai-khac" "$("${DC[@]}" ps -aq redis | wc -l)" 0
    grep -E '^\(cd /opt/qlts-ops/rollback/.* up -d --no-build --wait redis\)$' "$TEP" > "$RA/lenh-redis" || true
    kiem "c4c.mot-lenh-in-ra" "$(wc -l < "$RA/lenh-redis")" 1
    chay c4c-lenh-in-ra 120 bash "$RA/lenh-redis"; phai c4c-lenh-in-ra
    CSDL0=$(ma_csdl)
    kiem "c4c.postgres-de-nguyen" "$(so_container)" "$SO_CONTAINER"
    doi_ban_dat c4c-ve-cu to-old
    do_tron c4c-ve-cu cu
    doi_ban_dat c4c-ve-moi to-new
    do_tron c4c-ve-moi moi

    muc "5. Lượt deploy bản kế tiếp đứt giữa bước migration: ba container đã dừng, lệnh alembic của nó còn chạy"
    tag_truoc="$TAG"
    ghim_luot_sau; tag_sau="$TAG"
    chay c5-dung-ba 120 "${DC[@]}" stop -t 20 backend celery-worker celery-beat; phai c5-dung-ba
    chay c5-lenh-mot-lan 60 "${DC[@]}" run -d --no-deps --name dcg-mig-dien-tap --entrypoint sleep backend 3600 0 0 0 0 0 0 0 0; phai c5-lenh-mot-lan
    doi_ban_dung c5-migration-con-chay to-old 'backend còn lệnh chạy một lần: dcg-mig-dien-tap: "sleep 3600 0 0 0 0 0 0 0 0", '
    docker stop -t 1 dcg-mig-dien-tap > /dev/null
    so "c5.compose-ps-a-thay-may-container-backend" "$("${DC[@]}" ps -aq backend | wc -l)"
    dung_tag "$tag_truoc"
    doi_ban_dung c5-tag-truoc to-old "chỉ nhận tag của lượt gần nhất: $tag_sau"
    dung_tag "$tag_sau"
    doi_ban_dat c5-ve-moi to-old "$SHA_MOI"
    do_tron c5-ve-moi moi

    muc "6. Lượt ấy chạy lại, lần này đỏ khi đã thay backend: tag trước vẫn bị từ chối; lùi từng bản một thì được, kể cả khi chặng hai mất điện"
    ghim_luot_sau; tag_sau="$TAG"
    printf 'FROM dt-backend:moi\nLABEL ban=sau\n' | docker build -q -t qlts-backend:latest - > /dev/null
    chay c6-thay-backend 300 "${DC[@]}" up -d --no-build --no-deps --wait --wait-timeout 240 backend; phai c6-thay-backend
    khac "c6.backend-la-anh-khac" "$(anh_dang_chay backend)" "${ANH_MOI[backend]}"
    dung_tag "$tag_truoc"
    doi_ban_dung c6-tag-truoc to-old "chỉ nhận tag của lượt gần nhất: $tag_sau"
    dung_tag "$tag_sau"
    doi_ban_dat c6-ve-moi to-old "$SHA_MOI"
    do_tron c6-ve-moi moi
    dung_tag "$tag_truoc" # máy đã trọn bản mới: tag trước lại dùng được, dù còn sót container của lệnh chạy một lần
    giet_khi c6-dut to-old 'vua_tao backend'
    co_dong "c6-dut.nhac-con-luot-sau" "Sau tag này còn lượt $tag_sau"
    dung_tag "$tag_sau"
    doi_ban_dung c6-tag-sau to-old "chỉ nhận tag của lượt gần nhất: $tag_truoc"
    dung_tag "$tag_truoc"
    doi_ban_dat c6-ve-cu to-old
    do_tron c6-ve-cu cu
    docker rm dcg-mig-dien-tap > /dev/null

    muc "7. Lại một lượt deploy bản kế tiếp đứt giữa chừng, lần này muốn lùi thẳng hai bản: NGUYÊN hai lệnh của sổ"
    doi_ban_dat c7-ve-moi to-new
    do_tron c7-ve-moi moi
    ghim_luot_sau; tag_sau="$TAG"
    chay c7-dung-ba 120 "${DC[@]}" stop -t 20 backend celery-worker celery-beat; phai c7-dung-ba
    dung_tag "$tag_truoc"
    doi_ban_dung c7-tag-truoc to-old "chỉ nhận tag của lượt gần nhất: $tag_sau"
    dung_tag "$tag_sau"
    chuyen_han_sang_tag c7-chuyen-han "$tag_truoc"
    dung_tag "$tag_truoc"
    doi_ban_dat c7-ve-cu to-old
    do_tron c7-ve-cu cu
}

# ── R ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
docker_treo() { kill -STOP "$(pidof dockerd)"; }
treo_giua_docker_run() { # làm Docker treo trong lúc còn một `docker run` đang đợi nó; in 1 khi được
    local het=$((SECONDS + 150))
    while [ "$SECONDS" -lt "$het" ]; do
        pgrep -f '^docker run --rm --pull never' > /dev/null || continue
        docker_treo
        sleep 1
        ! pgrep -f '^docker run --rm --pull never' > /dev/null || { echo 1; return 0; }
        docker_het_treo # lệnh ấy vừa kịp xong trước khi Docker treo: đợi lệnh kế
    done
    echo 0
}
docker_het_treo() { kill -CONT "$(pidof dockerd)"; [ "$(doi_den 60 'timeout 5 docker version')" = 1 ] || { ghi "DUNG|Docker không trả lời lại"; exit 1; }; }
kich_ban_R() {
    local truoc giay
    dung_ban_moi_de_doi

    muc "1. Rớt mạng giữa lúc về bản cũ: cửa sổ mất, nối lại, gõ lại đúng lệnh ấy"
    cua_so_vao r1
    bat_do r1
    bat_dau_go r1 "bash scripts/rollback-keep-data.sh to-old"
    kiem "r1.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    bam dong
    wait "$CS_PY" 2>/dev/null || true
    CS_PY=""
    kiem "r1.script-da-chet" "$(doi_den 5 "! pgrep -f 'rollback-keep-data.sh to-old\$'")" 1
    so "r1.tien-trinh-con-lai" "$(con_lai | wc -l)"
    loc < "$CS/man-hinh" > "$TEP"
    cua_so_vao r1-noi-lai
    go r1-noi-lai 1000 "bash scripts/rollback-keep-data.sh to-old"
    dat_ve r1-noi-lai to-old
    tiep_quan r1-noi-lai
    tat_do r1
    do_tron r1 cu

    muc "2. Riêng script bị giết trong cửa sổ lệnh, Compose đang thay backend: gõ lại đúng lệnh ấy, ngay trong cửa sổ ấy"
    cua_so_vao r2
    bat_dau_go r2 "bash scripts/rollback-keep-data.sh to-new"
    kiem "r2.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    pkill -KILL -f 'rollback-keep-data.sh to-new$' || true
    ket_thuc_go 20
    kiem "r2.script-da-chet" "$RC" 137
    khac "r2.buoc-cuoi-con-chay" "$(con_lai | wc -l)" 0
    go r2-go-lai 1000 "bash scripts/rollback-keep-data.sh to-new"
    dat_ve r2-go-lai to-new
    tiep_quan r2-go-lai
    do_tron r2-go-lai moi

    muc "3. Docker treo sẵn: nói đúng bệnh, chưa đổi gì"
    truoc=$(id_moi_container)
    docker_treo
    doi_ban r3-treo-san to-old
    docker_het_treo
    kiem "r3-treo-san.tu-dung" "$RC" 1
    co_dong "r3-treo-san.noi-ro" "hoặc không trả lời trong 60 giây"
    co_dong "r3-treo-san.chua-doi-gi" "Lượt này CHƯA đổi gì."
    kiem "r3-treo-san.khong-doi-container" "$(id_moi_container)" "$truoc"

    muc "4. Docker treo giữa lúc Compose thay backend, script lại bị giết: bước cuối tự dừng khi hết hạn, khoá tự nhả"
    sed -i 's/^STEP_LIMIT=900 /STEP_LIMIT=90 /; s/^STEP_GRACE=60 /STEP_GRACE=10 /' "$DOI_BAN" # để khỏi đợi 16 phút
    kiem "r4.da-rut-han" "$(grep -cE '^STEP_(LIMIT=90|GRACE=10) ' "$DOI_BAN")" 2
    chay_nen r4 to-old
    kiem "r4.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    docker_treo
    giet_rieng_script r4
    giay=$(cho_ranh)
    so "r4.tu-het-ban-sau-giay" "$giay"
    kiem "r4.tu-het-ban" "$(trong "$giay" 115)" dung
    kiem "r4.khong-con-tien-trinh" "$(con_lai | wc -l)" 0
    docker_het_treo
    cai_script
    doi_ban_dat r4-ve-cu to-old
    do_tron r4-ve-cu cu

    muc "4b. Docker treo giữa lúc Compose thay backend, script bị giết: chạy lại khi Docker VẪN treo thì dọn bước cũ rồi nói đúng bệnh"
    chay_nen r4b to-new
    kiem "r4b.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    docker_treo
    giet_rieng_script r4b
    tiep_quan_khi_docker_treo r4b to-new
    docker_het_treo
    doi_ban_dat r4b-ve-cu to-old
    do_tron r4b-ve-cu cu

    muc "4c. Docker treo đúng lúc script con đang đọc tệp trong ảnh bằng docker run"
    chay_nen r4c to-new
    kiem "r4c.treo-giua-docker-run" "$(treo_giua_docker_run)" 1
    giet_rieng_script r4c
    tiep_quan_khi_docker_treo r4c to-new
    docker_het_treo
    doi_ban_dat r4c-ve-cu to-old
    do_tron r4c-ve-cu cu

    muc "5. Ctrl-C khi đang lập kế hoạch: chưa đổi gì"
    truoc=$(id_moi_container)
    cua_so_vao r5
    bat_dau_go r5 "bash scripts/rollback-keep-data.sh to-new"
    kiem "r5.dung-luc-lap-ke-hoach" "$(doi_den 120 "pgrep -f '^bash scripts/rollback-up.sh plan\$'")" 1
    ctrl_c r5 1
    co_dong "r5.chua-doi-gi" "Lượt này CHƯA đổi gì."
    kiem "r5.khong-doi-container" "$(id_moi_container)" "$truoc"

    muc "6. Ctrl-C giữa lúc Compose thay backend, rồi gõ lại đúng lệnh ấy trong cùng cửa sổ"
    bat_dau_go r6 "bash scripts/rollback-keep-data.sh to-new"
    kiem "r6.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    ctrl_c r6 1
    co_dong "r6.noi-ro" "CHƯA XONG"
    do_dang r6
    go r6-chay-lai 1000 "bash scripts/rollback-keep-data.sh to-new"
    dat_ve r6-chay-lai to-new
    do_tron r6-chay-lai moi

    muc "7. Bấm Ctrl-C ba lần liền giữa lúc thử nginx, rồi đổi ý về bản mới"
    bat_dau_go r7 "bash scripts/rollback-keep-data.sh to-old"
    kiem "r7.dung-luc-dang-thu-nginx" "$(doi_den 300 "$DANG_THU_NGINX")" 1
    doi_ban r7-chay-chong to-new
    kiem "r7-chay-chong.tu-choi" "$RC" 1
    co_dong "r7-chay-chong.noi-ro" "một lượt đổi bản khác đang chạy. Chờ nó xong rồi chạy lại"
    co_dong "r7-chay-chong.chua-doi-gi" "Lượt này CHƯA đổi gì."
    ctrl_c r7 3
    co_dong "r7.noi-ro" "CHƯA XONG"
    so "r7.nginx-thu-con-lai" "$("${DC[@]}" --profile candidate ps -aq nginx-candidate | wc -l)"
    do_dang r7
    go r7-doi-y 1000 "bash scripts/rollback-keep-data.sh to-new"
    dat_ve r7-doi-y to-new
    do_tron r7-doi-y moi

    muc "8. Lệnh gõ kèm | tee, Ctrl-C giữa lúc Compose thay backend: dấu nhắc trở lại là không còn gì chạy, dù tee chết trước"
    bat_dau_go r8 "bash scripts/rollback-keep-data.sh to-old 2>&1 | tee /root/nhat-ky-lui"
    kiem "r8.dung-luc-dang-thay-backend" "$(vua_tao backend && echo 1)" 1
    bam ctrl-c
    giay=$SECONDS
    ket_thuc_go 90
    giay=$((SECONDS - giay))
    so "r8.dau-nhac-tro-lai-sau-giay" "$giay"
    kiem "r8.dau-nhac-trong-1-phut" "$(trong "$giay" 62)" dung
    kiem "r8.khong-con-tien-trinh" "$(con_lai | wc -l)" 0
    kiem "r8.khoa-ranh" "$(flock -n "$KHOA" true && echo ranh || echo ban)" ranh
    do_dang r8
    go r8-chay-lai 1000 "bash scripts/rollback-keep-data.sh to-old 2>&1 | tee /root/nhat-ky-lui"
    dat_ve r8-chay-lai to-old
    do_tron r8-chay-lai cu
}

# ── K ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
dung_lai_backend() { # dung_lai_backend <cờ> [tham số compose thêm…]: dựng lại riêng backend với cờ ấy như một lệnh gõ tay
    local co="$1"
    shift
    printf 'services:\n  backend:\n    environment:\n      RUN_MIGRATIONS_ON_STARTUP: "%s"\n' "$co" > "$RA/co.yml"
    chay "dung-lai-backend-$co" 300 docker compose -f docker-compose.yml "$@" -f "$RA/co.yml" --env-file .env.production --profile production \
        up -d --no-build --no-deps --wait --wait-timeout 240 backend
}
nginx_hoi_lai() { # nginx_hoi_lai <nhãn>: nginx chỉ hỏi địa chỉ backend lúc khởi động
    docker restart -t 10 "$(cid nginx)" > /dev/null
    kiem "$1.trang-web-van-vao-duoc" "$(doi_den 60 '[ "$(ba_ma)" = "200 200 401" ]')" 1
}
bien_ke_tiep() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$(cid backend)" | grep -c '^BAN_KE_TIEP=' || true; }
ba_cid() { local s; for s in backend celery-worker celery-beat; do "${DC[@]}" ps -aq "$s"; done | xargs; }
kich_ban_K() {
    local ba cha co nen s m="$OPS/last-deploy.marker"
    dung_ban_moi_de_doi

    muc "1. Có người sửa, git add, thêm tệp vào nginx/ và một lệnh git giữ khoá index ngay giữa lượt đổi: vẫn về trọn bản cũ, phần ấy còn nguyên"
    chen_script rollback-up 'bash "$(dirname "$0")/rollback-up.that.sh" "$@"; rc=$?
if [ "$1" = plan ]; then
    cd /opt/qlts
    printf "# da git add\n" >> nginx/nginx.conf; git add nginx/nginx.conf; printf "# tren dia\n" >> nginx/nginx.conf
    : > nginx/templates/la.template; : > .git/index.lock
fi
exit "$rc"'
    doi_ban_dat k1 to-old
    kiem "k1.phan-tren-dia" "$(tail -n 2 nginx/nginx.conf | tr '\n' '|')" "# da git add|# tren dia|"
    kiem "k1.phan-da-git-add" "$(git show :nginx/nginx.conf | tail -n 1)" "# da git add"
    kiem "k1.tep-moi-va-khoa-index" "$(find nginx/templates/la.template .git/index.lock -size 0 | wc -l)" 2
    tra_script rollback-up
    rm -- .git/index.lock nginx/templates/la.template
    git restore --source=HEAD --staged --worktree -- nginx/
    lay_moc_kho
    do_tron k1 cu

    muc "2. Thiếu ảnh nền nginx: không có mạng thì dừng khi chưa đổi gì, có mạng lại thì tự kéo về rồi đi tiếp"
    nen=$(bash scripts/nginx-anh-nen.sh in)
    docker image rm "$nen" > /dev/null 2>&1 || true
    kiem "k2.da-mat-anh-nen" "$(docker image inspect "$nen" > /dev/null 2>&1 && echo con || echo mat)" mat
    cp -p /etc/hosts "$RA/hosts-truoc"
    printf '127.0.0.1 registry-1.docker.io auth.docker.io production.cloudflare.docker.com\n' >> /etc/hosts
    sleep 8 # dockerd nhớ nội dung /etc/hosts trong 5 giây
    doi_ban_dung k2-khong-mang to-new "[NGINX-NEN] ✗ docker pull rc="
    cat "$RA/hosts-truoc" > /etc/hosts
    sleep 8
    doi_ban_dat k2-co-mang to-new
    kiem "k2-co-mang.anh-nen-da-ve" "$(docker image inspect "$nen" > /dev/null 2>&1 && echo con || echo mat)" con
    do_tron k2-co-mang moi

    muc "2b. Backend bản mới mang cờ nào cũng để yên"
    for co in true false; do
        dung_lai_backend "$co"; phai "dung-lai-backend-$co"
        nginx_hoi_lai "k2b-$co"
        kiem "k2b-$co.truoc" "$(co_backend)" "$co"
        ba=$(id_moi_container)
        doi_ban_dat "k2b-$co" to-new
        kiem "k2b-$co.khong-doi-container" "$(id_moi_container)" "$ba"
    done

    muc "3. Bước đổi ứng dụng đỏ khi ba container ghi đang dừng, như sau một migration đỏ: ba container ấy còn nguyên"
    chay k3-dung-ba 120 "${DC[@]}" stop -t 20 backend celery-worker celery-beat; phai k3-dung-ba
    ba=$(ba_cid)
    chen_script rollback-up '[ "$1" != apply ] || { echo "tiem: apply do" >&2; exit 1; }
exec bash "$(dirname "$0")/rollback-up.that.sh" "$@"'
    doi_ban k3 to-old
    khac "k3.do" "$RC" 0
    co_dong "k3.dung-o-buoc-apply" "tiem: apply do"
    co_dong "k3.noi-ro" "CHƯA XONG"
    kiem "k3.ba-container-con-nguyen" "$(ba_cid)" "$ba"
    # shellcheck disable=SC2086
    kiem "k3.ba-container-van-da-dung" "$(docker inspect -f '{{.State.Status}}' $ba | xargs)" "exited exited exited"
    tra_script rollback-up
    doi_ban_dat k3-ve-cu to-old
    do_tron k3-ve-cu cu

    muc "4. Backend bản cũ đang mang cờ true mà trang web vẫn vào được: phải dựng lại backend"
    dung_lai_backend true -f docker-compose.rollback.yml; phai dung-lai-backend-true
    nginx_hoi_lai k4
    kiem "k4.truoc" "$(co_backend)" true
    doi_ban_dat k4 to-old
    do_tron k4 cu

    muc "4b. Lược đồ có mốc bản cũ không biết, backend bản cũ lại mang cờ true: quay vòng khởi động lại. Chạy lại to-old thì hết"
    sql "UPDATE alembic_version SET version_num = 'mocbancukhongbiet'"
    dung_lai_backend true -f docker-compose.rollback.yml
    khac "k4b.khong-len-noi" "$RC" 0
    khac "k4b.nhat-ky-noi-dung-benh" "$(dem_nhat_ky "Can't locate revision")" 0
    khac "k4b.trang-web" "$(ma_http /health)" 200
    doi_ban_dat k4b to-old
    kiem "k4b.qua-ten-mien" "$(ba_ma)" "200 200 401"
    docker restart -t 20 "$(cid backend)" > /dev/null
    kiem "k4b.khoi-dong-lai-van-len" "$(doi_den 120 '[ "$(docker inspect -f "{{.State.Health.Status}}" "$(cid backend)")" = healthy ]')" 1
    kiem "k4b.moc-de-nguyen" "$(moc)" mocbancukhongbiet

    muc "4c. CSDL vừa được khôi phục từ một bản sao cũ hơn: thiếu migration của bản nào thì không đưa bản ấy lên"
    cha=$(git grep -hEA3 "^revision[^=]*= *['\"]$MOC['\"]" "$SHA_CU" -- Backend_FastAPI/alembic/versions | sed -nE "s/^down_revision[^=]*= *['\"]([^'\"]+)['\"].*/\1/p")
    khac "k4c.moc-cha" "$cha" ""
    sql "UPDATE alembic_version SET version_num = '$cha'"
    doi_ban_dung k4c-to-new to-new "CSDL đang ở mốc $cha, còn thiếu migration của bản $SHA_MOI"
    doi_ban_dung k4c-to-old to-old "CSDL đang ở mốc $cha, còn thiếu migration của bản $SHA_CU"
    sql "ALTER TABLE alembic_version RENAME TO alembic_version_cat"
    doi_ban_dung k4c-mat-bang-moc to-old "không đọc được mốc lược đồ của CSDL"
    sql "ALTER TABLE alembic_version_cat RENAME TO alembic_version"
    sql "UPDATE alembic_version SET version_num = '$MOC'"
    doi_ban_dat k4c-tra-lai to-old
    do_tron k4c-tra-lai cu

    muc "5. Marker thiếu dòng phiên bản: Step 3b của deploy.sh THẬT từ chối; to-old không báo xong suông mà ghi lại marker"
    sed -i '/^# marker-version/d' "$m"
    deploy_that k5-deploy
    co_dong "k5-deploy.dung-o-3b" "dòng '# marker-version' (cần đúng 1)"
    doi_ban_dat k5-ve-cu to-old
    do_tron k5-ve-cu cu

    muc "6. Lượt deploy bản kế tiếp bị từ chối: HEAD đã sang bản ấy, tên ảnh thường đã trỏ sang ảnh khác. Vẫn về đúng hai bản của tag"
    # Bản kế đổi nginx/, khai khác cho postgres và redis, có một dịch vụ mới phải dựng ảnh, và đòi backend một biến mà tệp env chưa
    # có. Kịch bản đặt biến ấy cho lệnh Compose của riêng nó; script đổi bản thì chạy trong môi trường trống nên không thấy.
    printf '# ban ke tiep\n' >> nginx/nginx.conf
    sed -i -e 's/^  \(postgres\|redis\):$/&\n    stop_grace_period: 77s/' \
        -e 's/^services:$/&\n  dich-vu-moi:\n    build: .\/Backend_FastAPI\n    profiles: [production]/' \
        -e '/^  backend:$/,/^    environment:$/ s/^    environment:$/&\n      BAN_KE_TIEP: ${BAN_KE_TIEP:?chua co trong tep env}/' docker-compose.yml
    export BAN_KE_TIEP=1
    git -c user.name=thu -c user.email=thu@example.invalid commit -q -m "ban ke tiep" -- nginx/nginx.conf docker-compose.yml
    khac "k6.head-da-sang-ban-khac" "$(git rev-parse HEAD)" "$SHA_MOI"
    kiem "k6.tep-compose-da-doi" "$(git diff --numstat HEAD^ HEAD -- docker-compose.yml | cut -f1,2 | xargs)" "6 0"
    # Đối chứng: đọc tệp ấy thì Compose dựng lại CSDL thật.
    chay k6-thu-xem 60 docker compose --dry-run "${DC[@]:2}" up -d --no-build postgres redis
    kiem "k6.tep-ay-lam-dung-lai-csdl" "$(grep -oE '(postgres|redis)-1 +Recreate' "$TEP" | tr -s ' ' | sort -u | wc -l)" 2
    kiem "k6.thieu-bien-thi-compose-khong-chay" "$(env -u BAN_KE_TIEP "${DC[@]}" ps -q > /dev/null 2>&1 && echo chay || echo do)" do
    printf '# dang sua do\n' >> docker-compose.yml
    nhan_anh cu
    { for s in backend celery-worker celery-beat frontend; do echo "dt-$s:moi"; done
        docker image ls --format '{{.Repository}}:{{.Tag}}' qlts-nginx | grep ':truoc-ghim-'; } | xargs docker image rm > /dev/null
    kiem "k6.anh-ban-moi-chi-con-mot-ten" "$(for s in $DICH_VU; do docker image inspect -f '{{len .RepoTags}}' "${ANH_MOI[$s]}"; done | xargs)" "1 1 1 1 1"
    lay_moc_kho
    doi_ban_dat k6-ve-moi to-new
    do_tron k6-ve-moi moi
    kiem "k6-ve-moi.khong-mang-bien-cua-ban-ke-tiep" "$(bien_ke_tiep)" 0
    doi_ban_dat k6-ve-cu to-old
    do_tron k6-ve-cu cu
    kiem "k6-ve-cu.khong-mang-bien-cua-ban-ke-tiep" "$(bien_ke_tiep)" 0
}

# ── F ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
bat_post() { # mỗi nửa giây gửi một POST tuyển sinh, ghi lại mọi mã
    ( while :; do printf '%s\n' "$(ma_post /api/admissions/)" >> "$NK/post-$1.txt"; sleep 0.5; done ) &
    PID_POST=$!
}
tat_post() { # đang đóng băng thì không lượt nào được tới tay backend: chỉ 503, hoặc không ai trả lời lúc nginx đang thay
    kill "$PID_POST" 2>/dev/null || true
    wait "$PID_POST" 2>/dev/null || true
    PID_POST=""
    so "$1.cac-ma-post" "$(sort "$NK/post-$1.txt" | uniq -c | awk '{printf "%s×%s ", $2, $1}')"
    khac "$1.co-do-luc-dang-dong" "$(grep -cx 503 "$NK/post-$1.txt" || true)" 0
    kiem "$1.khong-luc-nao-nhan-ho-so" "$(grep -cvxE '503|502|000' "$NK/post-$1.txt" || true)" 0
}
dong_theo_8_1() { # dong_theo_8_1 <nhãn>: đổi cờ rồi chạy hai lệnh của §8.1 Step 1, tức có dựng lại ảnh nginx từ cây ở HEAD
    awk '/^# Step 1: Re-freeze admission/ {t = 1} t && /^# Step 2: / {exit} t' Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md > "$RA/khoi-8-1"
    kiem "$1.khoi-dung-khuon" "$(grep -cE ' build nginx$' "$RA/khoi-8-1")|$(grep -cxF 'bash scripts/nginx-apply.sh "$DOMAIN"' "$RA/khoi-8-1")" "1|1"
    dat_co "$1" true
    chay "$1" 900 env DOMAIN="$TEN_MIEN_THU" bash "$RA/khoi-8-1"; phai "$1"
    kiem "$1.ca-hai-tang" "$(bien_backend)|$(bien_nginx)|$(ma_post /api/admissions/)" "true|true|503"
    CAN_GAT=true
    lay_moc_kho # tệp env vừa đổi cờ
}
sang_ban_ke_tiep() { # HEAD và nginx/ sang một bản chưa từng chạy ở đây, như một lượt deploy bị từ chối để lại
    printf '\n# dien tap: ban ke tiep\n' >> nginx/nginx.conf
    git -c user.name=thu -c user.email=thu@example.invalid commit -q -m "ban ke tiep" -- nginx/nginx.conf
    khac "$1.head-da-sang-ban-khac" "$(git rev-parse HEAD)" "$SHA_MOI"
}
# Tệp cấu hình nginx trong container đang chạy, so từng byte với git. Không tin cổng nội dung của nginx-apply.sh, nó cũng đang được đo.
nginx_khac_git() { # nginx_khac_git <sha>: tên những tệp khác, rỗng là trùng hết
    local c t
    c=$(cid nginx)
    while read -r t; do
        [ "$(docker exec "$c" sha256sum "/etc/nginx/${t#nginx/}" 2>/dev/null < /dev/null | cut -d' ' -f1)" = "$(git show "$1:$t" | sha256sum | cut -d' ' -f1)" ] || printf '%s ' "$t"
    done <<< "nginx/nginx.conf
nginx/templates/default.conf.template"
}
mat_anh() { # mat_anh <nhãn> <mã ảnh>: ảnh ấy phải không còn trên máy. Hết tên, hết container là kho containerd gỡ ngay
    so "$1.con-sau-khi-thay-container" "$(docker image inspect "$2" > /dev/null 2>&1 && echo co || echo khong)"
    docker image rm "$2" > /dev/null 2>&1 || true
    kiem "$1.da-mat" "$(docker image inspect "$2" > /dev/null 2>&1 && echo con || echo mat)" mat
}
nhan_anh_nginx_giu() { ANH_MOI[nginx]=$(anh_co_ten "qlts-nginx:kept-$SHA_MOI"); } # ảnh nginx của bản mới mà script giữ từ đây về sau
kich_ban_F() {
    local anh_b anh_c
    dung_ban_moi_de_doi
    khoi_moi
    anh_b=$(anh_dang_chay nginx)

    muc "1. HEAD đã sang bản kế tiếp, đóng băng theo §8.1 Step 1: nginx chạy ảnh dựng từ bản kế tiếp, ảnh nginx của bản mới không còn. Vẫn lùi được, không nhận hồ sơ lúc nào, rồi về TRỌN bản mới"
    sang_ban_ke_tiep f1
    dong_theo_8_1 f1-dong
    anh_c=$(anh_dang_chay nginx)
    khac "f1.nginx-la-anh-khac" "$anh_c" "$anh_b"
    kiem "f1.nginx-mang-cau-hinh-ban-ke-tiep" "$(docker exec "$(cid nginx)" grep -cxF '# dien tap: ban ke tiep' /etc/nginx/nginx.conf || true)" 1
    kiem "f1.marker-khop-anh" "$(marker_khop_anh)" 4
    mat_anh f1.anh-nginx-ban-moi "$anh_b"
    bat_post f1
    doi_ban_dat f1-ve-cu to-old
    co_dong "f1.noi-dang-dung-lai" "đang dựng lại nó từ nginx/ của bản $SHA_MOI"
    kiem "f1.ten-local-khong-bi-cuop" "$(anh_co_ten qlts-nginx:local)" "$anh_c" # tên ấy là của lượt gạt cần, lượt deploy sau
    nhan_anh_nginx_giu
    khac "f1.khong-giu-nham-anh-dang-chay" "${ANH_MOI[nginx]}" "$anh_c"
    do_tron f1-ve-cu cu
    kiem "f1-ve-cu.nginx-dung-noi-dung" "$(nginx_khac_git "$SHA_CU")" ""
    doi_ban_dat f1-ve-moi to-new
    tat_post f1
    do_tron f1-ve-moi moi
    kiem "f1-ve-moi.nginx-dung-noi-dung" "$(nginx_khac_git "$SHA_MOI")" ""
    kiem "f1-ve-moi.backend-van-dong" "$(bien_backend)" true

    muc "2. HEAD về lại bản mới, mở băng theo §6.1b, rồi lùi và về lần nữa: dùng lại đúng ảnh đã giữ. Lần nào cũng có hai dịch vụ khởi động lại, cái sau đúng lúc script chỉ còn đợi cái trước"
    git checkout -q --detach "$SHA_MOI"
    gat_moi f2-mo false
    lay_moc_kho
    anh_b=${ANH_MOI[nginx]}
    doi_ban_hai_lan_len_lai f2-ve-cu to-old "$SHA_CU" "$(anh_ban_ke nginx)"
    kiem "f2.van-la-anh-da-giu" "$(anh_co_ten "qlts-nginx:kept-$SHA_MOI")" "$anh_b"
    do_tron f2-ve-cu cu
    doi_ban_hai_lan_len_lai f2-ve-moi to-new "$SHA_MOI" "$anh_b"
    do_tron f2-ve-moi moi

    muc "3. Chưa lùi lần nào mà ảnh nginx đang chạy khác marker: to-new đưa nginx về đúng bản mới, marker lại khớp cả năm, deploy.sh THẬT đi tới lệnh dựng ảnh"
    docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -F ":kept-$SHA_MOI" | xargs docker image rm > /dev/null
    rm -rf -- "${OPS:?}/kept-$SHA_MOI"
    { docker image ls --format '{{.Repository}}:{{.Tag}}' qlts-nginx | grep ':truoc-ghim-' || true; } | xargs -r docker image rm > /dev/null
    sang_ban_ke_tiep f3
    dong_theo_8_1 f3-dong
    kiem "f3.marker-khop-anh" "$(marker_khop_anh)" 4
    mat_anh f3.anh-nginx-ban-moi "$anh_b"
    doi_ban_dat f3-khop-lai to-new
    nhan_anh_nginx_giu
    do_tron f3-khop-lai moi
    kiem "f3-khop-lai.nginx-dung-noi-dung" "$(nginx_khac_git "$SHA_MOI")" ""
    git checkout -q --detach "$SHA_MOI"
    lay_moc_kho
    deploy_that f3-deploy
    toi_lenh_dung_anh f3-deploy

    muc "4. Mở băng: hai tầng cùng mở, ảnh nguyên, marker khớp"
    gat_moi f4-mo false
}

# ── G ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
bien_backend() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$(cid backend)" | sed -n 's/^ADMISSION_FROZEN=//p'; }
anh_co_ten() { docker image inspect -f '{{.Id}}' "$1"; }
ai_tra_503() { # mã trong thân câu trả lời: nginx hay backend là bên từ chối
    curl -s --max-time 15 --cacert "$CA" --resolve "$TEN_MIEN_THU:443:127.0.0.1" -X POST "https://$TEN_MIEN_THU/api/admissions/" | grep -oE '"code": ?"[A-Z_]+"' | grep -oE '[A-Z_]{5,}' || echo khong-ai
}
dat_co() { # dat_co <nhãn> <true|false>: hai dòng cờ của .env.production
    sed -i "s/^\(NGINX_\)\?ADMISSION_FROZEN=.*/\1ADMISSION_FROZEN=$2/" .env.production
    kiem "$1.da-doi-hai-dong" "$(grep -cxE "(NGINX_)?ADMISSION_FROZEN=$2" .env.production)" 2
}
khoi_moi() { # NGUYÊN khối lệnh của §6.1b, từ cổng cây sạch tới các phép đo
    awk '/^### 6\.1b\./ {t = 1; next} t && /^### / {exit} t' Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md \
        | awk '/^```bash/ && !x {g = 1; next} /^```/ {if (g) x = 1; g = 0} g' > "$RA/khoi-gat-can"
    kiem "khoi.dung-khuon" "$(grep -cE '^docker compose .* up -d --no-deps --no-build --wait backend$' "$RA/khoi-gat-can")|$(grep -cF 'QLTS_NGINX_ANH_GHIM="$ANH_NGINX" bash scripts/nginx-apply.sh "$DOMAIN"' "$RA/khoi-gat-can")|$(grep -vE '^ *#' "$RA/khoi-gat-can" | grep -c 'build nginx' || true)|$(grep -c '^curl ' "$RA/khoi-gat-can")" "1|1|0|6"
}
gat_moi() { # gat_moi <nhãn> <true|false>: đổi cờ, chạy nguyên khối, đo máy
    local anh be post=thoi-503
    anh=$(anh_dang_chay nginx) be=$(anh_dang_chay backend)
    dat_co "$1" "$2"
    chay "$1" 900 bash "$RA/khoi-gat-can"; phai "$1"
    CAN_GAT="$2"
    kiem "$1.bien-hai-tang" "$(bien_backend)|$(bien_nginx)" "$2|$2"
    kiem "$1.anh-nguyen" "$(anh_dang_chay nginx)|$(anh_dang_chay backend)|$(anh_co_ten qlts-nginx:local)" "$anh|$be|$anh"
    kiem "$1.marker-khop-anh" "$(marker_khop_anh)" 5
    kiem "$1.qua-ten-mien" "$(ba_ma)" "200 200 401"
    [ "$(ma_post /api/admissions/)" != 503 ] || post=503
    if [ "$2" = true ]; then
        kiem "$1.post-tuyen-sinh" "$post|$(ai_tra_503)" "503|NGINX_ADMISSION_FROZEN"
        kiem "$1.khoi-tu-do" "$(grep -cE -- '-> 503$' "$TEP")|$(grep -cE -- '-> [1-5][0-9][0-9]$' "$TEP")" "3|6"
    else
        kiem "$1.post-tuyen-sinh" "$post" thoi-503
        kiem "$1.khoi-tu-do" "$(grep -cE -- '-> 503$' "$TEP" || true)|$(grep -cE -- '-> [1-5][0-9][0-9]$' "$TEP")" "0|6"
    fi
    so "$1.tag-cuu-ho" "$(docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -c '^qlts-nginx:truoc-ghim-' || true)"
    deploy_that "$1-deploy"
    toi_lenh_dung_anh "$1-deploy"
}
gat_dung() { # gat_dung <nhãn> <chuỗi phải thấy>: khối phải dừng trước khi đổi gì
    local truoc
    truoc=$(id_moi_container)
    chay "$1" 300 bash "$RA/khoi-gat-can"
    kiem "$1.thoat" "$RC" 1
    co_dong "$1.noi-ro" "$2"
    kiem "$1.khong-doi-container" "$(id_moi_container)" "$truoc"
}
kich_ban_G() {
    local dang ke_tiep ng sha
    dung_ban_moi_de_doi
    khoi_moi

    muc "1. Đóng, mở, đóng lại rồi mở: ảnh nguyên, marker khớp cả năm, deploy.sh THẬT đi tới lệnh dựng ảnh"
    gat_moi g1-dong true
    gat_moi g1-mo false
    gat_moi g1-dong-lai true
    gat_moi g1-mo-lai false

    muc "2. Cây có sửa tay, rồi có tệp lạ: dừng trước khi đổi gì"
    dat_co g2 true
    printf '\n# troi\n' >> nginx/nginx.conf
    gat_dung g2-sua-tay "CÂY BẨN ở nginx/"
    git checkout -q -- nginx/nginx.conf
    : > nginx/templates/la.conf.template
    gat_dung g2-tep-la "nginx/ còn tệp UNTRACKED"
    rm -f -- nginx/templates/la.conf.template

    muc "3. Đang dở một lượt deploy: HEAD và tag qlts-nginx:local đã là của bản kế tiếp. nginx từ chối, khối dừng, backend vẫn đóng"
    dang=$(anh_dang_chay nginx)
    printf '\n# dien tap: ban ke tiep\n' >> nginx/nginx.conf
    git -c user.name=thu -c user.email=thu@example.invalid commit -q -m "ban ke tiep" -- nginx/nginx.conf
    chay g3-dung-anh 600 "${DC[@]}" build nginx; phai g3-dung-anh
    ke_tiep=$(anh_co_ten qlts-nginx:local) ng=$(cid nginx)
    khac "g3.anh-ban-ke-tiep-khac" "$ke_tiep" "$dang"
    chay g3-dong 900 bash "$RA/khoi-gat-can"
    kiem "g3-dong.thoat" "$RC" 1
    co_dong "g3-dong.cong-noi-dung-tu-choi" "candidate KHÔNG mang cấu hình của cây nguồn hiện tại"
    co_dong "g3-dong.noi-ro-moi-mot-tang" "nginx CHƯA áp cần gạt, mới chỉ có backend"
    kiem "g3-dong.khong-do-tiep" "$(grep -cE -- '-> [0-9]{3}$' "$TEP" || true)" 0
    kiem "g3-dong.nginx-nguyen" "$(cid nginx)|$(anh_dang_chay nginx)|$(bien_nginx)" "$ng|$dang|false"
    kiem "g3-dong.tag-tra-lai" "$(anh_co_ten qlts-nginx:local)" "$ke_tiep"
    kiem "g3-dong.backend-dang-dong" "$(ma_post /api/admissions/)|$(ai_tra_503)" "503|ADMISSION_FROZEN"
    kiem "g3-dong.marker-khop-anh" "$(marker_khop_anh)" 5
    kiem "g3-dong.qua-ten-mien" "$(ba_ma)" "200 200 401"

    muc "4. Vẫn phải đóng cả nginx ngay: hai lệnh của §8.1 Step 1. Ảnh nginx đổi, nên deploy.sh THẬT dừng ở Step 3b như sổ nói"
    awk '/^# Step 1: Re-freeze admission/ {t = 1} t && /^# Step 2: / {exit} t' Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md > "$RA/khoi-8-1"
    kiem "g4.khoi-dung-khuon" "$(grep -cE ' build nginx$' "$RA/khoi-8-1")|$(grep -cxF 'bash scripts/nginx-apply.sh "$DOMAIN"' "$RA/khoi-8-1")" "1|1"
    chay g4-dong 900 bash "$RA/khoi-8-1"; phai g4-dong
    kiem "g4-dong.ca-hai-tang" "$(bien_backend)|$(bien_nginx)|$(ma_post /api/admissions/)|$(ai_tra_503)" "true|true|503|NGINX_ADMISSION_FROZEN"
    khac "g4-dong.anh-nginx-doi" "$(anh_dang_chay nginx)" "$dang"
    kiem "g4-dong.marker-khop-anh" "$(marker_khop_anh)" 4
    sha="$SHA_MOI" SHA_MOI=$(git rev-parse HEAD) # deploy.sh đòi đúng SHA của cây đang có
    deploy_that g4-deploy
    SHA_MOI="$sha"
    co_dong "g4-deploy.dung-o-marker" "LỆCH marker ở 'nginx'"
}

muc "Kịch bản $KICH_BAN — bản cũ ${SHA_CU:0:8}, bản mới ${SHA_MOI:0:8} (ảnh ứng dụng từ ${SHA_ANH_MOI:0:8})"
so docker "$(docker version -f '{{.Server.Version}}')"
so compose "$(docker compose version --short)"
"kich_ban_$KICH_BAN"
muc "Hết"
ghi "TONG|kich-ban-$KICH_BAN|dat=$(grep -c '|DAT$' "$KQ" || true)|hong=$SO_HONG"
[ "$SO_HONG" -eq 0 ]
