#!/usr/bin/env bash
# =============================================================================
# QLTS — áp cấu hình nginx: THỬ TRƯỚC, THAY SAU
# =============================================================================
# Usage: scripts/nginx-apply.sh <domain>
#        scripts/nginx-apply.sh --so-anh <ảnh> <thư mục nginx/>   chỉ so, không áp gì: xem "CHỈ SO"
#
# Biến môi trường (chỉ để bài kiểm hồi quy trỏ script này vào một stack cô lập;
# bỏ trống là chạy đúng như prod):
#   QLTS_COMPOSE_ENV_FILE   mặc định `.env.production`
#   QLTS_COMPOSE_EXTRA      tham số compose thêm, tách theo khoảng trắng
#                           (vd: "-f tests-e2e/... -p qltsngx")
#
# Biến vận hành thật:
#   QLTS_NGINX_NO_DEPS      mặc định 1. Đặt 0 khi backend/frontend CHƯA chắc
#                           đang chạy — `scripts/setup-ssl.sh` (cài SSL lần đầu
#                           trên VPS mới, HOẶC chạy lại trên máy đang phục vụ)
#                           là đúng ca đó. nginx phân giải hostname upstream
#                           NGAY LÚC NẠP CONFIG, nên thiếu upstream thì nginx
#                           chết `[emerg] host not found in upstream "backend"`.
#                           = 0 ⇒ bật Nhịp 0: dựng upstream CÒN THIẾU, KHÔNG BAO
#                           GIỜ thay container ứng dụng đang có (xem Nhịp 0).
#                           Tên biến giữ vì lý do lịch sử: bước nginx (Nhịp 3)
#                           nay LUÔN `--no-deps`, bất kể giá trị.
#
# Vì sao tách khỏi `deploy.sh`: để bài kiểm hồi quy chạy ĐÚNG đoạn mã mà deploy
# sẽ chạy. Một bản chép lại trong test chỉ chứng minh giả định của người viết
# test — mà chính lớp sai ấy là thứ PR này ra đời để đóng.
#
# Ba nhịp:
#   1. dựng `nginx-candidate` — cùng image, cùng biến, cùng healthcheck, KHÔNG
#      publish cổng nào nên không tranh chấp với container đang phục vụ;
#   2. đo hành vi thật của nó (TLS + SNI thật, route backend, route frontend)
#      bằng `scripts/nginx-verify.sh`. Hỏng ⇒ thoát khác 0, và container đang
#      phục vụ CHƯA HỀ BỊ ĐỤNG TỚI;
#   3. đạt ⇒ ĐÚNG MỘT lần `up -d`; kèm `--force-recreate` chỉ khi container đang có
#      chạy ảnh KHÁC bản vừa chứng minh.
#
# Vì sao KHÔNG `--force-recreate` vô điều kiện (nó từng nằm ở đây): lệnh ấy
# stop+remove container đang phục vụ TRƯỚC khi có bất kỳ thứ gì được kiểm.
# Template hỏng, chứng thư thiếu hay DOMAIN rỗng đều cho cùng một kết cục —
# :80 và :443 chết, `restart: unless-stopped` quay vòng, không đường lùi.
# Cấu hình nay nằm trong image (nginx/Dockerfile) nên đổi template là đổi image
# và Compose tự recreate; ảnh trùng thì nginx không bị khởi động lại.
# =============================================================================
set -euo pipefail

export MSYS_NO_PATHCONV=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOMAIN="${1:?thiếu tham số: domain}"

RED='\033[0;31m'; GREEN='\033[0;32m'; NC='\033[0m'
log() { echo -e "${GREEN}[NGINX]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1" >&2; exit 1; }

# Biến ghim có mặt mà rỗng: nơi gọi định áp đúng một ảnh nhưng đã đánh mất nó. Coi như không ghim thì script áp `qlts-nginx:local`, có
# thể là một ảnh khác cùng nội dung nên G1 không thấy. Biến vắng hẳn mới là lượt không ghim.
[ -n "${QLTS_NGINX_ANH_GHIM-vang}" ] \
    || error "QLTS_NGINX_ANH_GHIM có mặt mà rỗng: nơi gọi định ghim một ảnh nhưng không đưa được ảnh nào. Không định ghim thì bỏ hẳn biến ấy. CHƯA đổi gì."

_ENV_FILE="${QLTS_COMPOSE_ENV_FILE:-.env.production}"
read -r -a _EXTRA <<< "${QLTS_COMPOSE_EXTRA:-}"
_COMPOSE=(docker compose -f docker-compose.yml --env-file "$_ENV_FILE" "${_EXTRA[@]}")

_don_candidate() {
    "${_COMPOSE[@]}" --profile candidate rm -sfv nginx-candidate >/dev/null 2>&1 || true
}

_nhat_ky() {
    "${_COMPOSE[@]}" --profile production --profile candidate logs --tail=60 "$1" 2>&1 || true
}

# =============================================================================
# Cổng NỘI DUNG (G1) + cổng ĐỒNG NHẤT (G2)
# =============================================================================
# Khoảng trống mà hai cổng này đóng: script NÀY KHÔNG BUILD GÌ CẢ.
# `--profile candidate up -d --no-deps --force-recreate nginx-candidate` thay
# CONTAINER chứ không thay IMAGE, và `nginx` với `nginx-candidate` dùng chung
# đúng một tag (`qlts-nginx:local`, anchor `x-nginx-base`). Nên chuỗi này:
#     sửa nginx/templates/default.conf.template  →  bash scripts/nginx-apply.sh
# cho ra một candidate dựng từ ảnh CŨ, healthcheck xanh, `nginx-verify.sh` xanh
# (ảnh cũ phục vụ tốt — đó chính là vấn đề), rồi in "cấu hình mới đã được áp".
# Đường deploy chính build ở `scripts/deploy.sh` Step 7 nên không dính; hai
# người gọi KHÔNG qua build thì có: `scripts/setup-ssl.sh` và mọi lần gõ tay
# theo runbook.
#
# Chuỗi đúng là `Dockerfile COPY` → `compose build` → `compose up`: Compose
# recreate vì IMAGE ID đổi, không phải vì thấy tệp nguồn đổi.
#
# G1 so NGUỒN với BẢN TRONG CONTAINER ĐANG CHẠY ở đúng tầng mà COPY đặt chúng
# xuống — tức bản TRƯỚC render. `envsubst` của entrypoint chính thức biến
# `/etc/nginx/templates/*.template` thành `/etc/nginx/conf.d/*` (thay `${DOMAIN}`,
# `${NGINX_ADMISSION_FROZEN}`), nên so byte ở tầng `conf.d` là không thể. Ở tầng
# `/etc/nginx/templates/` thì `COPY` là phép chép NGUYÊN BYTE, so được chắc chắn.
#
# G1 đi CẢ HAI CHIỀU:
#   xuôi  nguồn → ảnh : mọi tệp nguồn phải có mặt trong ảnh, đúng từng byte;
#   ngược ảnh → nguồn : không tệp cấu hình QLTS nào được nằm lại trong ảnh sau
#                       khi đã bị xoá khỏi nguồn.
# Thiếu chiều ngược thì XOÁ một template khỏi nguồn mà chưa build lại sẽ lọt
# trọn vẹn: vòng duyệt chiều xuôi chỉ đi qua các tệp CÒN tồn tại ở nguồn, nên nó
# không thấy gì; entrypoint thì vẫn render tệp cũ trong ảnh thành
# `/etc/nginx/conf.d/*` và nginx vẫn `include` nó. Đúng lớp lỗi mà cổng này sinh
# ra để chặn, chỉ ở chiều ngược lại.
_HEX64='^[0-9a-f]{64}$'
_MOC_LIET_KE='__QLTS_HET__'
_NGUON_NGINX="$(cd "$SCRIPT_DIR/.." && pwd)/nginx"   # cây nguồn để so; `--so-anh` trỏ sang cây khác
_DOCKERFILE_NGINX="$_NGUON_NGINX/Dockerfile"
# Số chỗ mà ảnh CHẮC CHẮN khác nguồn ở lần so gần nhất. Mã 1 của `_cong_noi_dung` gộp cả ca không đọc được.
_SO_LECH=0

# Bảng suy TỪ CHÍNH `nginx/Dockerfile`, không chép tay (CLAUDE.md §6). Hai loại
# dòng, cùng một lần đọc — MỘT nguồn chuẩn cho cả hai chiều của cổng (§7):
#
#   F<TAB><nguồn tuyệt đối><TAB><đường trong container>   một tệp được COPY
#   D<TAB><thư mục trong container>                       một ĐÍCH dạng thư mục
#
# Dòng `D` phát cho MỌI `COPY` có `<đích>` kết thúc bằng `/`, kể cả khi nguồn là
# một tệp đơn (`COPY bootstrap/default.conf.template /etc/nginx/templates-bootstrap/`):
# thư mục ấy vẫn là nơi một tệp mồ côi có thể nằm lại và vẫn được envsubst render.
#
# Chỉ mô hình hoá dạng `COPY <nguồn> <đích>` hai tham số, không cờ, không ký tự
# đại diện. Gặp dạng khác thì TRẢ LỖI chứ không bỏ qua: một `COPY --chown=…` mới
# thêm mà cổng lặng lẽ không soi thì cổng ấy đang xanh giả.
_bang_tep_trong_anh() {
    local dong src dst nguon base f rel
    if [ ! -f "$_DOCKERFILE_NGINX" ]; then
        echo "không đọc được $_DOCKERFILE_NGINX" >&2
        return 1
    fi
    # `ADD` ghi vào ảnh y như `COPY` nhưng cổng không mô hình hoá nó ⇒ một
    # `ADD templates/ …` sẽ đi vòng qua toàn bộ cổng này mà không ai thấy.
    # Từ chối thẳng thay vì bỏ qua im lặng.
    if grep -qE '^[[:space:]]*ADD[[:space:]]' "$_DOCKERFILE_NGINX"; then
        echo "nginx/Dockerfile có lệnh ADD — cổng nội dung chỉ mô hình hoá COPY" >&2
        return 1
    fi
    while IFS= read -r dong; do
        dong="${dong%$'\r'}"
        set -f
        # shellcheck disable=SC2086
        set -- $dong
        set +f
        if [ "$#" -ne 3 ]; then
            echo "COPY không phải dạng <nguồn> <đích> hai tham số: $dong" >&2
            return 1
        fi
        src="$2"; dst="$3"
        case "$src$dst" in
            *'--'*|*'*'*|*'?'*|*'['*|*'$'*|*'|'*)
                echo "COPY mang cờ hoặc ký tự đại diện, cổng nội dung không mô hình hoá được: $dong" >&2
                return 1
                ;;
        esac
        case "$dst" in
            /*) ;;
            *) echo "COPY có đích không tuyệt đối: $dong" >&2; return 1 ;;
        esac
        case "$dst" in
            */) printf 'D\t%s\n' "$dst" ;;
        esac
        if [ "${src%/}" != "$src" ]; then
            case "$dst" in
                */) ;;
                *) echo "COPY thư mục nhưng đích không kết thúc bằng '/': $dong" >&2; return 1 ;;
            esac
            base="$_NGUON_NGINX/${src%/}"
            if [ ! -d "$base" ]; then
                echo "thiếu thư mục nguồn $base" >&2
                return 1
            fi
            while IFS= read -r f; do
                rel="${f#"$base"/}"
                printf 'F\t%s\t%s\n' "$f" "$dst$rel"
            done < <(find "$base" -type f | LC_ALL=C sort)
        else
            nguon="$_NGUON_NGINX/$src"
            if [ ! -f "$nguon" ]; then
                echo "thiếu tệp nguồn $nguon" >&2
                return 1
            fi
            case "$dst" in
                */) printf 'F\t%s\t%s\n' "$nguon" "$dst$(basename "$src")" ;;
                *)  printf 'F\t%s\t%s\n' "$nguon" "$dst" ;;
            esac
        fi
    done < <(grep -E '^[[:space:]]*COPY[[:space:]]' "$_DOCKERFILE_NGINX")
}

# Ảnh NỀN mà `nginx/Dockerfile` khai ở `FROM` — suy từ chính Dockerfile, cùng lý
# do như bảng COPY. Nhiều `FROM` (multi-stage) hay `FROM x AS y` thì cổng KHÔNG
# mô hình hoá được ⇒ TRẢ LỖI, không đoán.
_anh_nen() {
    local so dong
    so=$(grep -cE '^[[:space:]]*FROM[[:space:]]' "$_DOCKERFILE_NGINX" 2>/dev/null || true)
    if [ "$so" != "1" ]; then
        echo "nginx/Dockerfile có ${so:-0} dòng FROM; cổng chỉ mô hình hoá đúng MỘT" >&2
        return 1
    fi
    dong=$(grep -E '^[[:space:]]*FROM[[:space:]]' "$_DOCKERFILE_NGINX")
    dong="${dong%$'\r'}"
    set -f
    # shellcheck disable=SC2086
    set -- $dong
    set +f
    if [ "$#" -ne 2 ]; then
        echo "dòng FROM không phải dạng 'FROM <ảnh>' (có --platform hoặc AS?): $dong" >&2
        return 1
    fi
    printf '%s\n' "$2"
}

# Liệt kê tệp trong các thư mục ĐÍCH — kết bằng một MỐC.
#
# Vì sao phải có mốc: `docker exec`/`docker run` có thể trả 0 với đầu ra CỤT
# (mạng đứt giữa chừng, container bị giết). Một danh sách cụt trông y hệt một
# danh sách "không có tệp thừa nào" — tức lỗi đọc hoá thành "đạt". Thiếu mốc
# ⇒ ĐỎ.
_liet_ke_trong_container() {
    local cid="$1"; shift
    docker exec "$cid" sh -c \
        'for d in "$@"; do find "$d" -type f 2>/dev/null; done; echo '"$_MOC_LIET_KE" \
        sh "$@" 2>/dev/null
}

# Ảnh nền phải CÓ SẴN cục bộ — `_cong_noi_dung` kiểm bằng `docker image inspect`
# TRƯỚC khi gọi hàm này. `docker run` trên một tag vắng mặt sẽ đi KÉO TỪ MẠNG
# giữa lúc deploy, biến cổng thành phụ thuộc mạng.
_liet_ke_trong_anh_nen() {
    local nen="$1"; shift
    docker run --rm --entrypoint sh "$nen" -c \
        'for d in "$@"; do find "$d" -type f 2>/dev/null; done; echo '"$_MOC_LIET_KE" \
        sh "$@" 2>/dev/null
}

# Thư mục ĐÍCH mà CHÍNH ẢNH ĐANG CHẠY đã được COPY vào — đọc từ lịch sử build
# của nó, không từ `nginx/Dockerfile` hiện tại.
#
# Vì sao cần: `_bang_tep_trong_anh` chỉ phát dòng `D` cho các `COPY` CÒN TRONG
# Dockerfile. Xoá HẲN một dòng `COPY` (khác với xoá tệp nguồn) thì thư mục đích
# của nó biến mất khỏi tập cần soi ⇒ chiều ngược không bao giờ nhìn vào đó ⇒
# tệp cũ còn trong ảnh vẫn được entrypoint render/thi hành mà cổng vẫn xanh.
# Tập thư mục phải KHÔNG CO LẠI khi một dòng COPY biến mất.
#
# Ảnh mang sẵn câu trả lời: `docker history` in nguyên văn từng `COPY` đã dựng
# nên nó. Phần của ảnh NỀN nằm ở ĐUÔI và trùng khít lịch sử của chính ảnh nền,
# nên phần RIÊNG của QLTS = lịch sử ảnh trừ đi đuôi ấy. Không chép tay đường dẫn
# nào, và tự động đúng cho mọi `COPY` thêm về sau.
#
# Đuôi KHÔNG trùng ⇒ ảnh nền cục bộ không phải bản đã dựng ra ảnh này ⇒ cả phép
# trừ tập nền lẫn phép suy thư mục cũ đều mất cơ sở ⇒ TRẢ LỖI (fail-closed),
# không đoán.
_dich_copy_trong_lich_su() {
    local anh="$1" nen="$2" ls_anh ls_nen so_anh so_nen duoi rieng dong dst
    ls_anh=$(docker history --no-trunc --format '{{.CreatedBy}}' "$anh" 2>/dev/null) \
        || { echo "không đọc được lịch sử build của ảnh '$anh'" >&2; return 1; }
    ls_nen=$(docker history --no-trunc --format '{{.CreatedBy}}' "$nen" 2>/dev/null) \
        || { echo "không đọc được lịch sử build của ảnh nền '$nen'" >&2; return 1; }
    if [ -z "$ls_anh" ] || [ -z "$ls_nen" ]; then
        echo "lịch sử build rỗng" >&2; return 1
    fi
    so_anh=$(printf '%s\n' "$ls_anh" | wc -l)
    so_nen=$(printf '%s\n' "$ls_nen" | wc -l)
    if [ "$so_anh" -le "$so_nen" ]; then
        echo "lịch sử ảnh ($so_anh dòng) không dài hơn lịch sử nền ($so_nen dòng)" >&2
        return 1
    fi
    duoi=$(printf '%s\n' "$ls_anh" | tail -n "$so_nen")
    if [ "$duoi" != "$ls_nen" ]; then
        echo "đuôi lịch sử KHÔNG trùng ảnh nền — ảnh nền cục bộ không phải bản đã dựng ra ảnh này" >&2
        return 1
    fi
    rieng=$(printf '%s\n' "$ls_anh" | head -n "$((so_anh - so_nen))")
    # Không một dòng `COPY ` nào trong phần riêng ⇒ ta KHÔNG đọc được định dạng
    # lịch sử (builder cổ ghi `/bin/sh -c #(nop) COPY dir:<hash> in <đích>`),
    # chứ không phải "ảnh này không COPY gì". Hai ca ấy trông giống hệt nhau và
    # ca sau là điểm mù — nên TRẢ LỖI thay vì trả về tập rỗng.
    if ! printf '%s\n' "$rieng" | grep -q '^COPY '; then
        echo "phần riêng của lịch sử không có dòng COPY nào đọc được (builder cổ?)" >&2
        return 1
    fi
    while IFS= read -r dong; do
        case "$dong" in
            COPY\ *) ;;
            ADD\ *)
                echo "lịch sử ảnh có lệnh ADD — cổng chỉ mô hình hoá COPY: $dong" >&2
                return 1
                ;;
            *COPY\ *)
                # Có chữ `COPY` nhưng KHÔNG ở đầu dòng ⇒ một định dạng lịch sử
                # ta không đọc được (vd builder cổ). Bỏ qua thì đích của nó
                # không bao giờ vào tập soi — đúng điểm mù cổng này đang đóng.
                echo "dòng lịch sử mang COPY ở dạng không đọc được: $dong" >&2
                return 1
                ;;
            *)
                # Các lệnh còn lại (RUN/ENV/CMD/LABEL/EXPOSE/…) KHÔNG đưa tệp vào
                # ảnh qua COPY nên không sinh được "đích COPY" nào để canh. Bỏ
                # qua chúng KHÔNG giấu được điểm mù nào của mô hình này.
                # Ranh giới đã biết, ghi ra chứ không giấu: tệp do `RUN` tạo ra
                # nằm NGOÀI mô hình của cổng — cùng ranh giới với `ADD`.
                continue
                ;;
        esac
        dong="${dong% # buildkit}"
        set -f
        # shellcheck disable=SC2086
        set -- $dong
        set +f
        # KHÔNG `continue`: một dòng COPY không phân tích được, xen giữa những
        # dòng hợp lệ, vẫn lọt qua phép kiểm `grep -q '^COPY '` ở trên. Bỏ qua
        # nó là đúng cái điểm mù ca9 vừa đóng, chỉ ở mức MỘT DÒNG.
        if [ "$#" -lt 3 ]; then
            echo "dòng COPY trong lịch sử không phân tích được: $dong" >&2
            return 1
        fi
        dst="${!#}"
        case "$dst" in
            /)
                echo "lịch sử có COPY vào gốc '/' — cổng không mô hình hoá được" >&2
                return 1
                ;;
            */) printf 'D\t%s\n' "$dst" ;;
            /*) printf 'F\t%s\n' "$dst" ;;
            *)
                echo "đích COPY trong lịch sử không tuyệt đối: $dst" >&2
                return 1
                ;;
        esac
    done <<< "$rieng"
}

# G1 — cổng NỘI DUNG. Mọi nhánh hỏng đều ĐỎ: không đọc được Dockerfile, bảng
# rỗng, không đọc được checksum ở một trong hai phía, hay checksum lệch. KHÔNG
# có nhánh nào biến "không đo được" thành "đạt" — đó đúng là lớp sai mà cả tệp
# này ra đời để đóng.
#
# CHIỀU NGƯỢC — phân biệt "tệp của QLTS" với "tệp của ảnh nền" thế nào
# --------------------------------------------------------------------------
# `/etc/nginx/templates/` và `/etc/nginx/templates-bootstrap/` là phát minh của
# ta (đo trên `nginx:1.27-alpine`: cả hai KHÔNG tồn tại), nhưng
# `/docker-entrypoint.d/` thì ảnh nền đã có sẵn bốn script chính thức. So NGUYÊN
# TẬP thư mục ở đó sẽ đỏ vĩnh viễn, nên cũng vô dụng như không so.
#
# Cách phân biệt: tập "thuộc QLTS" = (tệp trong ảnh) trừ (tệp có trong ẢNH NỀN),
# với ảnh nền lấy từ chính dòng `FROM` của `nginx/Dockerfile` — suy ra, không
# chép tay một danh sách bốn script (danh sách ấy sẽ trôi ngay lần nâng nginx
# kế tiếp; đo hôm nay đã cho `15-local-resolvers.envsh` và
# `10-listen-on-ipv6-by-default.sh`, không phải những cái tên người ta hay đoán).
#
# Tag `FROM` có thể đã trôi so với lúc build. Hai chiều trôi, cả hai đều AN TOÀN:
#   * nền có THÊM tệp  ⇒ tệp ấy không nằm trong ảnh ta, trừ đi vô hại;
#   * nền MẤT tệp      ⇒ tệp nền còn trong ảnh ta bị kêu là mồ côi ⇒ ĐỎ OAN.
# Để lọt một tệp mồ côi thì ảnh nền phải mọc ra đúng một tệp trùng tên với tệp
# QLTS vừa bị xoá. Chiều nguy hiểm không mở.
_cong_noi_dung() {
    local cid="$1" bang so=0 hong=0 loai nguon dich
    local hh hc nen dich_tm=() cho_phep="|" ds_anh ds_nen f thua=""
    local anh_ref roots_anh loai_ls r d co nen_ra nen_rc
    _SO_LECH=0
    if [ -z "$cid" ]; then
        log "  cổng nội dung: không có container để soi"
        return 1
    fi
    if ! bang=$(_bang_tep_trong_anh); then
        log "  cổng nội dung: không dựng được bảng tệp từ nginx/Dockerfile"
        return 1
    fi
    if [ -z "$bang" ]; then
        log "  cổng nội dung: nginx/Dockerfile không có COPY nào — cổng sẽ xanh vô nghĩa"
        return 1
    fi

    # --- chiều XUÔI: nguồn → ảnh ------------------------------------------
    while IFS=$'\t' read -r loai nguon dich; do
        if [ "$loai" = "D" ]; then
            # dòng thư mục: `nguon` giữ đường trong container, không có `dich`
            [ -n "$nguon" ] || { log "  cổng nội dung: dòng thư mục hỏng"; return 1; }
            dich_tm+=("$nguon")
            continue
        fi
        if [ "$loai" != "F" ] || [ -z "$nguon" ] || [ -z "$dich" ]; then
            log "  cổng nội dung: dòng bảng hỏng"
            return 1
        fi
        so=$((so + 1))
        cho_phep="$cho_phep$dich|"
        hh=$(sha256sum "$nguon" 2>/dev/null | cut -d' ' -f1) || hh=""
        hc=$(docker exec "$cid" sha256sum "$dich" 2>/dev/null | cut -d' ' -f1) || hc=""
        if ! printf '%s' "$hh" | grep -Eq "$_HEX64"; then
            log "  ✗ không đọc được checksum NGUỒN: $nguon"
            hong=$((hong + 1)); continue
        fi
        if ! printf '%s' "$hc" | grep -Eq "$_HEX64"; then
            # Ảnh THIẾU tệp ấy là lệch thật, còn không đọc được thì chưa biết gì. Chỉ tin là thiếu khi chính
            # container trả lời thế: `docker exec` hỏng cũng ra đúng mã 1, như `test -e` trượt.
            if [ "$(docker exec "$cid" sh -c '[ -e "$1" ] || echo thieu' sh "$dich" 2>/dev/null)" = thieu ]; then
                log "  ✗ LỆCH: ảnh THIẾU $dich, còn nguồn có $nguon"
                _SO_LECH=$((_SO_LECH + 1))
            else
                log "  ✗ không đọc được checksum TRONG container ($cid): $dich"
            fi
            hong=$((hong + 1)); continue
        fi
        if [ "$hh" != "$hc" ]; then
            log "  ✗ LỆCH: $nguon ($hh)"
            log "         ≠ $dich ($hc)"
            hong=$((hong + 1)); _SO_LECH=$((_SO_LECH + 1))
        fi
    done <<< "$bang"
    if [ "$so" -eq 0 ]; then
        log "  cổng nội dung: 0 tệp được đối chiếu"
        return 1
    fi

    # --- chiều NGƯỢC: ảnh → nguồn -----------------------------------------
    if ! nen=$(_anh_nen); then
        log "  cổng nội dung: không suy được ảnh nền từ dòng FROM của nginx/Dockerfile"
        return 1
    fi
    # Ảnh nền vắng ⇒ chiều ngược KHÔNG đo được. Trả mã RIÊNG để người gọi nói
    # đúng nguyên nhân: run 40184923904 (25-10-2026) dừng ở đây với thông điệp
    # chung "candidate KHÔNG mang cấu hình", trong khi chiều xuôi đã khớp và
    # thứ thiếu chỉ là ảnh nền trong image store. Rc ≠ 0 mà không có đúng chữ
    # "No such image" là LỖI ĐỌC, không phải "vắng". Chiều xuôi đã thấy lệch
    # thì vẫn báo lệch — kết luận ấy mạnh hơn "chưa đo được".
    nen_ra=$(docker image inspect -f '{{.Id}}' "$nen" 2>&1) && nen_rc=0 || nen_rc=$?
    if [ "$nen_rc" != 0 ]; then
        if [ "$hong" -ne 0 ]; then
            log "  cổng nội dung: $hong tệp lệch/không đọc được ở chiều xuôi (ở trên); chiều ngược cũng không đo được (ảnh nền '$nen' rc=$nen_rc)"
            return 1
        fi
        case "$nen_ra" in
            *"No such image"*)
                log "  cổng nội dung: ảnh nền '$nen' CHƯA CÓ trong image store (Docker: No such image)."
                log "                 Không kéo mạng giữa lúc áp — chiều ngược KHÔNG đối chiếu được."
                return 3 ;;
        esac
        log "  cổng nội dung: KHÔNG đọc được ảnh nền '$nen' (lỗi Docker khác 'No such image', rc=$nen_rc): ${nen_ra:0:200}"
        return 2
    fi

    # Tập đích cần soi = HỢP của (Dockerfile HIỆN TẠI) và (lịch sử của CHÍNH ẢNH
    # đang chạy) — cho CẢ đích thư mục lẫn đích tệp. Chỉ lấy vế đầu thì xoá hẳn
    # một dòng COPY là đích ấy lặng lẽ rơi khỏi tầm soi; chỉ lấy đích thư mục thì
    # hai lệnh chép vào TỆP cụ thể (`/etc/nginx/nginx.conf`,
    # `/etc/nginx/nginx-bootstrap.conf`) rơi vào đúng khoảng trống ấy.
    # Hợp đồng ở `_dich_copy_trong_lich_su`.
    anh_ref=$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null) || anh_ref=""
    if [ -z "$anh_ref" ]; then
        log "  cổng nội dung: không đọc được ảnh của container $cid"
        return 1
    fi
    if ! roots_anh=$(_dich_copy_trong_lich_su "$anh_ref" "$nen"); then
        log "  cổng nội dung: không suy được tập đích CŨ từ lịch sử build của ảnh (lý do ở dòng trên)"
        return 1
    fi
    while IFS=$'\t' read -r loai_ls r; do
        [ -n "$r" ] || continue
        case "$loai_ls" in
            D)
                co=0
                for d in "${dich_tm[@]}"; do
                    if [ "$d" = "$r" ]; then co=1; break; fi
                done
                [ "$co" = "1" ] || dich_tm+=("$r")
                ;;
            F)
                # Đích dạng TỆP không có thư mục để `find`, nên bất biến phải
                # khác: tệp này ĐÃ được COPY vào chính ảnh đang chạy (lịch sử
                # của nó nói thế). Nếu KHÔNG dòng COPY nào của Dockerfile HIỆN
                # TẠI sinh ra nó thì nó là tệp mồ côi.
                #
                # Không cần hỏi ảnh nền ở đây: lịch sử và nội dung đến từ CÙNG
                # một ảnh, nên "lịch sử có dòng COPY này" đã đủ chứng minh tệp
                # trong ảnh là bản của QLTS chứ không phải bản của ảnh nền.
                case "$cho_phep" in
                    *"|$r|"*) ;;
                    *)
                        log "  ✗ MỒ CÔI (đích tệp): $r"
                        log "         do một lệnh COPY ĐÃ BỊ XOÁ khỏi nginx/Dockerfile sinh ra"
                        thua="$thua$r "
                        hong=$((hong + 1)); _SO_LECH=$((_SO_LECH + 1))
                        ;;
                esac
                ;;
            *)
                log "  cổng nội dung: dòng lịch sử hỏng: '$loai_ls'"
                return 1
                ;;
        esac
    done <<< "$roots_anh"

    if [ "${#dich_tm[@]}" -eq 0 ]; then
        log "  cổng nội dung: không có thư mục đích nào để soi chiều ngược"
        return 1
    fi
    if ! ds_anh=$(_liet_ke_trong_container "$cid" "${dich_tm[@]}"); then
        log "  cổng nội dung: không liệt kê được thư mục đích trong container $cid"
        return 1
    fi
    if ! printf '%s\n' "$ds_anh" | grep -qxF "$_MOC_LIET_KE"; then
        log "  cổng nội dung: danh sách tệp trong container CỤT (thiếu mốc kết) — coi như không đọc được"
        return 1
    fi
    if ! ds_nen=$(_liet_ke_trong_anh_nen "$nen" "${dich_tm[@]}"); then
        log "  cổng nội dung: không liệt kê được tệp trong ảnh nền '$nen'"
        return 1
    fi
    if ! printf '%s\n' "$ds_nen" | grep -qxF "$_MOC_LIET_KE"; then
        log "  cổng nội dung: danh sách tệp của ảnh nền CỤT (thiếu mốc kết) — coi như không đọc được"
        return 1
    fi
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        [ "$f" != "$_MOC_LIET_KE" ] || continue
        case "$f" in
            *'|'*|*'*'*|*'?'*|*'['*)
                log "  ✗ đường dẫn trong ảnh mang ký tự cổng không so được: $f"
                hong=$((hong + 1)); continue
                ;;
        esac
        # thuộc ảnh nền ⇒ không phải tệp cấu hình của QLTS.
        # Đọc HẾT danh sách (here-string + `grep -c`), KHÔNG `printf … | grep -q`:
        # danh sách tệp của ẢNH NỀN không có trần cỡ; dưới `pipefail`, grep -q thoát
        # ở dòng khớp đầu, printf nhận SIGPIPE (141) ⇒ "không khớp" ⇒ tệp của ảnh
        # nền bị báo nhầm là MỒ CÔI (F36 vòng 5, §6). "Không khớp" chỉ khi grep đã
        # chạy và ĐẾM 0; lỗi tìm kiếm ⇒ ĐỎ, không đoán.
        _rc_nen=0
        _n_nen=$(grep -cxF -- "$f" <<<"$ds_nen") || _rc_nen=$?
        case "$_rc_nen:$_n_nen" in
            0:[1-9]*) continue ;;
            1:0) ;;
            *)
                log "  ✗ LỖI khi tìm '$f' trong danh sách tệp của ảnh nền (grep rc=$_rc_nen)"
                hong=$((hong + 1)); continue
                ;;
        esac
        # có trong bảng COPY ⇒ đã đối chiếu ở chiều xuôi
        case "$cho_phep" in *"|$f|"*) continue ;; esac
        log "  ✗ MỒ CÔI: $f còn trong ảnh nhưng KHÔNG còn ở cây nguồn"
        thua="$thua$f "
        hong=$((hong + 1)); _SO_LECH=$((_SO_LECH + 1))
    done <<< "$ds_anh"
    if [ -n "$thua" ]; then
        log "  cổng nội dung: tệp mồ côi vẫn được entrypoint render/thi hành: $thua"
    fi

    if [ "$hong" -ne 0 ]; then
        log "  cổng nội dung: $hong lỗi trên $so tệp nguồn + ${#dich_tm[@]} thư mục đích"
        return 1
    fi
    log "  cổng nội dung: $so/$so tệp khớp nguồn, ${#dich_tm[@]} thư mục đích không có tệp mồ côi"
    return 0
}

# Image ID BẤT BIẾN của container. KHÔNG `{{.Config.Image}}`: cái đó trả về
# TÊN:TAG mà container được yêu cầu chạy, và `nginx` với `nginx-candidate` mang
# chung một tag — nên so hai `.Config.Image` luôn khớp kể cả khi tag đã trôi
# sang một bản build khác giữa hai lần đọc. `{{.Image}}` là `sha256:…` của bản
# ảnh container đang THỰC SỰ chạy.
_anh_cua() {
    local cid="$1" id
    [ -n "$cid" ] || return 1
    id=$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null) || return 1
    case "$id" in
        sha256:*)
            printf '%s' "$id" | grep -Eq '^sha256:[0-9a-f]{64}$' || return 1
            printf '%s\n' "$id"
            ;;
        *) return 1 ;;
    esac
}

# Biến môi trường mà container được TẠO với: mỗi biến ĐÚNG MỘT dòng, đã sắp xếp.
# `json` giữ giá trị nhiều dòng nằm trọn trên một dòng. In thô rồi sắp xếp thì hai giá
# trị chỉ khác THỨ TỰ các dòng bên trong lại so ra giống nhau. Trong đó có khoá bí mật:
# chỉ để SO, không bao giờ in giá trị.
_bien_cua() {
    local cid="$1" ra
    [ -n "$cid" ] || return 1
    ra=$(docker inspect -f '{{range .Config.Env}}{{json .}}{{println}}{{end}}' "$cid" 2>/dev/null) || return 1
    [ -n "$ra" ] || return 1
    printf '%s\n' "$ra" | LC_ALL=C sort
}

# TÊN các biến khác nhau giữa hai danh sách của `_bien_cua`.
_ten_bien_lech() {
    LC_ALL=C comm -3 <(printf '%s\n' "$1") <(printf '%s\n' "$2") \
        | sed -n 's/^[[:space:]]*"\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' | LC_ALL=C sort -u | tr '\n' ' '
}

# Chờ một service tới trạng thái healthy.
#
# Vòng chờ cũ chỉ thoát sớm khi trạng thái đúng chữ "unhealthy" — mà đó KHÔNG
# phải ca hỏng thường gặp. nginx chết lúc nạp config thì container `exited`
# hoặc `restarting`, và `docker inspect` trả chuỗi rỗng hoặc "starting"; vòng
# lặp vì thế chạy hết ~120 giây với site đã chết rồi báo một câu vô nghĩa là
# "khong-doc-duoc". Nay mọi trạng thái kết thúc đều được nhận ra ngay.
_cho_healthy() {
    local ten="$1" han="${2:-120}" cid tt sk ma
    cid=$("${_COMPOSE[@]}" --profile production --profile candidate ps -aq "$ten" 2>/dev/null | head -1)
    if [ -z "$cid" ]; then
        log "  không thấy container nào cho service '$ten'"
        return 1
    fi
    local het=$((SECONDS + han))
    while [ "$SECONDS" -lt "$het" ]; do
        tt=$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null || echo "")
        sk=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}khong-co-healthcheck{{end}}' "$cid" 2>/dev/null || echo "")
        case "$tt" in
            exited|dead)
                ma=$(docker inspect -f '{{.State.ExitCode}}' "$cid" 2>/dev/null || echo "?")
                log "  '$ten' đã DỪNG (status=$tt, exit=$ma) — không chờ thêm"
                return 1
                ;;
            restarting)
                log "  '$ten' đang quay vòng khởi động lại — cấu hình không nạp được"
                return 1
                ;;
        esac
        if [ "$sk" = "healthy" ]; then return 0; fi
        if [ "$sk" = "unhealthy" ]; then
            log "  '$ten' unhealthy"
            return 1
        fi
        sleep 3
    done
    log "  '$ten' quá hạn ${han}s (status=${tt:-?}, health=${sk:-?})"
    return 1
}

# --- CHỈ SO: `--so-anh <ảnh> <thư mục nginx/>` -------------------------------
# Cũng cổng nội dung ở trên, cho một ảnh chưa chạy và một cây nguồn bất kỳ. `rollback-keep-data.sh` hỏi trước khi đổi
# dịch vụ nào: tới lúc áp mới bị từ chối thì bốn dịch vụ ứng dụng đã đổi xong. Không đụng tới nginx đang chạy, tag hay Compose.
#
# Container để đọc chạy `sleep` thay cho nginx, không mạng, và tự gỡ sau 5 phút nếu script này bị giết. Chỉ `docker create`
# thì phải đọc bằng cách khác `docker exec`, tức là có hai cổng để trôi khỏi nhau. `--pull never`: ảnh không có trên máy thì
# đỏ, không đi kéo.
#
# Mã thoát: 0 khớp · 10 LỆCH · mã khác là KHÔNG so được. Lệch không dùng mã 1, vì lỗi nào của bash cũng thoát 1.
if [ "$DOMAIN" = --so-anh ]; then
    [ "$#" -eq 3 ] || error "cách dùng: nginx-apply.sh --so-anh <ảnh> <thư mục nginx/>"
    _NGUON_NGINX="$(cd "$3" && pwd)" || error "không vào được thư mục '$3'"
    _DOCKERFILE_NGINX="$_NGUON_NGINX/Dockerfile"
    _CID_SO=$(docker run -d --rm --pull never --network none --entrypoint sleep "$2" 300) \
        || error "không tạo được container từ ảnh '$2' để so (lỗi Docker ở trên)"
    trap 'docker rm -f "$_CID_SO" >/dev/null 2>&1 || true' EXIT
    _RC_G1=0
    _cong_noi_dung "$_CID_SO" || _RC_G1=$?
    [ "$_SO_LECH" -eq 0 ] || exit 10
    exit "$_RC_G1"
fi
trap _don_candidate EXIT

# --- Nhịp 0: bảo đảm upstream sẵn sàng (chỉ khi được yêu cầu) ---------------
# nginx phân giải `upstream backend { server backend:8000; }` NGAY LÚC NẠP
# CONFIG, vô điều kiện. Upstream chưa tồn tại ⇒ `[emerg] host not found in
# upstream "backend"` và container chết ngay — kể cả container candidate.
# Trong luồng deploy thì backend/frontend vừa được khởi động và chờ healthy ở
# Step 8, nên mặc định ta bỏ qua nhịp này. Trên một VPS mới (setup-ssl.sh) thì
# ngược lại: chưa có gì chạy cả.
#
# Gói dọn nhỏ 09-12-2026 (Codex nợ --no-deps, mục 9): `setup-ssl.sh` còn được
# chạy LẠI trên máy ĐANG PHỤC VỤ (gia hạn tay, đổi tên miền), và Step 0 của nó
# `build backend frontend` từ CÂY LÀM VIỆC ⇒ tag ảnh có thể đã DỜI sang một bản
# chưa deploy. Một `up -d` trần ở đây khi ấy RECREATE backend/frontend lên ảnh
# mới — không migration, không cổng nào của deploy.sh — chỉ để bật nginx.
# Hai cờ, mỗi cờ một bất biến:
#   --no-recreate  container ĐÃ CÓ (chạy hay dừng) giữ NGUYÊN — kể cả khi ảnh /
#                  cấu hình đã lệch; chỉ service CHƯA có container mới được
#                  tạo. Cả bốn service (kể cả postgres/redis) đều được liệt kê
#                  TƯỜNG MINH, nên cờ áp thẳng lên từng cái — không dựa vào
#                  chính sách Compose cho `depends_on`.
#   --no-build     không build ngầm giữa lúc cổng 80 đã nhường: ảnh thiếu thì
#                  `up` ĐỎ (fail-closed), không treo mười phút trong một build
#                  không ai thấy. setup-ssl.sh Step 0 đã build/pull đủ trước.
# KHÔNG `--no-deps` ở đây: bốn service đã được liệt kê tường minh, và thứ tự chờ
# `service_healthy` giữa chúng là thứ ta cần giữ.
# Đích: chế độ cài SSL vẫn dựng được upstream CÒN THIẾU, nhưng KHÔNG BAO GIỜ thay
# container ứng dụng đang chạy. Khoá: `test_nhip0_che_do_cai_ssl_mang_co` (lệnh
# thật trên nhật ký argv của docker giả).
# Gói dọn nhỏ lượt 2: tầng CHỦ SỞ HỮU của "không đưa mã chưa deploy vào tag ảnh"
# là `setup-ssl.sh` Step 0a-1 (máy đang phục vụ ⇒ cây làm việc phải = SHA trong
# marker của deploy.sh, sạch, nếu không DỪNG trước build). Hai cờ ở đây là lớp
# phòng thủ thứ hai cho container ĐANG CÓ.
if [ "${QLTS_NGINX_NO_DEPS:-1}" != "1" ]; then
    log "khởi động upstream CÒN THIẾU (nginx phân giải hostname lúc nạp config; container đang có giữ nguyên)..."
    "${_COMPOSE[@]}" --profile production up -d --no-recreate --no-build --wait postgres redis backend frontend \
        || error "upstream không lên được — nginx sẽ không nạp nổi config"
fi

# --- Nhịp 1+2: dựng candidate rồi đo ----------------------------------------
log "dựng nginx-candidate để thử cấu hình mới..."
# --- Chế độ ẢNH GHIM (rollback) ---------------------------------------------
# `QLTS_NGINX_ANH_GHIM` = image id/ref của ảnh nginx đã được ghim TRƯỚC lần
# deploy hỏng (cột 3 của bản kê rollback v2). Dùng khi lùi: ta muốn đúng ảnh
# CŨ chứ không phải một ảnh dựng lại từ nguồn — base image, build-arg và cache
# đều có thể đã đổi từ lần build ấy.
#
# KHÔNG có đường tắt nào bỏ kiểm: sau khi trỏ `qlts-nginx:local` vào ảnh ghim,
# luồng đi tiếp NGUYÊN VẸN — candidate → G1 (nội dung) → nginx-verify.sh (TLS +
# SNI thật) → G2 (đồng nhất ảnh) → mới thay container phục vụ.
#
# ⭐ Thứ tự tự cưỡng chế: G1 so nội dung ảnh với cây `nginx/` HIỆN TẠI. Chạy
# chế độ này TRƯỚC `git checkout $PRE_SHA -- nginx/` thì G1 từ chối — đúng, vì
# ảnh cũ không khớp cây mới. Không cần thêm cổng thứ tự nào.
#
# Hỏng ở bất kỳ đâu ⇒ trả `qlts-nginx:local` về đúng ảnh cũ. Không để lại một
# cái tag trỏ nửa vời.
#
# Ba vế, mỗi vế từng hỏng một cách riêng (đo 25-10, Docker Desktop store
# containerd):
#  1. Đổi tag là MẤT tham chiếu: ảnh cũ không còn tên nào và không container
#     nào dùng thì store containerd GỠ nó ngay — "trả tag về ID cũ" khi ấy
#     không còn gì để trả. ⇒ ghim một tag CỨU HỘ và XÁC NHẬN nó trước khi đổi.
#  2. Trả tag phải được KIỂM: `docker tag … || true` nuốt lỗi, và một lệnh trả
#     0 mà không làm gì cũng lọt. ⇒ đọc lại ID; không khớp thì GIỮ tag cứu hộ
#     và nói rõ lệnh trả tay.
#  3. Chỉ trả khi HỎNG. Trap EXIT chạy cả khi THÀNH CÔNG — bản cũ khi ấy trả
#     `qlts-nginx:local` về ảnh TRƯỚC khi lùi (đo: E2E lùi đạt, container phục
#     vụ ảnh ghim, tag local lại trỏ ảnh khác) ⇒ lần `nginx-apply.sh` kế tiếp
#     (vd cần gạt đóng băng) dựng candidate bằng ảnh sai và bị G1 chặn. Thành
#     công thì tag local GIỮ ảnh ghim (= ảnh đang phục vụ); tag cứu hộ GIỮ ảnh
#     trước khi lùi để còn đường tiến lại.
_ANH_LOCAL_CU=''
_CUU_HO_LOCAL=''
_GHIM_DA_AP=0
# _doc_id_anh <ref> — in image id khi rc 0. rc: 0 có · 3 CHƯA CÓ (daemon nói
# đúng "No such image") · 1 lỗi đọc (mọi ca khác, kể cả rc ≠ 0 mà vẫn in ra
# một id hợp lệ). Lỗi đọc KHÔNG được hiểu thành "chưa có".
_doc_id_anh() {
    local ra r
    ra=$(docker image inspect -f '{{.Id}}' "$1" 2>&1) && r=0 || r=$?
    if [ "$r" = 0 ]; then
        # Regex của bash, không `printf | grep -q`: dưới `pipefail`, grep thoát
        # sớm có thể làm printf ăn SIGPIPE ⇒ một id đúng bị coi là lỗi.
        if [[ $ra =~ ^sha256:[0-9a-f]{64}$ ]]; then
            printf '%s\n' "$ra"
            return 0
        fi
        return 1
    fi
    case "$ra" in *"No such image"*) return 3 ;; esac
    return 1
}
_khoi_phuc_tag_local() {
    local v
    if [ "$_GHIM_DA_AP" = 1 ]; then
        [ -z "$_CUU_HO_LOCAL" ] || log "giữ tag cứu hộ $_CUU_HO_LOCAL = ảnh TRƯỚC khi lùi ($_ANH_LOCAL_CU); bỏ khi không còn cần tiến lại: docker image rm $_CUU_HO_LOCAL"
        return 0
    fi
    [ -n "$_CUU_HO_LOCAL" ] || return 0
    if docker tag "$_CUU_HO_LOCAL" qlts-nginx:local \
        && v=$(_doc_id_anh qlts-nginx:local) && [ "$v" = "$_ANH_LOCAL_CU" ]; then
        docker image rm "$_CUU_HO_LOCAL" >/dev/null \
            || echo -e "${RED}[CẢNH BÁO]${NC} đã trả qlts-nginx:local, nhưng không bỏ được tag cứu hộ $_CUU_HO_LOCAL (ảnh vẫn an toàn)" >&2
        return 0
    fi
    echo -e "${RED}[ERROR]${NC} KHÔNG trả được qlts-nginx:local về $_ANH_LOCAL_CU.
       Ảnh cũ vẫn GIỮ ở tag cứu hộ $_CUU_HO_LOCAL. Trả tay rồi đọc lại ID:
         docker tag $_CUU_HO_LOCAL qlts-nginx:local
         docker image inspect -f '{{.Id}}' qlts-nginx:local" >&2
    return 1
}
_vao_che_do_anh_ghim() {
    local r v
    _GHIM="$QLTS_NGINX_ANH_GHIM"
    _GHIM_ID=$(docker image inspect -f '{{.Id}}' "$_GHIM" 2>/dev/null) \
        || error "QLTS_NGINX_ANH_GHIM='$_GHIM' không phân giải được thành ảnh có trên máy này.
       Lấy ảnh về trước (theo DIGEST, xem rollback-preflight.sh) rồi chạy lại.
       Container đang phục vụ CHƯA bị đụng tới."
    case "$_GHIM_ID" in
        sha256:*) : ;;
        *) error "image id của ảnh ghim sai dạng: '$_GHIM_ID'" ;;
    esac
    _ANH_LOCAL_CU=$(_doc_id_anh qlts-nginx:local) && r=0 || r=$?
    case "$r" in
        0)  _CUU_HO_LOCAL="qlts-nginx:truoc-ghim-$(date -u +%Y%m%dT%H%M%SZ)"
            docker tag "$_ANH_LOCAL_CU" "$_CUU_HO_LOCAL" \
                || error "không ghim được tag cứu hộ $_CUU_HO_LOCAL — qlts-nginx:local CHƯA bị đổi."
            v=$(_doc_id_anh "$_CUU_HO_LOCAL") && [ "$v" = "$_ANH_LOCAL_CU" ] \
                || error "tag cứu hộ $_CUU_HO_LOCAL không xác nhận được = $_ANH_LOCAL_CU — qlts-nginx:local CHƯA bị đổi." ;;
        3)  _ANH_LOCAL_CU=''
            log "qlts-nginx:local chưa có trên máy — không có ảnh cũ để giữ" ;;
        *)  error "không đọc được qlts-nginx:local (lỗi khác 'No such image') — dừng TRƯỚC khi đổi tag." ;;
    esac
    trap '_don_candidate; _khoi_phuc_tag_local' EXIT
    log "chế độ ẢNH GHIM: trỏ qlts-nginx:local -> $_GHIM_ID"
    docker tag "$_GHIM_ID" qlts-nginx:local \
        || error "không trỏ được qlts-nginx:local vào ảnh ghim — dừng trước khi dựng candidate."
}
if [ -n "${QLTS_NGINX_ANH_GHIM:-}" ]; then
    _vao_che_do_anh_ghim
else
    # Đường bình thường: ảnh phải do `compose build` vừa dựng. Script này KHÔNG
    # build (xem đầu tệp) — G1 bên dưới là thứ bắt ca 'quên build'.
    :
fi

if ! "${_COMPOSE[@]}" --profile candidate up -d --no-deps --force-recreate nginx-candidate; then
    _nhat_ky nginx-candidate
    error "không dựng được nginx-candidate — cấu hình mới hỏng; container đang phục vụ giữ nguyên"
fi

if ! _cho_healthy nginx-candidate 90; then
    _nhat_ky nginx-candidate
    error "nginx-candidate không healthy — KHÔNG thay container đang phục vụ"
fi

_CID_CANDIDATE=$("${_COMPOSE[@]}" --profile candidate ps -q nginx-candidate | head -1)
[ -n "$_CID_CANDIDATE" ] || error "không lấy được container id của nginx-candidate"

# --- Cổng NỘI DUNG (G1), TRƯỚC phép đo hành vi -------------------------------
# Đặt trước `nginx-verify.sh` vì ca "template mới chưa vào image" là ca mà phép
# đo hành vi KHÔNG THỂ thấy: ảnh cũ phục vụ hoàn hảo, cả sáu phép kiểm đều xanh.
# Đo trước thì hỏng dừng sớm và thông điệp nói đúng nguyên nhân.
log "đối chiếu nội dung trong candidate với nguồn sẽ được áp..."
# Ba kết cục KHÁC NHAU, ba thông điệp khác nhau — gộp làm một là thứ đã chỉ sai
# hướng ở run 40184923904 (thiếu ảnh nền bị báo thành "không mang cấu hình").
_RC_G1=0
_cong_noi_dung "$_CID_CANDIDATE" || _RC_G1=$?
if [ "$_RC_G1" != 0 ]; then
    _nhat_ky nginx-candidate
    case "$_RC_G1" in
        3) error "ảnh NỀN của nginx/Dockerfile CHƯA CÓ trong image store — cổng nội dung KHÔNG đối chiếu được.
       Đây KHÔNG phải lệch cấu hình. Chuẩn bị đúng ảnh nền theo digest rồi chạy lại:
         bash scripts/nginx-anh-nen.sh chuan-bi
         bash scripts/nginx-apply.sh \"$DOMAIN\"
       Container đang phục vụ CHƯA bị đụng tới." ;;
        2) error "KHÔNG đọc được ảnh nền (lỗi Docker, lý do ở dòng trên) — cổng nội dung không kết luận được.
       Đây KHÔNG phải lệch cấu hình: kiểm Docker rồi chạy lại.
       Container đang phục vụ CHƯA bị đụng tới." ;;
        *) error "candidate KHÔNG mang cấu hình của cây nguồn hiện tại — script này không build.
       Dựng lại ảnh rồi chạy lại:
         docker compose -f docker-compose.yml --env-file \"$_ENV_FILE\" build nginx
         bash scripts/nginx-apply.sh \"$DOMAIN\"
       Container đang phục vụ CHƯA bị đụng tới." ;;
    esac
fi

if ! bash "$SCRIPT_DIR/nginx-verify.sh" "$_CID_CANDIDATE" "$DOMAIN"; then
    _nhat_ky nginx-candidate
    error "cấu hình mới không phục vụ được — KHÔNG thay container đang phục vụ (last-good vẫn chạy)"
fi

# Ghim ảnh và biến môi trường ĐÃ ĐƯỢC CHỨNG MINH — phải đọc TRƯỚC `_don_candidate`,
# vì sau đó container không còn để hỏi.
_ANH_DA_CHUNG_MINH=$(_anh_cua "$_CID_CANDIDATE") \
    || error "không đọc được image id bất biến của candidate — từ chối cutover khi không biết vừa chứng minh cho ảnh nào"
_BIEN_DA_CHUNG_MINH=$(_bien_cua "$_CID_CANDIDATE") \
    || error "không đọc được biến môi trường của candidate — từ chối cutover khi không biết vừa chứng minh cho cấu hình nào"
# Chế độ ảnh ghim hứa ĐÚNG ảnh ấy. G1 chỉ so nội dung cấu hình nên không phân biệt
# được ảnh ghim với một ảnh khác mang cùng cấu hình.
if [ -n "${_GHIM_ID:-}" ] && [ "$_ANH_DA_CHUNG_MINH" != "$_GHIM_ID" ]; then
    error "candidate chạy $_ANH_DA_CHUNG_MINH, KHÔNG phải ảnh ghim $_GHIM_ID: tag qlts-nginx:local bị đổi giữa chừng.
       Container đang phục vụ CHƯA bị đụng tới."
fi

log "candidate đạt ($_ANH_DA_CHUNG_MINH) — chuyển sang container đang phục vụ"
_don_candidate

# --- Nhịp 3: áp vào container thật ------------------------------------------
# `--no-deps` LUÔN LUÔN (gói dọn nhỏ 09-12-2026): thiếu nó Compose đi theo
# `depends_on: backend, frontend` của nginx và RECREATE chúng nếu ảnh / cấu hình
# đã lệch — tức thay container ứng dụng đang chạy chỉ để bật nginx.
# Bản trước bỏ `--no-deps` khi QLTS_NGINX_NO_DEPS=0 (VPS mới, upstream chưa tồn
# tại ⇒ `[emerg] host not found`). Ca ấy nay do Nhịp 0 lo: tới đây upstream đã
# có và đã healthy (`--wait`), và candidate (`--no-deps`) đã nạp được config
# trên chính các upstream ấy. Khoá: `test_nhip3_luon_no_deps`.
#
# `--force-recreate` khi container đang có chạy ảnh KHÁC bản vừa chứng minh: Compose
# mới so NỘI DUNG ảnh (đo với 5.8.1; 5.3.1 thì so ID), nên build lại ra ID mới mà nội
# dung y hệt thì `up -d` giữ container cũ, và G2 bên dưới đỏ oan SAU KHI ứng dụng đã
# thay. Hỏi TRƯỚC rồi ép ngay trong lần `up` duy nhất: `up` thêm lần nữa để sửa là mở
# một khe cho tag hoặc `.env` đổi giữa hai lần. `-a`: setup-ssl.sh đã DỪNG nginx để
# nhường cổng 80. Chưa có container, hoặc không đọc được ảnh của nó, thì không ép: G2 quyết.
_CID_NGINX=$("${_COMPOSE[@]}" --profile production ps -aq nginx | head -1) \
    || error "không hỏi được container nginx đang có — container đang phục vụ CHƯA bị đụng tới"
_EP_DUNG_LAI=()
if _ANH_TRUOC_UP=$(_anh_cua "$_CID_NGINX") && [ "$_ANH_TRUOC_UP" != "$_ANH_DA_CHUNG_MINH" ]; then
    _EP_DUNG_LAI=(--force-recreate)
    log "container nginx đang có chạy ảnh khác ($_ANH_TRUOC_UP) — sẽ dựng lại bằng ảnh đã chứng minh"
fi
# `up` lấy ảnh theo TAG, không theo ID vừa chứng minh ⇒ tag phải còn trỏ đúng ảnh ấy.
# Đặt SÁT lệnh `up`; tag đổi trong lúc chính `up` đang chạy thì G2 bắt.
_ANH_SAP_AP=$(_doc_id_anh qlts-nginx:local) \
    || error "không đọc được qlts-nginx:local ngay trước khi áp — container đang phục vụ CHƯA bị đụng tới"
if [ "$_ANH_SAP_AP" != "$_ANH_DA_CHUNG_MINH" ]; then
    error "tag qlts-nginx:local đã ĐỔI sau khi candidate đạt:
       đã chứng minh : $_ANH_DA_CHUNG_MINH
       tag đang trỏ  : $_ANH_SAP_AP
       Có ai đang build nginx? Container đang phục vụ CHƯA bị đụng tới; chạy lại: bash scripts/nginx-apply.sh \"$DOMAIN\""
fi
if ! "${_COMPOSE[@]}" --profile production up -d --no-deps "${_EP_DUNG_LAI[@]}" nginx; then
    _nhat_ky nginx
    error "không áp được cấu hình nginx"
fi

if ! _cho_healthy nginx 120; then
    _nhat_ky nginx
    error "nginx không healthy sau khi áp cấu hình — KHÔNG tuyên bố deploy thành công"
fi

# Đo lại trên CHÍNH container đang phục vụ. Candidate đã chứng minh cấu hình
# đúng, nhưng nó không chứng minh container THẬT đã nhận cấu hình ấy — đúng
# khoảng trống 12-08 đã rơi vào: đo một thứ rồi kết luận cho một thứ khác.
_CID_NGINX=$("${_COMPOSE[@]}" --profile production ps -q nginx | head -1)
[ -n "$_CID_NGINX" ] || error "không lấy được container id của nginx đang phục vụ"

# --- Cổng ĐỒNG NHẤT (G2) ----------------------------------------------------
# Candidate đã chứng minh cho MỘT bản ảnh cụ thể. Câu hỏi còn lại: container
# đang phục vụ có đang chạy ĐÚNG bản ảnh ấy không?
#
# So bằng `{{.Image}}` (sha256 bất biến), KHÔNG bằng `{{.Config.Image}}`: hai
# service dùng chung tag `qlts-nginx:local`, nên so theo tên:tag là so một
# hằng số với chính nó — luôn khớp, kể cả khi `up -d` không recreate gì và
# container đang phục vụ vẫn giữ bản ảnh của lần deploy trước.
_ANH_DANG_PHUC_VU=$(_anh_cua "$_CID_NGINX") \
    || error "không đọc được image id bất biến của nginx đang phục vụ — KHÔNG tuyên bố deploy thành công"
if [ "$_ANH_DANG_PHUC_VU" != "$_ANH_DA_CHUNG_MINH" ]; then
    _nhat_ky nginx
    error "nginx đang phục vụ BẢN ẢNH KHÁC với bản đã được chứng minh:
       đã chứng minh : $_ANH_DA_CHUNG_MINH
       đang phục vụ  : $_ANH_DANG_PHUC_VU
       Tag 'qlts-nginx:local' đổi ngay trong lúc \`up\`, hay Compose vẫn giữ container cũ? Đừng tuyên bố cấu hình mới đã được áp."
fi

# Cùng ảnh chưa phải cùng CẤU HÌNH: `up` đọc lại $_ENV_FILE lúc nó chạy. Biến chỉ đến
# từ tệp ấy mà đổi sau khi candidate đạt thì container thật mang giá trị CHƯA ai đo —
# vd cần gạt đóng băng tuyển sinh, thứ mà `nginx-verify.sh` không thử nên vẫn xanh.
_BIEN_DANG_PHUC_VU=$(_bien_cua "$_CID_NGINX") \
    || error "không đọc được biến môi trường của nginx đang phục vụ — KHÔNG tuyên bố deploy thành công"
if [ "$_BIEN_DANG_PHUC_VU" != "$_BIEN_DA_CHUNG_MINH" ]; then
    error "nginx đang phục vụ với BIẾN MÔI TRƯỜNG khác bản đã được chứng minh: $(_ten_bien_lech "$_BIEN_DA_CHUNG_MINH" "$_BIEN_DANG_PHUC_VU")
       $_ENV_FILE đổi giữa chừng? Xem lại tệp ấy rồi chạy lại: bash scripts/nginx-apply.sh \"$DOMAIN\""
fi

if ! bash "$SCRIPT_DIR/nginx-verify.sh" "$_CID_NGINX" "$DOMAIN"; then
    _nhat_ky nginx
    error "nginx đang chạy nhưng KHÔNG phục vụ đúng — xem log phía trên"
fi
log "nginx healthy, chạy đúng ảnh đã chứng minh ($_ANH_DANG_PHUC_VU) với đúng biến môi trường đã chứng minh, và đã được đo bằng request thật — cấu hình mới đã được áp"
# Đặt SAU phép đo cuối cùng: trap EXIT đọc cờ này để KHÔNG trả tag local khi đã
# thành công (xem `_khoi_phuc_tag_local`).
_GHIM_DA_AP=1
