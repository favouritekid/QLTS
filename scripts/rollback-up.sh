#!/usr/bin/env bash
# =============================================================================
# rollback-up.sh — MỘT nguồn danh sách dịch vụ SẼ chạy khi lùi + cổng G4 hợp đồng menu
# (lượt L1b, kế hoạch bản 3 §2.4; owner R147: Q-L1b-7 CẤM lùi lẻ, Q-L2-11 ĐỒNG Ý)
# =============================================================================
#
#   QLTS_ROLLBACK_TAG=<tag> bash scripts/rollback-up.sh plan            # RUNBOOK §8.1 Step 2b — TRƯỚC pg_restore
#   QLTS_ROLLBACK_TAG=<tag> bash scripts/rollback-up.sh apply           # Step 4
#   QLTS_ROLLBACK_TAG=<tag> bash scripts/rollback-up.sh apply --no-deps # Step 5 / Step 7
#
# KHÔNG nhận tên dịch vụ ở bất kỳ lệnh nào. Danh sách = các hàng của CHÍNH bản kê tài sản
# `rollback_manifest_<TAG>.txt` (cùng tệp `rollback-preflight.sh` đọc) TRỪ nginx (nginx đi
# `nginx-apply.sh`), và phải BẰNG đúng {backend, celery-worker, celery-beat, frontend} — lùi
# lẻ bị CẤM (owner R147), không có cờ nào mở nó.
#
# plan:  kiểm ảnh `qlts-<s>:<TAG>` có trên máy và ĐÚNG ID bản kê; G4 (ảnh giao diện SAU lùi
#        có chạy được với ảnh backend SAU lùi — đọc tệp trong ảnh bằng `docker run --rm
#        --network none --entrypoint cat`, không chạy mã ứng dụng; luật ở
#        `scripts/nav_contract_gate.py`); ĐẠT ⇒ ghi tệp kế hoạch `rollback_plan_<TAG>.txt` +
#        `.sha256`. Tệp đã có ⇒ ĐỎ (không ghi đè). Đỏ ⇒ KHÔNG có tệp kế hoạch.
# apply: tệp kế hoạch có + sha khớp + tag khớp; chạy LẠI phép kiểm ảnh + G4 trên ĐÚNG danh
#        sách trong tệp; `up` đúng danh sách ấy với CẢ HAI `-f`; ĐO ảnh của container sau
#        `up` (rc 0 không đủ — CLAUDE.md §2). Tệp kế hoạch BẤT BIẾN: `apply` chỉ GHI NỐI vào
#        nhật ký riêng `rollback_apply_<TAG>.log` (Codex lượt 4 K1) — chạy `apply` nhiều lần
#        trên cùng một kế hoạch là hợp lệ (Step 4, Step 5, Step 7).
#
# Cờ CHO PHÉP duy nhất: QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED=true — chỉ có nghĩa
# khi ảnh giao diện SAU lùi không có `nav-contract.json` VÀ bản kê nguồn trong ảnh không đọc
# được (Q-L2-11). Chỉ nhận từ MÔI TRƯỜNG CỦA LỆNH: tên cờ xuất hiện trong `.env.production`
# / `.env` ⇒ ĐỎ ngay từ đầu (RUNBOOK `source .env.production` vào shell người trực — cờ để
# trong tệp sẽ thành "bật thường trực"). Dùng cờ ⇒ in stderr + ghi tệp kế hoạch / nhật ký.
# =============================================================================
set -euo pipefail

export MSYS_NO_PATHCONV=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"

log() { printf '[ROLLBACK-UP] %s\n' "$1"; }
die() { printf '[ROLLBACK-UP][ĐỎ] %s\n' "$1" >&2; exit 1; }

CO_CHO_PHEP="QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED"
DICH_VU_PHAI_CO="backend celery-worker celery-beat frontend"

# --- 0. Đối số: KHÔNG nhận tên dịch vụ ------------------------------------
[ "$#" -ge 1 ] || die "cách dùng: rollback-up.sh plan | apply [--no-deps]"
LENH="$1"
shift
NO_DEPS=""
case "$LENH" in
    plan)
        [ "$#" -eq 0 ] || die "plan KHÔNG nhận đối số (không nhận tên dịch vụ — danh sách đọc từ bản kê tài sản): $*"
        ;;
    apply)
        if [ "$#" -eq 1 ] && [ "$1" = "--no-deps" ]; then
            NO_DEPS="--no-deps"
        elif [ "$#" -ne 0 ]; then
            die "apply chỉ nhận --no-deps (không nhận tên dịch vụ — danh sách đọc từ tệp kế hoạch): $*"
        fi
        ;;
    *)
        die "lệnh lạ '$LENH' — chỉ có plan | apply [--no-deps]"
        ;;
esac

# --- 0b. Cờ chỉ từ môi trường lệnh: tên cờ trong tệp env ⇒ ĐỎ --------------
for _tep in .env.production .env; do
    [ -e "$_tep" ] || continue
    _rc=0
    grep -q -- "$CO_CHO_PHEP" "$_tep" || _rc=$?
    case "$_rc" in
        0) die "tên cờ $CO_CHO_PHEP có trong $_tep — cờ CHO PHÉP chỉ được đặt trên CHÍNH dòng lệnh của lượt này, không trong tệp env. Gỡ khỏi $_tep rồi chạy lại." ;;
        1) : ;;
        *) die "không đọc được $_tep để kiểm tên cờ (grep rc=$_rc) — DỪNG." ;;
    esac
done
CO_GIA_TRI="${QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED:-}"

# --- 1. Tag, bản kê, tệp kế hoạch -----------------------------------------
TAG="${QLTS_ROLLBACK_TAG:-}"
[ -n "$TAG" ] || die "đặt QLTS_ROLLBACK_TAG = tag đã ghi ở RUNBOOK §5.4"
case "$TAG" in
    *[!A-Za-z0-9._-]*) die "QLTS_ROLLBACK_TAG chứa ký tự lạ: '$TAG'" ;;
esac
MANIFEST="${QLTS_ROLLBACK_MANIFEST:-rollback_manifest_${TAG}.txt}"
KE_HOACH="rollback_plan_${TAG}.txt"
KE_HOACH_SHA="${KE_HOACH}.sha256"
NHAT_KY="rollback_apply_${TAG}.log"

if command -v python3 >/dev/null 2>&1; then PY=python3; else die "thiếu python3 trên máy chủ — không chạy được G4"; fi

_TMP="$(mktemp -d)"
trap 'rm -rf -- "$_TMP"' EXIT

_bo_tab() { printf '%s' "$1" | tr '\t\r\n' '   '; }

# Hàng dịch vụ của bản kê (trừ nginx) — phải BẰNG đúng bốn dịch vụ ứng dụng. Gán thẳng mảng
# toàn cục DS trong shell chính (KHÔNG `mapfile < <(…)`: `die` trong tiến trình con không dừng
# script ⇒ danh sách rỗng lọt qua — fail-open).
_lay_danh_sach_tu_ban_ke() {
    [ -f "$MANIFEST" ] || die "thiếu bản kê tài sản $MANIFEST"
    local ds sx mong
    ds=$(awk -F'\t' '/^#/{next} NF==0{next} $1!="nginx"{print $1}' "$MANIFEST") || die "không đọc được $MANIFEST"
    sx=$(printf '%s\n' $ds | LC_ALL=C sort)
    mong=$(printf '%s\n' $DICH_VU_PHAI_CO | LC_ALL=C sort)
    [ "$sx" = "$mong" ] || die "bản kê $MANIFEST không có ĐÚNG bốn dịch vụ ứng dụng {${DICH_VU_PHAI_CO// /, }} (thấy: $(printf '%s ' $ds)). Lùi lẻ bị CẤM (owner R147) — DỪNG, chưa chạm CSDL."
    read -r -a DS <<< "$DICH_VU_PHAI_CO"
}

# ID ảnh ghi trong bản kê (cột 3), kèm kiểm tham chiếu (cột 4) = qlts-<s>:<TAG>.
_id_ban_ke() {
    local s="$1" id ref
    id=$(awk -F'\t' -v s="$s" '$1==s {print $3}' "$MANIFEST" | head -1)
    ref=$(awk -F'\t' -v s="$s" '$1==s {print $4}' "$MANIFEST" | head -1)
    [ -n "$id" ] || die "bản kê không ghi image ID cho '$s'"
    [ "$ref" = "qlts-${s}:${TAG}" ] || die "bản kê ghi reference '$ref' cho '$s', khác qlts-${s}:${TAG}"
    printf '%s\n' "$id"
}

# Ảnh qlts-<s>:<TAG> có trên máy và ĐÚNG ID mong đợi.
_kiem_anh() {
    local s="$1" id_mong="$2" id_that
    id_that=$(docker image inspect -f '{{.Id}}' "qlts-${s}:${TAG}" </dev/null) \
        || die "ảnh qlts-${s}:${TAG} KHÔNG có trên máy (hoặc docker lỗi) — DỪNG."
    [ "$id_that" = "$id_mong" ] \
        || die "qlts-${s}:${TAG} trỏ ảnh $id_that, KHÁC ảnh đã chốt $id_mong (tag trôi) — DỪNG."
}

# Đọc một tệp trong ảnh: 0 = có (nội dung ở $3), 3 = VẮNG; lỗi khác ⇒ ĐỎ.
_doc_tep_anh() {
    local anh="$1" duong="$2" ra="$3" loi="$_TMP/loi" rc=0
    docker run --rm --pull never --network none --entrypoint cat "$anh" "$duong" >"$ra" 2>"$loi" </dev/null || rc=$?
    if [ "$rc" -eq 0 ]; then
        return 0
    fi
    if [ "$rc" -eq 1 ] && grep -q "No such file or directory" "$loi"; then
        return 3
    fi
    die "không đọc được $duong trong ảnh $anh (docker run rc=$rc) — G4 ĐỎ."
}

# G4 trên ảnh backend / frontend SAU lùi. Ghi kết quả vào $_TMP/g4.out; ĐỎ ⇒ die.
_g4() {
    local id_be="$1" id_fe="$2" rc=0
    local doi=()
    if _doc_tep_anh "$id_fe" /app/nav-contract.json "$_TMP/fe.json"; then doi+=(--frontend-contract "$_TMP/fe.json"); else doi+=(--frontend-contract-absent); fi
    if _doc_tep_anh "$id_fe" /app/.qlts-source-manifest.json "$_TMP/mf.json"; then doi+=(--manifest "$_TMP/mf.json"); else doi+=(--manifest-absent); fi
    if _doc_tep_anh "$id_be" /app/app/core/navigation_contract.py "$_TMP/be.py"; then doi+=(--backend-contract "$_TMP/be.py"); else doi+=(--backend-contract-absent); fi
    if [ "$CO_GIA_TRI" = "true" ]; then doi+=(--cho-phep-ban-ke-khong-doc-duoc); fi
    "$PY" -I "$SCRIPT_DIR/nav_contract_gate.py" g4 "${doi[@]}" >"$_TMP/g4.out" </dev/null || rc=$?
    sed 's/^/[ROLLBACK-UP]   /' "$_TMP/g4.out"
    if [ "$rc" -ne 0 ] || ! grep -qx 'G4=DAT' "$_TMP/g4.out"; then
        die "G4 ĐỎ — ảnh giao diện $id_fe KHÔNG chạy được với ảnh backend $id_be (hợp đồng menu). DỪNG, chưa chạm gì."
    fi
    if grep -qx 'G4_GHI_CHU=CO_CHO_PHEP' "$_TMP/g4.out"; then
        printf '[ROLLBACK-UP][CỜ] %s=true đã được dùng: ảnh giao diện %s không có nav-contract.json và bản kê nguồn không đọc được — G4 cho qua theo cờ.\n' \
            "$CO_CHO_PHEP" "$id_fe" >&2
    fi
}

if [ "$LENH" = "plan" ]; then
    log "plan — tag $TAG, bản kê $MANIFEST"
    [ ! -e "$KE_HOACH" ] && [ ! -e "$KE_HOACH_SHA" ] \
        || die "$KE_HOACH (hoặc .sha256) ĐÃ CÓ — không ghi đè. Muốn lập lại thì người trực xoá tay có chủ ý."
    DS=()
    _lay_danh_sach_tu_ban_ke
    [ "${#DS[@]}" -eq 4 ] || die "danh sách dịch vụ rỗng / sai — DỪNG."
    declare -A ID=()
    for s in "${DS[@]}"; do
        _v=$(_id_ban_ke "$s") || exit 1
        ID[$s]=$_v
        _kiem_anh "$s" "${ID[$s]}"
        log "  ✓ qlts-${s}:${TAG} = ${ID[$s]}"
    done
    _g4 "${ID[backend]}" "${ID[frontend]}"
    BAN_KE_SHA=$(sha256sum "$MANIFEST" | awk '{print $1}')
    _tmp_kh=$(mktemp "./.rollback_plan.XXXXXXXXXX")
    {
        printf '# rollback-plan-version\t1\n'
        printf '# tag\t%s\n' "$TAG"
        printf '# manifest\t%s\n' "$(_bo_tab "$MANIFEST")"
        printf '# manifest-sha256\t%s\n' "$BAN_KE_SHA"
        printf '# created\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        for s in "${DS[@]}"; do printf 'service\t%s\t%s\n' "$s" "${ID[$s]}"; done
        while IFS= read -r _d; do printf '# g4\t%s\n' "$(_bo_tab "$_d")"; done < "$_TMP/g4.out"
        if grep -qx 'G4_GHI_CHU=CO_CHO_PHEP' "$_TMP/g4.out"; then
            printf '# co-cho-phep\t%s=true\n' "$CO_CHO_PHEP"
        fi
    } > "$_tmp_kh"
    mv -n -- "$_tmp_kh" "$KE_HOACH" || true
    if [ -e "$_tmp_kh" ]; then rm -f -- "$_tmp_kh"; die "$KE_HOACH xuất hiện giữa chừng — không ghi đè."; fi
    sha256sum "$KE_HOACH" | awk '{print $1}' > "$KE_HOACH_SHA"
    log "ĐẠT — kế hoạch lùi: $KE_HOACH (sha256 $(cat "$KE_HOACH_SHA")). Từ đây mới được chạm CSDL."
    exit 0
fi

# ============================== apply =====================================
[ -f "$KE_HOACH" ] || die "thiếu tệp kế hoạch $KE_HOACH — chạy 'rollback-up.sh plan' TRƯỚC pg_restore."
[ -f "$KE_HOACH_SHA" ] || die "thiếu $KE_HOACH_SHA — kế hoạch không niêm phong, không tin."
SHA_THAT=$(sha256sum "$KE_HOACH" | awk '{print $1}')
[ "$SHA_THAT" = "$(head -1 "$KE_HOACH_SHA" | awk '{print $1}')" ] \
    || die "$KE_HOACH đã bị sửa sau khi lập (sha256 lệch) — DỪNG."
[ "$(awk -F'\t' '$1=="# tag"{print $2}' "$KE_HOACH")" = "$TAG" ] \
    || die "$KE_HOACH lập cho tag khác QLTS_ROLLBACK_TAG=$TAG — DỪNG."
[ "$(awk -F'\t' '$1=="# manifest-sha256"{print $2}' "$KE_HOACH")" = "$(sha256sum "$MANIFEST" | awk '{print $1}')" ] \
    || die "bản kê $MANIFEST đã đổi sau khi lập kế hoạch — DỪNG."

_ds=$(awk -F'\t' '$1=="service"{print $2}' "$KE_HOACH") || die "không đọc được $KE_HOACH"
read -r -a DS <<< "$(printf '%s ' $_ds)"
[ "${#DS[@]}" -eq 4 ] || die "$KE_HOACH không có ĐÚNG bốn dịch vụ ứng dụng — DỪNG."
[ "$(printf '%s\n' "${DS[@]}" | LC_ALL=C sort)" = "$(printf '%s\n' $DICH_VU_PHAI_CO | LC_ALL=C sort)" ] \
    || die "$KE_HOACH không có ĐÚNG bốn dịch vụ ứng dụng — DỪNG."
declare -A ID=()
for s in "${DS[@]}"; do
    ID[$s]=$(awk -F'\t' -v s="$s" '$1=="service" && $2==s {print $3}' "$KE_HOACH" | head -1)
    _kiem_anh "$s" "${ID[$s]}"
done
_g4 "${ID[backend]}" "${ID[frontend]}"

{
    printf 'apply\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${NO_DEPS:-(day-du)}"
    while IFS= read -r _d; do printf 'g4\t%s\n' "$(_bo_tab "$_d")"; done < "$_TMP/g4.out"
    if grep -qx 'G4_GHI_CHU=CO_CHO_PHEP' "$_TMP/g4.out"; then printf 'co-cho-phep\t%s=true\n' "$CO_CHO_PHEP"; fi
} >> "$NHAT_KY"

log "up ${NO_DEPS:+$NO_DEPS }${DS[*]} (ảnh tag $TAG)"
docker compose -f docker-compose.yml -f docker-compose.rollback.yml \
    --env-file .env.production --profile production \
    up -d --wait $NO_DEPS "${DS[@]}" </dev/null \
    || { printf 'ket-qua\tDO\tup-rc\n' >> "$NHAT_KY"; die "lệnh up của compose THẤT BẠI — xem log phía trên."; }

# --- ĐO: container của từng dịch vụ chạy ĐÚNG ảnh đã chốt -----------------
for s in "${DS[@]}"; do
    CID=$(docker compose -f docker-compose.yml -f docker-compose.rollback.yml \
        --env-file .env.production --profile production ps -q "$s" </dev/null) \
        || die "không liệt kê được container '$s' sau up"
    CID="${CID//[[:space:]]/}"
    [ -n "$CID" ] || { printf 'ket-qua\tDO\t%s-khong-container\n' "$s" >> "$NHAT_KY"; die "sau up không có container đang chạy cho '$s'."; }
    ANH=$(docker inspect -f '{{.Image}}' "$CID" </dev/null) || die "không đọc được ảnh của container '$s' ($CID)"
    [ "$ANH" = "${ID[$s]}" ] || true || {
        printf 'ket-qua\tDO\t%s-anh-lech\n' "$s" >> "$NHAT_KY"
        die "container '$s' chạy ảnh $ANH, KHÁC ảnh lùi ${ID[$s]} — up trả 0 nhưng KHÔNG lùi. DỪNG."
    }
    log "  ✓ $s chạy ${ID[$s]}"
done
printf 'ket-qua\tDAT\n' >> "$NHAT_KY"
log "ĐẠT — bốn dịch vụ chạy ảnh tag $TAG. Nhật ký: $NHAT_KY"
