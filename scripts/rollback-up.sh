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
# MARKER `last-deploy.marker` SAU LÙI (gói dọn nhỏ lượt 3, owner 09-12-2026 "Việc lùi ghi lại
# sổ"): sau khi ĐO xong bốn container chạy đúng ảnh lùi, `apply` ghi lại marker của deploy.sh
# Step 8c để mọi công cụ đọc nó (deploy.sh Step 3b, setup-ssl.sh Step 0a-1) thấy ĐÚNG mã đang
# chạy — trước đây marker vẫn ghi SHA bản MỚI trong khi container đã chạy ảnh CŨ.
#   - SHA = `# git-rev` của CHÍNH bản kê (40 hex; deploy.sh Step 3b ghi nó từ marker đã đối
#     chiếu image ID với container đang chạy; rollback-preflight kiểm 40 hex + commit có thật).
#     Tên tag `pre-<mới>-from-<cũ>-…` chỉ có 8 ký tự — KHÔNG dùng.
#   - Định dạng + cách ghi: CÙNG Step 8c — sáu hàm `_ra_*` chép NGUYÊN VĂN từ deploy.sh (danh
#     sách dịch vụ dẫn xuất từ model Compose, cổng $OPS, kiểm tệp tạm, kiểm schema, đối chiếu
#     container) + các dòng `printf` của Step 8c; tạm + checkpoint + `mv -T` nguyên tử.
#     `test_rollback_asset_contract.py` (DN3) khoá hai bản bằng nhau.
#   - Chỉ ghi khi MỌI dịch vụ trong danh sách dẫn xuất (kể cả nginx) đang chạy ĐÚNG ảnh mà bản
#     kê ghi cho SHA ấy. nginx lùi RIÊNG (RUNBOOK §8.1 Step 5b) nên ở Step 4 / Step 5 nó còn ảnh
#     bản lỗi ⇒ marker CHƯA ghi được: marker cũ bị đổi tên `.stale-<UTC>-<pid>` (mọi công cụ
#     đọc marker sẽ DỪNG), mã thoát 0 (việc lùi đạt), cảnh báo rõ; lần `apply` ở Step 7 (sau
#     5b) mới ghi. Bản kê v1 (làm tay §5.4 kiểu cũ, KHÔNG có hàng nginx) ⇒ không lần `apply` nào
#     ghi được (kể cả Step 7) — cảnh báo riêng, người vận hành báo owner khi xong §8.1.
#     Sửa Codex K4(a) (gói dọn nhỏ): ba ca "dịch vụ vắng trong bản kê / không có container đang
#     chạy / ảnh đang chạy khác bản kê" được xét TRƯỚC khi chạm thư mục marker và dựng tệp tạm
#     (`_lech_truoc_ghi`), nên chúng LUÔN đi nhánh trên (thoát 0) — trước đây nginx không chạy ở
#     Step 4 thì vòng ghi dòng dịch vụ báo lỗi, `|| exit 1` của RUNBOOK cắt §8.1 trước Step 5b.
#   - Fail-closed: từ lúc gọi `up` trở đi, MỌI lối thoát chưa ghi xong marker (up/đo đỏ, không
#     xác định được SHA, ghi marker lỗi) ⇒ marker cũ bị đổi tên `.stale-…` + mã thoát ≠ 0.
#     Không vô hiệu được ⇒ in lệnh đổi tên tay.
#   - Sửa Codex K4(b): lỗi THẬT của phần marker SAU dòng "ĐẠT — bốn dịch vụ…" vẫn thoát ≠ 0, nhưng
#     in thêm khối `[LÙI ĐẠT — CHỈ MARKER HỎNG]`: container ĐÃ lùi đúng, chỉ marker hỏng, và việc
#     tiếp theo (RUNBOOK §8.1, mục "Gặp dòng LÙI ĐẠT — CHỈ MARKER HỎNG" ở Step 4).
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
# Trạng thái marker (khai TRƯỚC trap: `set -u`). `_CAN_VO_HIEU_MARKER=1` từ ngay trước `up` tới
# khi marker mới đã công bố + hậu kiểm, hoặc marker cũ đã được vô hiệu có chủ đích.
_CAN_VO_HIEU_MARKER=0
_RA_MK_TMP=""
# `_LUI_DA_DAT=1` chỉ từ dòng "ĐẠT — bốn dịch vụ…" (sau vòng ĐO); `_VO_HIEU_HONG=1` khi
# `_vo_hieu_marker_cu` KHÔNG đưa được marker cũ ra khỏi đường đọc (Codex K4(b)).
_LUI_DA_DAT=0
_VO_HIEU_HONG=0
_ket_thuc() {
    local rc=$?
    if [ "${_CAN_VO_HIEU_MARKER:-0}" = "1" ]; then
        _vo_hieu_marker_cu "rollback-up thoát (rc=$rc) khi CHƯA ghi xong marker cho container hiện tại" || true
        # Tới đây mà cờ còn bật nghĩa là marker CHƯA được ghi cũng CHƯA được quyết định ⇒ không bao giờ thoát 0.
        [ "$rc" -ne 0 ] || rc=1
    fi
    if [ "$rc" -ne 0 ] && [ "${_LUI_DA_DAT:-0}" = "1" ]; then
        _bao_lui_dat_marker_hong "$rc" || true
    fi
    if [ -n "${_RA_MK_TMP:-}" ] && [ -f "$_RA_MK_TMP" ] && [ ! -L "$_RA_MK_TMP" ]; then
        rm -f -- "$_RA_MK_TMP"
    fi
    rm -rf -- "$_TMP"
    exit "$rc"
}
trap _ket_thuc EXIT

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

# =============================================================================
# MARKER sau lùi — CÙNG định dạng + cách ghi với deploy.sh Step 8c (lý do ở đầu tệp)
# =============================================================================
# Đường marker: ĐÚNG dòng của deploy.sh Step 3b / Step 8c và setup-ssl.sh Step 0a-1.
_RA_OPS="${QLTS_ROLLBACK_OPS_DIR:-/opt/qlts-ops/rollback}"
_RA_MARKER="$_RA_OPS/last-deploy.marker"
# Như deploy.sh: xoá giá trị kế thừa — `_ra_bao_dam_dich_vu` bỏ qua phép dẫn xuất khi biến này đã
# có giá trị, nên một `export _RA_DICH_VU=…` từ ngoài sẽ là đường tắt không khai báo.
_RA_DICH_VU=""
# Liệt kê container (`ps -q`) mang CẢ HAI `-f` như mọi lệnh compose khác của script này. Phép
# DẪN XUẤT danh sách dịch vụ thì KHÔNG dùng biến này: hàm chép từ deploy.sh tự gọi `config` chỉ
# với docker-compose.yml — tệp rollback (`build: !reset null`) sẽ xoá `build` và làm rơi dịch vụ.
_RA_COMPOSE="docker compose -f docker-compose.yml -f docker-compose.rollback.yml --env-file .env.production --profile production"
# Cùng biến + mặc định với deploy.sh; khoảng 1..120 kiểm ở đầu `apply`, TRƯỚC `up`.
_DCG_HAN_LENH="${QLTS_HAN_LENH_DOCKER:-10}"
_RA_SHA_MOI=""
_RA_REASON_GIATRI=""

# Ba hàm nền mà phần chép từ deploy.sh gọi. `error` đi qua `die` ⇒ mọi lối thoát của phần marker
# đi qua trap EXIT `_ket_thuc` (vô hiệu marker cũ khi cần).
error() { die "$1"; }
warn() { printf '[ROLLBACK-UP][CẢNH BÁO] %s\n' "$1" >&2; }
# = `_dcg_dk` của deploy.sh khi KHÔNG ở trong trap (không có ngân sách trap ⇒ hạn = $_DCG_HAN_LENH).
_dcg_dk() { timeout -k 2 "$_DCG_HAN_LENH" docker "$@"; }

# ---- SÁU HÀM CHÉP NGUYÊN VĂN từ scripts/deploy.sh — đổi một bên là ĐỎ ----------------------
# test_rollback_asset_contract.py::test_dn3_ham_marker_trung_tung_byte_voi_deploy. Sửa ở
# deploy.sh trước, rồi chép lại đúng từng byte vào đây.
_ra_dan_xuat_dich_vu() {
    local _json _py
    _py=$(command -v python3 || command -v python) || return 11
    # Vòng 7c: có hạn (đọc cấu hình, giết an toàn — Step 3b, trước build).
    _json=$(timeout -k 2 "$_DCG_HAN_LENH" docker compose -f docker-compose.yml --profile production config --no-interpolate --no-env-resolution --format json) || return 12
    printf %s "$_json" | "$_py" -c '
import json,sys
try:
    goc=json.load(sys.stdin) or {}
except Exception as e:
    print("khong doc duoc JSON model Compose: %r" % (e,), file=sys.stderr)
    sys.exit(5)
sv=goc.get("services") or {}
theo_anh={}
for ten,c in sv.items():
    b=c.get("build")
    if not b: continue
    anh=c.get("image") or ten
    ky=json.dumps(b,sort_keys=True)
    # `--no-interpolate` giu ${VAR} nguyen van. Placeholder trong TEN ANH nghia
    # la ta KHONG biet anh that su la gi — ghim theo chuoi do la ghim mot cai ten
    # khong ton tai. Fail-closed.
    #
    # KHONG cam placeholder trong `build`: build args HOP LE mang ${VAR}
    # (frontend co NEXT_PUBLIC_* dang do). Chung khong doi anh NAO bi ghi de; va
    # phep so ky ben duoi la so CHUOI, nen hai service dung chung mot bo args se
    # van khop nhau nguyen van.
    if "${" in anh:
        print("service %s co placeholder trong TEN ANH: %s" % (ten,anh), file=sys.stderr)
        sys.exit(6)
    theo_anh.setdefault(anh,{}).setdefault(ky,[]).append((ten, c.get("profiles") or []))
ra=[]
for anh,nhom in theo_anh.items():
    # Gom theo TEN ANH khong du: hai build KHAC NHAU cung ghi mot tag thi ghim
    # mot dai dien se che mat build con lai, va anh duoc ghim co the la anh cua
    # build kia. Cung anh ma khac cau hinh build ⇒ DUNG.
    if len(nhom)!=1:
        print("anh %s co %d cau hinh build KHAC NHAU" % (anh,len(nhom)), file=sys.stderr)
        sys.exit(4)
    ds=list(nhom.values())[0]
    dd=[t for t,p in ds if not p or "production" in p]
    if len(dd)!=1:
        print("anh %s co %d dai dien production" % (anh,len(dd)), file=sys.stderr)
        sys.exit(2)
    ra.append(dd[0])
if not ra:
    print("0 service co build", file=sys.stderr)
    sys.exit(3)
print(" ".join(sorted(ra)))
' || return 13
}

_ra_bao_dam_dich_vu() {
    if [ -z "${_RA_DICH_VU:-}" ]; then
        if ! _RA_DICH_VU=$(_ra_dan_xuat_dich_vu); then
            error "khong dan xuat duoc danh sach service tu model Compose.
       Thieu python3/python, hoac 'docker compose config' that bai.
       DUNG — chep tay danh sach la dung loi da de lot nginx."
        fi
    fi
    [ -n "$_RA_DICH_VU" ] || error "danh sach service ghim RONG — fail-closed."
    _RA_SO_DICH_VU=$(printf %s "$_RA_DICH_VU" | wc -w)
    [ "$_RA_SO_DICH_VU" -ge 4 ] || error "chi dan xuat duoc $_RA_SO_DICH_VU service (toi thieu 4) — model Compose bat thuong."
}

_ra_cong_ops() {
    local _n="$1" _q
    [ "$(id -u)" = "0" ] || error "[$_n] không phải root (uid=$(id -u)) — dừng trước mọi lần ghi."
    if [ -L "$_RA_OPS" ]; then
        error "[$_n] $_RA_OPS là SYMLINK — từ chối.
       Một dangling symlink còn lọt qua \`[ -e ]\`, nên phép kiểm phải là \`-L\`."
    fi
    [ -e "$_RA_OPS" ] || error "[$_n] $_RA_OPS KHÔNG tồn tại.
       Thư mục tài sản rollback phải được tạo và cấp quyền TRƯỚC bằng một thao
       tác có phê duyệt riêng."
    [ -d "$_RA_OPS" ] || error "[$_n] $_RA_OPS không phải thư mục."
    _q=$(stat -c '%a %U:%G' "$_RA_OPS") || error "[$_n] không đọc được quyền $_RA_OPS"
    [ "$_q" = "700 root:root" ] || error "[$_n] $_RA_OPS sai quyền/chủ sở hữu: $_q (cần 700 root:root)."
}

_ra_kiem_tmp() {
    local _t="$1" _thumuc="$2" _mau="$3" _n="$4" _q
    [ -n "$_t" ] || error "[$_n] mktemp trả chuỗi RỖNG."
    [ "$(dirname -- "$_t")" = "$_thumuc" ] || error "[$_n] tệp tạm nằm NGOÀI $_thumuc: $_t"
    case "$(basename -- "$_t")" in
        $_mau) : ;;
        *) error "[$_n] tệp tạm sai tên: $(basename -- "$_t") (cần $_mau)" ;;
    esac
    [ -L "$_t" ] && error "[$_n] tệp tạm là SYMLINK — từ chối."
    [ -f "$_t" ] || error "[$_n] tệp tạm không phải regular file."
    _q=$(stat -c '%a %U:%G %s %h' "$_t") || error "[$_n] không đọc được thuộc tính tệp tạm"
    [ "$_q" = "600 root:root 0 1" ]         || error "[$_n] tệp tạm sai quyền/kích thước/link: $_q (cần '600 root:root 0 1')"
}

_ra_kiem_schema_marker() {
    local _f="$1" _n _v _sha _la _s _i _hex _c _can
    _n=$(grep -c "^# marker-version$(printf '	')" "$_f" || true)
    [ "$_n" -eq 1 ] || error "marker mới: có $_n dòng '# marker-version' (cần 1)."
    _v=$(awk -F"$(printf '	')" '$1=="# marker-version"{print $2}' "$_f")
    # Marker MỚI luôn là v2 (nó ghi đủ mọi image runtime bị build ghi đè, kể cả
    # nginx). Đọc thì chấp nhận cả v1 lẫn v2; GHI thì chỉ v2 — nên phép kiểm này
    # đòi đúng '2'. Nếu nó còn đòi '1' thì deploy đổ ở bước niêm phong, sau khi
    # mọi thứ khác đã xong.
    [ "$_v" = "2" ] || error "marker mới: marker-version='$_v' (cần '2')."
    _n=$(grep -c "^# deployed-sha$(printf '	')" "$_f" || true)
    [ "$_n" -eq 1 ] || error "marker mới: có $_n dòng '# deployed-sha' (cần 1)."
    _sha=$(awk -F"$(printf '	')" '$1=="# deployed-sha"{print $2}' "$_f")
    case "$_sha" in *[!0-9a-f]*) error "marker mới: deployed-sha có ký tự không phải hex thường." ;; esac
    [ "${#_sha}" -eq 40 ] || error "marker mới: deployed-sha dài ${#_sha} (cần 40)."
    # Đủ 40 hex CHƯA đủ: một SHA hợp lệ nhưng KHÁC HEAD vẫn qua mọi phép kiểm
    # hình dạng, rồi lượt sau ghim ảnh cũ theo một revision không đúng.
    [ "$_sha" = "$_RA_SHA_MOI" ]         || error "marker mới: deployed-sha='$_sha' KHÁC HEAD đang deploy ($_RA_SHA_MOI)."
    _n=$(grep -c "^# deployed-at$(printf '	')" "$_f" || true)
    [ "$_n" -eq 1 ] || error "marker mới: có $_n dòng '# deployed-at' (cần 1)."
    _n=$(( $(grep -c "^# asset-tag$(printf '	')" "$_f" || true) + $(grep -c "^# asset-skipped$(printf '	')" "$_f" || true) ))
    [ "$_n" -eq 1 ] || error "marker mới: có $_n dòng asset-tag/asset-skipped (cần đúng 1)."
    _la=$(awk -F"$(printf '	')" -v ds="$_RA_DICH_VU" '
        /^#/ {next} NF==0 {next}
        { ok=0; n=split(ds,a," "); for(i=1;i<=n;i++) if($1==a[i]) ok=1
          if(!ok) print $1 }' "$_f")
    [ -z "$_la" ] || error "marker mới: có dòng service LẠ: $(printf '%s' "$_la" | tr '
' ' ')"
    for _s in $_RA_DICH_VU; do
        _n=$(grep -c "^${_s}$(printf '	')" "$_f" || true)
        [ "$_n" -eq 1 ] || error "marker mới: service '$_s' xuất hiện $_n lần (cần 1)."
        _c=$(awk -F"$(printf '	')" -v s="$_s" '$1==s{print NF}' "$_f")
        [ "$_c" -eq 3 ] || error "marker mới: hàng '$_s' có $_c cột (cần 3)."
        _i=$(awk -F"$(printf '	')" -v s="$_s" '$1==s{print $2}' "$_f")
        case "$_i" in sha256:*) : ;; *) error "marker mới: image ID của '$_s' thiếu tiền tố sha256:" ;; esac
        _hex=${_i#sha256:}
        case "$_hex" in *[!0-9a-f]*) error "marker mới: image ID của '$_s' có ký tự lạ." ;; esac
        [ "${#_hex}" -eq 64 ] || error "marker mới: image ID của '$_s' dài ${#_hex} hex (cần 64)."
        _c=$(awk -F"$(printf '	')" -v s="$_s" '$1==s{print $3}' "$_f")
        [ -n "$_c" ] || error "marker mới: CID của '$_s' RỖNG."
        # Hợp đồng của production, KHÔNG phải của fixture: `docker compose ps -q`
        # và `docker inspect` trả ID ĐẦY ĐỦ 64 hex thường. Chấp nhận một chuỗi
        # bất kỳ miễn không có khoảng trắng là để lọt cả ID RÚT GỌN 12 ký tự —
        # thứ đem so bằng `=` với ID đầy đủ sẽ luôn LỆCH, và ta dừng vì lý do sai.
        case "$_c" in *[!0-9a-f]*) error "marker mới: CID của '$_s' có ký tự không phải hex thường." ;; esac
        [ "${#_c}" -eq 64 ] || error "marker mới: CID của '$_s' dài ${#_c} hex (cần 64)."
    done
    # Tổng dòng = (số dòng TIÊU ĐỀ) + (một dòng cho mỗi service).
    #
    # Con số 4 ở đây KHÔNG phải số service — nó là arity của khối `printf` ghi
    # tiêu đề, và đã được bốn phép kiểm ngay phía trên ép RIÊNG từng khoá
    # (`# marker-version`, `# deployed-sha`, `# deployed-at`, và đúng một trong
    # `# asset-tag`/`# asset-skipped`). Số service thì lấy từ `$_RA_SO_DICH_VU`,
    # tức CÙNG một `$_RA_DICH_VU` mà vòng lặp phía trên vừa duyệt — nên phép
    # kiểm này không đẻ ra nguồn chuẩn thứ hai. Nó là phép kiểm PHẦN DƯ: sau khi
    # mọi dòng hợp lệ đã được đếm riêng, không được còn dòng nào khác.
    #
    # Trước bản vá này dòng dưới là hằng `-eq 8` = 4 tiêu đề + BỐN service. Danh
    # sách nay được dẫn xuất từ model Compose và có NĂM (thêm `nginx`), nên marker
    # hợp lệ có 9 dòng và cổng này làm deploy ĐỔ ở bước niêm phong — sau khi đã
    # build, đã `up -d`, đã health-check. Cùng lớp lỗi mà phép kiểm
    # `marker-version` ngay trên đã vấp một lần: hai con số cách nhau ~750 dòng
    # trôi khỏi nhau. Vì thế con số này phải DẪN XUẤT, không được viết tay.
    _n=$(wc -l < "$_f")
    _can=$(( 4 + _RA_SO_DICH_VU ))
    [ "$_n" -eq "$_can" ] || error "marker mới: có $_n dòng (cần đúng $_can = 4 tiêu đề + $_RA_SO_DICH_VU hàng service)."
    _n=$(tr -dc '\r' < "$_f" | wc -c)
    [ "$_n" -eq 0 ] || error "marker mới: chứa $_n ký tự CR — phải LF thuần."
    _n=$(head -c3 "$_f" | od -An -tx1 | tr -d ' ')
    [ "$_n" != "efbbbf" ] || error "marker mới: có BOM."
}

_ra_kiem_marker_vs_live() {
    local _n="$1" _f="$2" _s _mi _mc _lc _li _st
    for _s in $_RA_DICH_VU; do
        _mi=$(awk -F"$(printf '	')" -v s="$_s" '$1==s{print $2}' "$_f")
        _mc=$(awk -F"$(printf '	')" -v s="$_s" '$1==s{print $3}' "$_f")
        _lc=$(timeout -k 2 "$_DCG_HAN_LENH" $_RA_COMPOSE ps -q "$_s" 2>/dev/null || true)
        [ -n "$_lc" ] || error "[$_n] không thấy container đang chạy cho '$_s'."
        [ "$_mc" = "$_lc" ] || error "[$_n] CID của '$_s' lệch container hiện hành (marker=$_mc live=$_lc)."
        _st=$(_dcg_dk inspect -f '{{.State.Status}}' "$_lc" 2>/dev/null || true)
        [ "$_st" = "running" ] || error "[$_n] '$_s' không running (=$_st)."
        _li=$(_dcg_dk inspect -f '{{.Image}}' "$_lc" 2>/dev/null || true)
        [ "$_mi" = "$_li" ] || error "[$_n] image của '$_s' lệch container hiện hành (marker=$_mi live=$_li)."
    done
}

# ---- hết phần chép nguyên văn -----------------------------------------------------------------

# Đưa marker hiện có RA KHỎI đường đọc: đổi tên `<marker>.stale-<UTC>-<pid>` (KHÔNG xoá — giữ làm
# bằng chứng). deploy.sh Step 3b và setup-ssl.sh Step 0a-1 gặp "THIẾU marker" ⇒ DỪNG, thay vì tin
# một SHA không còn khớp container. Được gọi từ trap EXIT ⇒ KHÔNG gọi die / error.
# 0 = đường đọc đã trống; 1 = KHÔNG vô hiệu được (đã in lệnh xử lý tay).
_vo_hieu_marker_cu() {
    local ly_do="$1" dich
    _CAN_VO_HIEU_MARKER=0
    if [ ! -e "$_RA_MARKER" ] && [ ! -L "$_RA_MARKER" ]; then
        printf '[ROLLBACK-UP][MARKER] không có marker tại %s — đường đọc đã trống (mọi công cụ đọc marker sẽ DỪNG). Lý do: %s\n' \
            "$_RA_MARKER" "$ly_do" >&2
        return 0
    fi
    if [ -L "$_RA_OPS" ] || [ ! -d "$_RA_OPS" ]; then
        printf '[ROLLBACK-UP][ĐỎ] %s không phải thư mục thật — KHÔNG đụng vào. Marker %s VẪN ở đường đọc và có thể NÓI SAI (SHA không còn khớp container). Xử lý tay TRƯỚC mọi lệnh deploy / setup-ssl. Lý do: %s\n' \
            "$_RA_OPS" "$_RA_MARKER" "$ly_do" >&2
        _VO_HIEU_HONG=1
        return 1
    fi
    dich="${_RA_MARKER}.stale-$(date -u +%Y%m%dT%H%M%SZ)-$$"
    if [ -e "$dich" ] || [ -L "$dich" ] || ! mv -T -- "$_RA_MARKER" "$dich" \
        || [ -e "$_RA_MARKER" ] || [ -L "$_RA_MARKER" ]; then
        printf '[ROLLBACK-UP][ĐỎ] KHÔNG vô hiệu được marker %s — nó VẪN ở đường đọc và có thể NÓI SAI (SHA không còn khớp container). Đổi tên tay NGAY, TRƯỚC mọi lệnh deploy / setup-ssl: mv -T -- %s %s.stale-tay. Lý do: %s\n' \
            "$_RA_MARKER" "$_RA_MARKER" "$_RA_MARKER" "$ly_do" >&2
        _VO_HIEU_HONG=1
        return 1
    fi
    printf '[ROLLBACK-UP][MARKER] ĐÃ VÔ HIỆU marker cũ: %s → %s. Lý do: %s. deploy.sh / setup-ssl.sh sẽ DỪNG ở "THIẾU marker" cho tới khi có marker mới (lần apply kế tiếp đủ điều kiện, hoặc khởi tạo có phê duyệt).\n' \
        "$_RA_MARKER" "$dich" "$ly_do" >&2
    printf 'marker\tVO-HIEU\t%s\n' "$(_bo_tab "$dich")" >> "$NHAT_KY" 2>/dev/null || true
    return 0
}

# Marker chỉ NÓI THẬT khi MỌI dòng dịch vụ của nó (danh sách dẫn xuất — kể cả nginx) mang ĐÚNG
# image ID mà bản kê ghi cho `# git-rev`: bản kê là bằng chứng duy nhất nối SHA ấy với từng ảnh.
# In các dịch vụ lệch (rỗng = khớp hết). Bốn dịch vụ ứng dụng vừa được ĐO ở vòng sau `up`; phép
# này thêm nginx (lùi riêng ở RUNBOOK §8.1 Step 5b) và mọi dịch vụ dẫn xuất mà bản kê KHÔNG có.
# `$1` = bảng "<dịch vụ>\t<ảnh>[\t…]" (marker tạm / marker / bảng ảnh đang chạy của `_lech_truoc_ghi`);
# dịch vụ KHÔNG có hàng nào trong bảng = không có container đang chạy. MỘT hàm cho cả ba lần đối
# chiếu (trước tệp tạm, trước `mv`, sau `mv`) — luật "vắng / không chạy / lệch ảnh" ở đúng một chỗ.
_doi_chieu_ban_ke() {
    local f="$1" s n co ghi ke lech=""
    for s in $_RA_DICH_VU; do
        n=$(awk -F'\t' -v s="$s" '$1==s{c++} END{print c+0}' "$MANIFEST") || return 2
        [ "$n" != "0" ] || continue
        co=$(awk -F'\t' -v s="$s" '$1==s{c++} END{print c+0}' "$f") || return 2
        ghi=$(awk -F'\t' -v s="$s" '$1==s{print $2}' "$f") || return 2
        ke=$(awk -F'\t' -v s="$s" '$1==s{print $3}' "$MANIFEST") || return 2
        if [ "$n" != "1" ]; then
            lech+="${s}(bản kê có $n hàng) "
        elif [ "$co" = "0" ]; then
            lech+="${s}(không có container đang chạy) "
        elif [ "$ghi" != "$ke" ]; then
            lech+="${s}(đang chạy ${ghi}, bản kê ${ke}) "
        fi
    done
    printf '%s' "$lech"
}

# Sửa Codex K4(a): đối chiếu ẢNH ĐANG CHẠY của mọi dịch vụ dẫn xuất với bản kê TRƯỚC khi chạm thư
# mục marker / dựng tệp tạm. Dịch vụ không có container `running` ⇒ không ghi hàng ⇒ `_doi_chieu_ban_ke`
# báo "không có container đang chạy". In các dịch vụ lệch (rỗng = đồng bộ). 2 = không HỎI được (lệnh
# docker lỗi / quá hạn) — đó là lỗi thật, không phải "lệch". Chạy trong `$(…)` ⇒ KHÔNG gọi die / error.
_lech_truoc_ghi() {
    local s cid tt anh bang="$_TMP/anh-dang-chay"
    : > "$bang" || return 2
    for s in $_RA_DICH_VU; do
        cid=$(timeout -k 2 "$_DCG_HAN_LENH" $_RA_COMPOSE ps -q "$s" </dev/null) || return 2
        cid="${cid//[[:space:]]/}"
        [ -n "$cid" ] || continue
        tt=$(_dcg_dk inspect -f '{{.State.Status}}' "$cid" </dev/null) || return 2
        [ "$tt" = "running" ] || continue
        anh=$(_dcg_dk inspect -f '{{.Image}}' "$cid" </dev/null) || return 2
        printf '%s\t%s\n' "$s" "$anh" >> "$bang" || return 2
    done
    _doi_chieu_ban_ke "$bang"
}

# Nhánh D1 (owner 09-12-2026 "Giữ như agent làm"): container chưa đồng bộ với bản lùi ⇒ KHÔNG ghi
# marker, vô hiệu marker cũ, thoát 0 (việc lùi bốn dịch vụ đã đạt; §8.1 phải đi tiếp tới Step 5b).
_marker_chua_ghi() {
    local lech="$1" n_nginx
    warn "marker CHƯA ghi: có dịch vụ chưa chạy ảnh của bản lùi $_RA_SHA_MOI — $lech"
    n_nginx=$(awk -F'\t' '$1=="nginx"{c++} END{print c+0}' "$MANIFEST" 2>/dev/null || echo "?")
    if [ "$n_nginx" = "0" ]; then
        warn "   Bản kê $MANIFEST là v1 (KHÔNG có hàng nginx — làm tay §5.4 kiểu cũ): KHÔNG lần apply nào ghi được marker, kể cả Step 7. Cứ đi hết RUNBOOK §8.1; xong thì báo owner để khởi tạo marker có phê duyệt — tới lúc đó deploy.sh / setup-ssl.sh DỪNG ở \"THIẾU marker\"."
    else
        warn "   Bình thường ở RUNBOOK §8.1 Step 4 / Step 5: nginx chỉ lùi ở Step 5b; lần apply ở Step 7 (sau 5b) sẽ ghi marker."
        warn "   Không lần apply nào ghi được (vd Step 5b không áp được ảnh nginx cũ) ⇒ máy KHÔNG có marker: deploy.sh / setup-ssl.sh DỪNG tới khi khởi tạo marker có phê duyệt."
    fi
    _vo_hieu_marker_cu "container chưa đồng bộ với bản lùi: $lech" || exit 1
    printf 'marker\tCHUA-GHI\t%s\n' "$(_bo_tab "$lech")" >> "$NHAT_KY"
}

# Sửa Codex K4(b): gọi từ trap khi thoát ≠ 0 SAU dòng "ĐẠT — bốn dịch vụ…". Không gọi die / error.
_bao_lui_dat_marker_hong() {
    local rc="$1" the='[ROLLBACK-UP][LÙI ĐẠT — CHỈ MARKER HỎNG]'
    printf '%s lùi container ĐÃ ĐẠT: bốn dịch vụ chạy ĐÚNG ảnh tag %s (đã đo — nhật ký %s có ket-qua DAT). CHỈ phần ghi marker hỏng (rc=%s, lý do ở dòng [ĐỎ] phía trên).\n' \
        "$the" "$TAG" "$NHAT_KY" "$rc" >&2
    if [ "${_VO_HIEU_HONG:-0}" = "1" ]; then
        printf '%s marker cũ KHÔNG vô hiệu được — nó VẪN ở đường đọc: chạy NGAY lệnh đổi tên tay ở dòng [ĐỎ] phía trên, TRƯỚC mọi việc khác.\n' "$the" >&2
    else
        printf '%s marker cũ đã ra khỏi đường đọc (.stale-…) — deploy.sh / setup-ssl.sh sẽ DỪNG ở "THIẾU marker" cho tới khi có marker mới.\n' "$the" >&2
    fi
    printf '%s Việc tiếp theo: KHÔNG chạy lại up tay, KHÔNG lặp Step 3 / Step 4. Đi tiếp RUNBOOK §8.1 từ dòng NGAY SAU lệnh apply vừa dừng (mục "Gặp dòng LÙI ĐẠT — CHỈ MARKER HỎNG" ở Step 4) — nhất là Step 5b (áp nginx ảnh bản lùi). Sửa nguyên nhân ở dòng [ĐỎ] rồi chạy lại: rollback-up.sh apply --no-deps (nó ghi marker); vẫn hỏng ⇒ báo owner.\n' \
        "$the" >&2
    printf 'marker\tHONG-SAU-DAT\trc=%s\n' "$rc" >> "$NHAT_KY" 2>/dev/null || true
}

# Ghi lại marker theo bản vừa lùi về. CHỈ gọi SAU vòng ĐO bốn container (cuối `apply`).
_ghi_marker_sau_lui() {
    local _n _lech _S _RA_CID_MOI _RA_IMG_MOI _RA_MK_Q _RA_MK_CU_HASH="" _RA_MK_CU_INO="" _RA_MK_HASH \
        _RA_MK_Q3 _RA_MK_I3 _RA_MK_H3 _RA_MK_Q2 _RA_MK_HASH2
    log "marker: ghi lại $_RA_MARKER theo bản vừa lùi về..."

    # (1) Bản kê vẫn là bản mà kế hoạch đã niêm phong — `# git-rev` đọc từ ĐÚNG tệp ấy.
    [ "$(sha256sum "$MANIFEST" | awk '{print $1}')" = "$(awk -F'\t' '$1=="# manifest-sha256"{print $2}' "$KE_HOACH")" ] \
        || error "marker: bản kê $MANIFEST đã đổi sau khi lập kế hoạch — không tin '# git-rev' của nó, KHÔNG xác định được SHA bản lùi."

    # (2) SHA bản lùi = `# git-rev` của bản kê. Đếm trước, đọc sau (như deploy.sh Step 3b đọc
    #     `# deployed-sha`): hai dòng mâu thuẫn ⇒ không biết tin dòng nào. 40 hex thường, đủ 40.
    _n=$(grep -c "^# git-rev$(printf '\t')" "$MANIFEST" || true)
    [ "$_n" -eq 1 ] || error "marker: bản kê có $_n dòng '# git-rev' (cần đúng 1) — KHÔNG xác định được SHA bản lùi."
    _RA_SHA_MOI=$(awk -F'\t' '$1=="# git-rev"{print $2}' "$MANIFEST")
    case "$_RA_SHA_MOI" in
        *[!0-9a-f]*) error "marker: '# git-rev' của bản kê ('$_RA_SHA_MOI') có ký tự không phải hex thường — KHÔNG xác định được SHA bản lùi." ;;
    esac
    [ "${#_RA_SHA_MOI}" -eq 40 ] \
        || error "marker: '# git-rev' của bản kê dài ${#_RA_SHA_MOI} ký tự (cần đúng 40) — KHÔNG xác định được SHA bản lùi."
    # Một dòng, không ký tự điều khiển, không gạch chéo ngược (luật lý do của Step 8c); $TAG đã lọc ký tự.
    _RA_REASON_GIATRI="rollback-up apply: lùi về tag $TAG theo git-rev của bản kê — lượt này KHÔNG tạo tài sản lùi mới"

    # (3) Danh sách dịch vụ: CÙNG phép dẫn xuất của Step 8c (model Compose, gồm cả nginx).
    _ra_bao_dam_dich_vu

    # (3b) Codex K4(a): vắng trong bản kê / không chạy / ảnh khác bản kê ⇒ nhánh D1 NGAY, TRƯỚC cổng
    #      $OPS và tệp tạm (nginx chưa chạy ở Step 4 không còn rơi vào lỗi của vòng ghi dòng dịch vụ).
    _lech=$(_lech_truoc_ghi) || error "không hỏi được container đang chạy để đối chiếu với bản kê $MANIFEST trước khi ghi marker."
    if [ -n "$_lech" ]; then
        _marker_chua_ghi "$_lech"
        return 0
    fi

    # (4) Đúng khuôn Step 8c: cổng $OPS → tệp tạm mktemp → kiểm marker cũ → tiêu đề + một dòng mỗi
    #     dịch vụ → kiểm schema + đối chiếu container → niêm phong → checkpoint → `mv -T` → hậu kiểm.
    _ra_cong_ops "rollback-up"
    _RA_MK_TMP=$(mktemp "$_RA_OPS/.last-deploy.XXXXXXXXXX") || error "không tạo được tệp tạm marker nguyên tử trong $_RA_OPS"
    _ra_kiem_tmp "$_RA_MK_TMP" "$_RA_OPS" '.last-deploy.*' "marker"
    if [ -L "$_RA_MARKER" ]; then
        error "marker hiện tại là SYMLINK — từ chối thay thế."
    fi
    if [ -e "$_RA_MARKER" ]; then
        [ -f "$_RA_MARKER" ] || error "marker hiện tại không phải regular file — từ chối thay thế."
        _RA_MK_Q=$(stat -c '%a %U:%G' "$_RA_MARKER") || error "không đọc được quyền/chủ của marker hiện tại."
        [ "$_RA_MK_Q" = "600 root:root" ] || error "marker hiện tại sai quyền/chủ: $_RA_MK_Q — từ chối thay thế."
        _RA_MK_CU_HASH=$(sha256sum "$_RA_MARKER" | awk '{print $1}')
        _RA_MK_CU_INO=$(stat -c '%d:%i' "$_RA_MARKER")
    fi
    {
        printf '# marker-version\t2\n'
        printf '# deployed-sha\t%s\n' "$_RA_SHA_MOI"
        printf '# deployed-at\t%s\n'  "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        # Step 8c ghi `# asset-tag` (tag lùi về bản TRƯỚC lượt deploy ấy) hoặc `# asset-skipped`.
        # Lượt lùi KHÔNG tạo tài sản lùi mới: ảnh đang chạy CHÍNH là ảnh của tag vừa lùi về.
        printf '# asset-skipped\t%s\n' "$_RA_REASON_GIATRI"
    } >> "$_RA_MK_TMP"
    for _S in $_RA_DICH_VU; do
        _RA_CID_MOI=$(timeout -k 2 "$_DCG_HAN_LENH" $_RA_COMPOSE ps -q "$_S" 2>/dev/null </dev/null || true)
        [ -n "$_RA_CID_MOI" ] || error "sau lùi không thấy container đang chạy cho '$_S' — từ chối ghi marker nửa vời."
        _RA_IMG_MOI=$(_dcg_dk inspect -f '{{.Image}}' "$_RA_CID_MOI" 2>/dev/null </dev/null || true)
        case "$_RA_IMG_MOI" in
            sha256:*) : ;;
            *) error "image ID sau lùi của '$_S' không hợp lệ: '$_RA_IMG_MOI' — từ chối ghi marker." ;;
        esac
        printf '%s\t%s\t%s\n' "$_S" "$_RA_IMG_MOI" "$_RA_CID_MOI" >> "$_RA_MK_TMP"
    done
    _ra_kiem_schema_marker "$_RA_MK_TMP"
    _ra_kiem_marker_vs_live "truoc-mv" "$_RA_MK_TMP"

    # (5) Riêng lượt lùi: chỉ công bố khi MỌI dòng dịch vụ khớp bản kê của SHA ấy. (3b) đã xét điều
    #     này trước tệp tạm; lần này canh container đổi GIỮA (3b) và đây — cùng nhánh D1.
    _lech=$(_doi_chieu_ban_ke "$_RA_MK_TMP") || error "không đối chiếu được marker tạm với bản kê $MANIFEST."
    if [ -n "$_lech" ]; then
        rm -f -- "$_RA_MK_TMP"
        _RA_MK_TMP=""
        _marker_chua_ghi "$_lech"
        return 0
    fi

    _RA_MK_HASH=$(sha256sum "$_RA_MK_TMP" | awk '{print $1}')
    if [ -n "$_RA_MK_CU_HASH" ]; then
        if [ -L "$_RA_MARKER" ]; then error "ngay trước mv: marker hiện tại thành SYMLINK — từ chối."; fi
        [ -f "$_RA_MARKER" ] || error "ngay trước mv: marker hiện tại không còn là regular file."
        _RA_MK_Q3=$(stat -c '%a %U:%G' "$_RA_MARKER")
        [ "$_RA_MK_Q3" = "600 root:root" ] || error "ngay trước mv: marker hiện tại sai quyền/chủ: $_RA_MK_Q3"
        _RA_MK_I3=$(stat -c '%d:%i' "$_RA_MARKER")
        [ "$_RA_MK_I3" = "$_RA_MK_CU_INO" ] || error "ngay trước mv: marker hiện tại ĐỔI dev:inode ($_RA_MK_I3 ≠ $_RA_MK_CU_INO) — đã bị thay giữa chừng."
        _RA_MK_H3=$(sha256sum "$_RA_MARKER" | awk '{print $1}')
        [ "$_RA_MK_H3" = "$_RA_MK_CU_HASH" ] || error "ngay trước mv: marker hiện tại ĐỔI nội dung — đã bị thay giữa chừng."
    else
        if [ -L "$_RA_MARKER" ]; then error "ngay trước mv: marker XUẤT HIỆN dưới dạng symlink — từ chối."; fi
        if [ -e "$_RA_MARKER" ]; then error "ngay trước mv: marker XUẤT HIỆN dù đầu lượt không có — từ chối."; fi
    fi
    mv -T -- "$_RA_MK_TMP" "$_RA_MARKER" || error "không thay được marker: \`mv -T\` thất bại — xem trạng thái thật của $_RA_MARKER."
    _RA_MK_TMP=""
    # Hậu kiểm: thứ vừa công bố đúng là thứ vừa validate. Đỏ từ đây ⇒ trap vô hiệu CHÍNH marker này.
    if [ -L "$_RA_MARKER" ]; then error "sau công bố: marker là SYMLINK — bất thường."; fi
    [ -f "$_RA_MARKER" ] || error "sau công bố: marker không phải regular file."
    _RA_MK_Q2=$(stat -c '%a %U:%G' "$_RA_MARKER")
    [ "$_RA_MK_Q2" = "600 root:root" ] || error "sau công bố: marker sai quyền/chủ: $_RA_MK_Q2"
    _RA_MK_HASH2=$(sha256sum "$_RA_MARKER" | awk '{print $1}')
    [ "$_RA_MK_HASH2" = "$_RA_MK_HASH" ] || error "sau công bố: marker KHÁC bản đã validate ($_RA_MK_HASH2 ≠ $_RA_MK_HASH)."
    _ra_kiem_schema_marker "$_RA_MARKER"
    _ra_kiem_marker_vs_live "sau-mv" "$_RA_MARKER"
    _lech=$(_doi_chieu_ban_ke "$_RA_MARKER") || error "sau công bố: không đối chiếu được marker với bản kê."
    [ -z "$_lech" ] || error "sau công bố: marker lệch bản kê — $_lech"
    _CAN_VO_HIEU_MARKER=0
    printf 'marker\tGHI\t%s\n' "$_RA_SHA_MOI" >> "$NHAT_KY"
    log "  ✓ marker: $_RA_MARKER (sha=$_RA_SHA_MOI = git-rev của bản kê, $_RA_SO_DICH_VU/$_RA_SO_DICH_VU ảnh, hash=${_RA_MK_HASH:0:16}…)"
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
# Hạn lệnh đọc Docker của phần marker — cùng biến + khoảng với deploy.sh. Kiểm TRƯỚC `up`: hỏng ở
# đây thì chưa chạm container nào.
case "$_DCG_HAN_LENH" in
    ''|*[!0-9]*) die "QLTS_HAN_LENH_DOCKER phải là số nguyên giây, nhận: '$_DCG_HAN_LENH'" ;;
esac
{ [ "$_DCG_HAN_LENH" -ge 1 ] && [ "$_DCG_HAN_LENH" -le 120 ]; } \
    || die "QLTS_HAN_LENH_DOCKER ngoài khoảng 1..120: '$_DCG_HAN_LENH'"
command -v timeout >/dev/null 2>&1 \
    || die "thiếu lệnh 'timeout' (coreutils) — không giới hạn được lệnh đọc Docker khi ghi marker. DỪNG trước up."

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
# Từ lệnh dưới trở đi container CÓ THỂ đã đổi ⇒ marker cũ (SHA bản trước khi lùi) không còn chắc
# đúng: mọi lối thoát CHƯA ghi xong marker mới ⇒ trap EXIT vô hiệu nó + mã thoát ≠ 0.
_CAN_VO_HIEU_MARKER=1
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
    [ "$ANH" = "${ID[$s]}" ] || {
        printf 'ket-qua\tDO\t%s-anh-lech\n' "$s" >> "$NHAT_KY"
        die "container '$s' chạy ảnh $ANH, KHÁC ảnh lùi ${ID[$s]} — up trả 0 nhưng KHÔNG lùi. DỪNG."
    }
    log "  ✓ $s chạy ${ID[$s]}"
done
printf 'ket-qua\tDAT\n' >> "$NHAT_KY"
log "ĐẠT — bốn dịch vụ chạy ảnh tag $TAG. Nhật ký: $NHAT_KY"
# Từ đây mọi lối thoát ≠ 0 là lỗi của RIÊNG phần marker ⇒ trap in khối "LÙI ĐẠT — CHỈ MARKER HỎNG".
_LUI_DA_DAT=1

# Marker CHỈ ghi SAU khi vòng trên đã ĐO bốn container chạy đúng ảnh lùi.
_ghi_marker_sau_lui
