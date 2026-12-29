"""CHỈ Ở NHÁNH ci/*: mỗi bản phá gỡ ĐÚNG MỘT chốt của scripts/rollback-keep-data.sh hoặc của docker-compose.rollback.yml.
Các ca nêu tên phải ĐỎ, và đỏ đúng lý do (thấy chuỗi `vi` trong lời đỏ)."""
import concurrent.futures
import functools
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

_BE = Path(__file__).resolve().parents[2]
_GOC = _BE.parent
LUI, COMPOSE = "scripts/rollback-keep-data.sh", "docker-compose.rollback.yml"
SO = "Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md"
DEPLOY = "scripts/deploy.sh"
_NGUON = {ten: (_GOC / ten).read_text(encoding="utf-8") for ten in (LUI, COMPOSE, SO, DEPLOY)}
_T1, _T2 = "tests/unit/test_nginx_template_packaging.py", "tests/unit/test_deploy_startup_gates.py"
_T3 = "tests/unit/test_deploy_dong_cua_ghi.py"
_KHOI_TREO = '''    timeout -k "$STEP_GRACE" "$STEP_LIMIT" "$@" < /dev/null &\n'''
_DON_SAU_BUOC = '    STEP_PID=""\n    signal_run "$QLTS_KEEP_DATA_RUN" KILL\n'
_DON_KHI_NGAT = '    signal_run "$QLTS_KEEP_DATA_RUN" KILL\n    exit 130\n'
_VONG = 'for signal in none ${dead:+TERM KILL}; do'
_PREFLIGHT = "    step bash scripts/rollback-preflight.sh || exit 1\n"
_NOI_DUNG_NGINX = '''    echo "Ảnh nginx mà marker ghi không còn trên máy: đang dựng lại nó từ nginx/ của bản $NEW_SHA"\n'''
_DUNG_NGINX = '''            rebuild_nginx && image=$(docker image inspect -f '{{.Id}}' "qlts-nginx:$NEW_TAG") || image=""\n'''
_NGUON_NGINX = 'git archive "$NEW_SHA" nginx/ | tar -x -C "$dir"'
_LENH_DUNG_NGINX = 'step docker compose -f docker-compose.yml build nginx || rc=1\n'
# Cách của bản trước: ảnh đang chạy, dựng từ cây nào không biết.
_NGINX_THAY = '''            image=$(docker inspect -f '{{.Image}}' "$("${COMPOSE[@]}" ps -q nginx)") || image=""\n'''
_XET_LAU = ' && since=$(date -d "$since" +%s) \\\n            && [ $((now - since)) -ge "$STEADY" ] || return 1'
_NGUONG = '[ $((now - since)) -ge "$STEADY" ]'
_DONG_CUOI = 'settled && at_target && steady_now || stop "$WHY"\n'
# Cách đo của bản trước: từng dịch vụ một, đạt thì thôi, sang cái sau.
_DO_LAN_LUOT = '''settled() {
    local service cid state since deadline=$((SECONDS + 3 * STEADY))
    for service in $APP_SERVICES; do
        WHY="$service không chạy liền được $STEADY giây, xem \\`docker logs\\` của nó"
        until cid=$("${COMPOSE[@]}" ps -q "$service") && [ -n "$cid" ] && state=$(docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' "$cid") \\
            && [ "${state% *}" = running ] && since=$(date -d "${state#* }" +%s) && [ $(($(date +%s) - since)) -ge "$STEADY" ]; do
            [ "$SECONDS" -lt "$deadline" ] || return 1
            sleep 2
        done
    done
}
'''


def _do_lan_luot(s):
    s, so = re.subn(r"(?ms)^steady_now\(\) \{\n.*?^settled\(\) \{\n.*?^\}\n", lambda _: _DO_LAN_LUOT, s)
    assert so == 1 and s.count(_DONG_CUOI) == 1
    return s.replace(_DONG_CUOI, 'settled && at_target || stop "$WHY"\n')


_LAY_NGINX = 'git archive "$TARGET" nginx/ | tar -x -C "$TREE"'
_LAY_COMPOSE = 'git show "$NEW_SHA:docker-compose.yml" > "$TREE/docker-compose.yml"'
_VAO_CAY = 'cd "$TREE"\n'
_ANH_NEN = "    step bash scripts/nginx-anh-nen.sh chuan-bi || exit 1\n"
# Cách bật CSDL của bản trước: thiếu container nào thì lặng lẽ tạo cái ấy.
_CSDL = '    step "${COMPOSE[@]}" up -d --no-recreate --no-build --wait postgres redis || exit 1\n'
_BAT_LAI = '''        docker start "${DATABASE[$service]}" > /dev/null || stop "không bật lại được container $service, xem lỗi Docker ở trên"\n'''
_HAN_CSDL = '''            [ "$SECONDS" -lt "$deadline" ] || stop "đợi $DB_LIMIT giây mà $service vẫn chưa trả lời được, xem \\`docker logs\\` của nó"\n'''
_DOI_CSDL = '''        until [ "$(docker inspect -f '{{.State.Health.Status}}' "${DATABASE[$service]}")" = healthy ]; do\n''' + _HAN_CSDL + "            sleep 2\n        done\n"
_HOI_CSDL = '''    DATABASE[$service]=$(containers -aq False "$service") || stop "không hỏi được Docker về container của $service"\n'''
_HOI_NGUYEN = '''cids=$(containers -aq False "$service") || stop "không hỏi được Docker về container của $service"\n'''


def _tro_lai_compose_up(s):
    s, so = re.subn(r"(?ms)^declare -A DATABASE\n.*?^done\n", "", s)
    cu = "    for service in postgres redis; do\n" + _BAT_LAI + _DOI_CSDL + "    done\n"
    assert so == 1 and s.count(cu) == 1
    return s.replace(cu, _CSDL)


_BAT_CSDL = "    databases_ready\n    remove_created\n\n    # Step 2"
_CHI_DON = "    remove_created\n\n    # Step 2"
_O_TRON_BAN = "if at_target; then\n    databases_ready\n    remove_created\n"
_XET_MOC = """            *[\\"\\']"$head"[\\"\\']*) stop "CSDL"""
_VONG_MOC = "    for head in $at; do\n"
_CHUA_BAT_DAU = re.search(r'(?m)^\[ "\$\(eval "\$HOI"\)" = nguyen \] .*\n', _NGUON[SO]).group()
_STEP_3 = _CHUA_BAT_DAU + _NGUON[SO].split(_CHUA_BAT_DAU)[1].split(" -U ${POSTGRES_USER", 1)[0]
_KHOA_STEP_3 = re.search(r"(?m)^# Dòng đầu lấy khoá như Step 0: .*\n(exec 9>>.*\n)", _NGUON[SO])
_GHI_DAU = '''echo "COMMENT ON DATABASE \\"${POSTGRES_DB:-qlts_production}\\" IS '$DAU'; COMMIT;"'''
_HOI_PHIEN = ''' -c \\"SELECT 'dang-chay' FROM pg_stat_activity WHERE application_name LIKE 'khoi-phuc-%' LIMIT 1\\" \\\n'''
_HOI_DAU = '''-c \\"SELECT CASE shobj_description(oid, 'pg_database') WHEN '$DAU' THEN 'xong' ELSE 'nguyen' END FROM pg_database WHERE datname = current_database()\\"'''
_CON_NGUYEN = "KHÔI PHỤC ĐỎ, CSDL còn nguyên như trước"
_CO_G2, _DI_TIEP = "QLTS_G2_TRIEN_KHAI_NGUOI_ENABLED=true ", "QLTS_DI_TIEP_SAU_MIGRATE_DO=1 QLTS_DI_TIEP_TU=$tt_nguon bash scripts/deploy.sh"
_DAN_KHOA = re.search(r'(?m)(^    warn "   Bước 4 và 5: .*\n)(    warn "      exec 9>>.*\n)(    warn "      Khoá bận: .*\n)', _NGUON[DEPLOY]).group()
_LENH_PSQL = """sh -c 'psql -X -A -t -U "${POSTGRES_USER:-qlts}" -d "${POSTGRES_DB:-qlts_production}" \\\n        -c "SELECT version_num FROM alembic_version WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)"')"""
_LENH_PSQL_MAY_CHU = """sh -c "psql -X -A -t -U ${POSTGRES_USER:-qlts} -d ${POSTGRES_DB:-qlts_production} \\\n        -c 'SELECT version_num FROM alembic_version WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)'")"""
_LENH_APPLY = "    step bash scripts/rollback-up.sh apply --no-deps || exit 1\n"
_APPLY, _APPLY_2 = "    CHANGED=1\n" + _LENH_APPLY, _LENH_APPLY + "}\n"
_KHAC_HAI_BAN = '"${OLD_TAG%-*}" != "${latest%-*}"'
_XET_LUOT = '        [ -n "$at" ] && intact \\\n            || stop'
_GHI_LUOT = '''    echo "$(date -u +%Y%m%dT%H%M%SZ) $OLD_TAG" > "$LAST_SWITCH.part" && sync -- "$LAST_SWITCH.part" && mv -T -- "$LAST_SWITCH.part" "$LAST_SWITCH" \\
        || stop "không ghi được $LAST_SWITCH"\n'''
_DOC_LUOT = '''        if [ -f "$LAST_SWITCH" ] && read -r at tag < "$LAST_SWITCH" && [ -f "$OPS/$tag/rollback_manifest_$tag.txt" ]; then echo "$at $tag"; fi\n'''
_NHAC_LUOT_SAU = '        echo "Sau tag này còn lượt $latest: nó đã kịp chạy migration thì ba điều kiện của §8.5 phải đúng cho cả phần ấy" >&2\n    fi\n'
_DAU_8_1 = 'echo "$(date -u +%Y%m%dT%H%M%SZ) ${QLTS_ROLLBACK_TAG:?}" > /opt/qlts-ops/rollback/last-switch\n\n'
_DUNG_ANH = '"running $(field "$service" 2 "$MARKER")" | "restarting $(field "$service" 2 "$MARKER")")'
_VONG_NGUYEN = "    for service in $APP_SERVICES; do\n        cids="
_HOI_CONTAINER = 'cids=$(containers -aq False "$service")'
_GIO_VA_TAG = '''printf '%s %s\\n' "${tag##*-}" "$tag"'''
_BAO_TRUOC = 'elif [ "$ACTION" = to-old ] && [ ! -f "$NEW_MANIFEST" ]; then'
_XET_CO = '''    [ "$ACTION" = to-new ] || [ "$(running_flag)" = false ] || { WHY="backend bản cũ đang chạy mà RUN_MIGRATIONS_ON_STARTUP chưa phải false"; return 1; }\n'''
_GO_TAO_DO = '''    docker rm $stuck || stop "không bỏ được container tạo dở, xem lỗi Docker ở trên"\n'''
_KHOI_CO = '''    environment:
      RUN_MIGRATIONS_ON_STARTUP: "false"
'''


# (tên, tệp bị phá, [(cũ, mới)…] hoặc hàm, -k chọn ca phải đỏ, chuỗi phải thấy trong lời đỏ[, tệp ca kiểm])
B = [
 # --- K1: khoá, hạn giờ, dừng tay
 ("bo-khoa", LUI, [("flock -n 9 || lock_busy", "true || lock_busy")], "khoa_vua_ban", "rc=0"),
 ("bo-khoa-voi-khoa-that", LUI, [("flock -n 9 || lock_busy", "true || lock_busy")], "khoa_do_lenh_khac_giu", "đang có lượt deploy"),
 ("bo-han-script-con", LUI, [(_KHOI_TREO, '    "$@" < /dev/null &\n')], "treo_cung_tu_dung and preflight", "TimeoutExpired"),
 ("bo-han-docker", LUI, [('docker() { timeout -k 5 "$DOCKER_LIMIT" docker "$@" < /dev/null; }', 'docker() { command docker "$@" < /dev/null; }')],
  "docker_khong_tra_loi", "TimeoutExpired"),
 ("bo-kill-cuoi", LUI, [('timeout -k "$STEP_GRACE" "$STEP_LIMIT" "$@"', 'timeout "$STEP_LIMIT" "$@"')], "treo_cung_tu_dung and li", "TimeoutExpired"),
 ("mot-lenh-docker-khong-han", LUI, [("    docker inspect -f '{{range", "    command docker inspect -f '{{range")], "moi_lenh_docker", "command docker inspect"),
 ("mot-buoc-khong-han", LUI, [(_APPLY_2, _APPLY_2.replace("step ", ""))], "treo_cung_tu_dung and up-2", "TimeoutExpired"),
 ("bat-lai-csdl-khong-han", LUI, [(_HAN_CSDL, "")], "khong_tra_loi_duoc and redis", "TimeoutExpired"),
 ("khong-noi-qua-han", LUI, [('echo "Quá $STEP_LIMIT giây mà chưa xong, đã dừng: $*" >&2', "true")], "treo_cung_tu_dung and truoc", "Quá 3 giây"),
 ("bo-trap-ctrl-c", LUI, [("trap interrupt INT TERM\n", "")], "ctrl_c_thi_dung_ngay", "130"),
 ("ctrl-c-khong-dung-buoc-con", LUI, [('        kill "$STEP_PID" 2>/dev/null || true\n        wait "$STEP_PID" || true\n', ""),
                                       (_DON_KHI_NGAT, "    exit 130\n")], "ctrl_c_thi_dung_ngay", "còn giữ khoá"),
 ("ctrl-c-khong-doi-buoc-con", LUI, [('        wait "$STEP_PID" || true\n', "")], "ctrl_c_thi_dung_ngay", "chưa kịp vô hiệu marker cũ"),
 ("ctrl-c-giet-ngay-khong-cho-don", LUI, [('        kill "$STEP_PID" 2>/dev/null || true\n', '        kill -KILL -- "-$STEP_PID" 2>/dev/null || true\n')],
  "ctrl_c_thi_dung_ngay", "chưa kịp vô hiệu marker cũ"),
 ("khong-don-phan-sot-sau-ctrl-c", LUI, [(_DON_KHI_NGAT, "    exit 130\n")], "no_tu_don and ctrl-c", "đợi 2 giây mà chưa xong"),
 ("khong-don-phan-sot-sau-buoc", LUI, [(_DON_SAU_BUOC, '    STEP_PID=""\n')], "no_tu_don and het-han", "đợi 2 giây mà chưa xong"),
 ("don-phan-sot-bang-term", LUI, [(_DON_SAU_BUOC, _DON_SAU_BUOC.replace("KILL", "TERM")), (_DON_KHI_NGAT, _DON_KHI_NGAT.replace("KILL", "TERM"))],
  "no_tu_don", "đợi 2 giây mà chưa xong"),
 ("don-rieng-timeout-bo-qua-chau", LUI, [(_DON_SAU_BUOC, _DON_SAU_BUOC.replace("KILL", "KILL timeout")),
                                          (_DON_KHI_NGAT, _DON_KHI_NGAT.replace("KILL", "KILL timeout"))], "no_tu_don", "đợi 2 giây mà chưa xong"),
 # Cách của lần 1: giết theo nhóm. `timeout` nằm trong script con lập nhóm riêng nên lệnh Docker dưới nó sống sót.
 ("don-theo-nhom-tien-trinh", LUI, [(_DON_SAU_BUOC, '    kill -KILL -- "-$STEP_PID" 2>/dev/null || true\n    STEP_PID=""\n'),
                                     (_DON_KHI_NGAT, '    [ -z "$STEP_PID" ] || kill -KILL -- "-$STEP_PID" 2>/dev/null || true\n    exit 130\n')],
  "no_tu_don and nhom-rieng", "đợi 2 giây mà chưa xong"),
 ("tin-hieu-khong-doc-lai-dau", LUI, [(' && grep -qszxE "$mark" "$file" || continue', " || continue")], "theo_so_tien_trinh_da_cu", "da-gui"),
 ("tin-hieu-khop-mot-phan-so", LUI, [("grep -lszxE", "grep -lszE"), ("grep -qszxE", "grep -qszE"), ('=($1)" file', '=$1" file')],
  "script_chet_ma_buoc_cuoi and khong-chiu-dung", "dừng nhầm tiến trình"),
 # Tiếp quản bước cuối của một lượt đã chết.
 ("tiep-quan-khong-doi-buoc-tu-xong", LUI, [(_VONG, "for signal in TERM KILL; do")], "script_chet_ma_buoc_cuoi and dang-lam-do", "tu-xong"),
 ("tiep-quan-giet-ngay-khong-bao-dung", LUI, [(_VONG, "for signal in none ${dead:+KILL}; do")], "script_chet_ma_buoc_cuoi and treo-", "da-don-dep"),
 ("tiep-quan-khong-giet-dut-diem", LUI, [(_VONG, "for signal in none ${dead:+TERM}; do")], "script_chet_ma_buoc_cuoi and docker-khong", "vẫn bận. Chạy lại đúng lệnh này"),
 ("tiep-quan-ma-noi-chua-doi-gi", LUI, [('        CHANGED=1\n        echo "Đó là bước cuối', '        echo "Đó là bước cuối')],
  "thi_khong_noi_la_chua_doi_gi", "Lượt này CHƯA đổi gì."),
 ("khong-con-ai-giu-van-noi-dang-dung", LUI, [(_VONG, "for signal in none TERM KILL; do")], "nay_khong_con_ai_giu", "dừng nó"),
 ("khong-dong-khoa-truoc-khi-hoi", LUI, [("    exec 9>&-\n", "")], "script_chet_ma_buoc_cuoi", "một lượt đổi bản khác đang chạy"),
 ("coi-lenh-la-nhu-luot-da-chet", LUI, [("            state=foreign\n", "            :\n")], "khoa_do_lenh_khac_giu", "đang có lượt deploy"),
 ("lenh-vua-thoat-thanh-lenh-la", LUI, [('            [ -n "$(find "/proc/$pid/fd" -lname "$LOCK" 2>/dev/null)" ] || continue\n', "")],
  "ctrl_c_thi_dung_ngay", "một lượt đổi bản khác đang chạy"),
 ("khong-mang-dau-thi-bo-qua", LUI, [('            [ -n "$(find "/proc/$pid/fd" -lname "$LOCK" 2>/dev/null)" ] || continue\n', "            continue\n")],
  "khoa_do_lenh_khac_giu", "đang có lượt deploy"),
 # --- K2: cờ trong container
 # --- K4: container tạo dở, khuôn marker, chốt của deploy.sh
 ("bo-qua-ung-dung-tao-do", LUI, [("--status created $APP_SERVICES nginx)", "--status created nginx)")], "dung_do_o_dau and backend-moi-tao", "no healthcheck"),
 ("bo-qua-nginx-tao-do", LUI, [("--status created $APP_SERVICES nginx)", "--status created $APP_SERVICES)")], "dung_do_o_dau and nginx-moi-tao", "no healthcheck"),
 *((f"marker-{ten}", LUI, [(cu, moi)], f"cung_luat_voi_step_3b and {ca}", "AssertionError", _T2) for ten, cu, moi, ca in (
     ("khong-can-phien-ban-2", 'versions == 1 && (version == "1" || version == "2") && ', "", "thieu-phien-ban"),
     ("phien-ban-nao-cung-duoc", '(version == "1" || version == "2")', "1", "phien-ban-3"),
     ("nhieu-dong-phien-ban", "versions == 1 && ", "", "hai-dong-phien-ban"),
     ("nhieu-dong-sha", "shas == 1 && ", "", "hai-dong-sha"),
     ("sha-khong-xet-hex", "hex(sha, 40)", "length(sha) == 40", "sha-khong-phai-hex"),
     ("sha-khong-xet-do-dai", "hex(sha, 40)", "hex(sha, length(sha))", "sha-39"),
     ("dich-vu-la", "!($1 in known) || ", "", "dich-vu-la"),
     ("dich-vu-trung", "seen[$1]++ || ", "", "hai-dong-mot-dich-vu"),
     ("anh-khong-xet-tien-to", "$2 !~ /^sha256:/ || ", "", "anh-khong-phai-sha256"),
     ("anh-khong-xet-hex", ' || !hex(substr($2, 8), 64)', "", "anh-63"),
     ("it-dich-vu-cung-duoc", " && rows >= 4", "", "ba-dich-vu"),
     ("doi-phien-ban-2", '(version == "1" || version == "2")', 'version == "2"', "phien-ban-1"),
     ("doi-du-nam-dong", "rows >= 4", "rows >= 5", "phien-ban-2"),
 )),
 # Gạt cần đóng băng dựng lại backend bằng chính ảnh ấy: so thêm mã container là từ chối oan một máy đang ở trọn bản.
 # --- K6 và phép đo cuối
 ("bo-login", LUI, [("for path in /health /login; do", "for path in /health; do")], "dung_do_o_dau and trang-login", "chưa xong mà báo xong"),
 ("bo-health", LUI, [("for path in /health /login; do", "for path in /login; do")], "dung_do_o_dau and trang-health", "chưa xong mà báo xong"),
 ("chi-do-ma-http", LUI, [(' \\\n            && [ "$code" = "200" ] ||', ' || true\n        [ "$code" = "200" ] ||')], "dung_do_o_dau and dut", "chưa xong mà báo xong"),
 # --- Phần còn lại của bản 26-12
 ("bo-kiem-cum", LUI, [('[ -n "$POSTGRES" ] || stop', "true || stop")], "dung_truoc_khi_doi_gi and sai-cum", "không đọc được tên cụm"),
 ("nhan-cum-bang-nginx", LUI, [("ps -aq postgres)", "ps -aq nginx)")], "khong_con_container_nginx", "không thấy container postgres"),
 ("bo-khoi-dong-lai-nginx", LUI, [('        docker restart -t 10 "$nginx_cid" >/dev/null || echo "không khởi động lại được nginx" >&2\n', "")],
  "deploy_do_giua_chung or trang_web_hong_thi_sua", "rc=1"),
 ("nap-ca-tep-env", LUI, [('DOMAIN=$(set +eu; . ./.env.production; printf %s "${DOMAIN:-}")', "set +eu; . ./.env.production; set -eu")], "khong_de_bien_la and trung-ten", "rc=1"),
 ("tep-env-hong-mot-dong-la-dung", LUI, [("$(set +eu; . ./", "$(. ./")], "khong_de_bien_la and bash-bao-loi", "rc=1"),
 ("bo-kiem-danh-sach-ung-dung-rong", LUI, [('[ -n "$APP_SERVICES" ] || stop', "true || stop")], "ban-ke-khong-co-ung-dung", "không có dịch vụ ứng dụng"),
 ("khong-bao-chua-xong", LUI, [('    echo "CHƯA XONG:', '    echo "Hỏng:')], "dung_do_o_dau and do-khi-ghi-marker", "CHƯA XONG"),
 ("bo-local-only", LUI, [(" QLTS_ROLLBACK_LOCAL_ONLY=1", "")], "ve_tron_ban_cu_roi", "rc=1"),
 # --- Thêm sau lần dò dòng chưa có bản phá nào chạm tới
 ("bo-kiem-DOMAIN", LUI, [('[ -n "$DOMAIN" ] || stop ".env.production thiếu DOMAIN"\n', "")], "tep-env-thieu-domain", "/health ra '000'"),
 # --- Lần 3: dấu của lượt
 ("khong-tach-nhom-tien-trinh", LUI, [('timeout -k "$STEP_GRACE"', 'timeout --foreground -k "$STEP_GRACE"')],
  "script_chet_ma_buoc_cuoi and treo and not rot-mang", "AssertionError: rc=0"),
 ("coi-luot-dang-chay-nhu-da-chet", LUI, [("            state=alive # chính script của lượt ấy, không phải lệnh con\n", "            :\n")],
  "ctrl_c_thi_dung_ngay", "một lượt đổi bản khác đang chạy"),
 ("dau-chi-con-pid", LUI, [('QLTS_KEEP_DATA_RUN="$$-$(date +%s%N)"', 'QLTS_KEEP_DATA_RUN="$$-"')], "moi_luot_mang_mot_dau", "[None"),
 ("nhan-luot-bang-rieng-pid", LUI, [('local mark="QLTS_KEEP_DATA_RUN=($1)"', 'local mark="QLTS_KEEP_DATA_RUN=(${1%%-*}-[0-9]*)"')],
  "script_chet_ma_buoc_cuoi and khong-chiu-dung", "dừng nhầm tiến trình"),
 ("moi-truong-khong-trong", LUI, [('exec env -i HOME="${HOME:-/root}" PATH="$PATH" QLTS_KEEP_DATA_RUN', "exec env -u GIT_DIR QLTS_KEEP_DATA_RUN")],
  "khong_de_bien_la and cua-so", "SÓT"),
 ("de-lot-git-dir", LUI, [('exec env -i HOME="${HOME:-/root}"', 'exec env -i ${GIT_DIR+GIT_DIR="$GIT_DIR"} HOME="${HOME:-/root}"')],
  "khong_de_bien_la and cua-so", "not a git repository: 'sot-lai'"),
 ("bien-danh-dau-khong-mang-pid", LUI, [('if [[ "${QLTS_KEEP_DATA_RUN:-}" != "$$-"* ]]; then', 'if [ -z "${QLTS_KEEP_DATA_RUN:-}" ]; then')],
  "khong_de_bien_la and cua-so", "not a git repository: 'sot-lai'"),
 # --- Cờ migration: đặt ở tệp Compose lùi bản, đo ở container
 ("compose-lui-khong-dat-co", COMPOSE, [(_KHOI_CO, "")], "ve_tron_ban_cu_roi", "rc=1"),
 ("compose-lui-dat-co-true", COMPOSE, [(_KHOI_CO, _KHOI_CO.replace("false", "true"))], "backend_lui_ban_khong_tu_chay", "'lui': 'true'"),
 ("compose-lui-nghe-cua-so-lenh", COMPOSE, [(_KHOI_CO, _KHOI_CO.replace('"false"', "${RUN_MIGRATIONS_ON_STARTUP:-false}"))],
  "backend_lui_ban_khong_tu_chay", "'lui': 'true'"),
 ("khong-so-co-trong-container", LUI, [(_XET_CO, "")], "chua_tat_migration", "rc=0"),
 ("doc-co-tu-tep", LUI, [("    docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' \"$cid\" | sed -n", "    cat .env.production | sed -n")],
  "chua_tat_migration", "rc=1"),
 ("ban-moi-cung-doi-co-false", LUI, [(_XET_CO, _XET_CO.replace('[ "$ACTION" = to-new ] || ', ""))], "co_nao_cung_de_yen and true", "preflight"),
 # --- `nginx/` của bản đích lấy ra chỗ riêng, kho để nguyên
 ("chay-script-con-trong-kho", LUI, [(_VAO_CAY, "")], "ve_tron_ban_cu_roi and hai-anh", "sai tệp Compose hoặc sai cụm, ở"),
 ("lay-nginx-tren-dia", LUI, [(_LAY_NGINX, 'cp -r nginx "$TREE/"')], "ve_tron_ban_cu_roi and hai-anh", "G1: ảnh khác cây"),
 ("to-new-lay-nginx-tren-dia", LUI, [(_LAY_NGINX, 'if [ "$ACTION" = to-new ]; then cp -r nginx "$TREE/"; else ' + _LAY_NGINX + "; fi")],
  "dang_do_trong_kho and tep-ngoai-git", "G1: ảnh khác cây"),
 ("lay-nginx-trong-index", LUI, [(_LAY_NGINX, 'if [ "$ACTION" = to-new ]; then git checkout-index -a -f --prefix="$TREE/"; else ' + _LAY_NGINX + "; fi")],
  "dang_do_trong_kho and git-add", "G1: ảnh khác cây"),
 ("khong-don-nguon-nginx-cu", LUI, [('rm -rf -- "$TREE/nginx" && ', "")], "nguon_nginx_con_sot", "G1: ảnh khác cây"),
 ("khong-chuan-bi-anh-nen", LUI, [(_ANH_NEN, "")], "ve_tron_ban_cu_roi and hai-anh", "G1: thiếu ảnh nền"),
 ("chuan-bi-anh-nen-cua-head", LUI, [(_ANH_NEN, _ANH_NEN.replace("bash scripts/", 'bash "$GIT_DIR/../scripts/').replace(".sh chuan", '.sh" chuan'))],
  "ve_tron_ban_cu_roi and hai-anh", "G1: thiếu ảnh nền"),
 ("chuan-bi-anh-nen-sau-khi-thay-ung-dung", LUI, [(_ANH_NEN, ""), (_APPLY, _APPLY + _ANH_NEN)], "dung_truoc_khi_doi_gi and anh-nen", "CHƯA XONG"),
 ("doi-nginx-cua-kho", LUI, [(_ANH_NEN, '    cp -r nginx "$GIT_DIR/../"\n' + _ANH_NEN)], "ve_tron_ban_cu_roi and hai-anh", "đã đụng vào tệp của kho"),
 ("doi-co-trong-tep-env", LUI, [(_APPLY, "    sed -i --follow-symlinks 's/^RUN_MIGRATIONS_ON_STARTUP=.*/RUN_MIGRATIONS_ON_STARTUP=false/' .env.production\n" + _APPLY)],
  "ve_tron_ban_cu_roi and hai-anh", "đã đụng vào tệp của kho"),
 ("hoi-git-status-lam-doi-index", LUI, [(_ANH_NEN, "    git status --short > /dev/null\n" + _ANH_NEN)],
  "ve_tron_ban_cu_roi and hai-anh", "đã đụng vào tệp của kho"),
 # --- Container tạo dở, marker, phép đo cuối
 ("khong-bo-container-tao-do", LUI, [(_GO_TAO_DO, "    true\n")], "dung_do_o_dau and moi-tao", "no healthcheck"),
 ("bo-ca-container-da-dung", LUI, [('    [ -n "$stuck" ] || return 0\n    CHANGED=1\n    # shellcheck disable=SC2086\n' + _GO_TAO_DO,
                                    '    "${COMPOSE[@]}" rm -f $APP_SERVICES nginx\n')], "container_da_dung_con_nguyen", "khong-co"),
 ("khong-hoi-duoc-tao-do-van-di-tiep", LUI, [('|| stop "không hỏi được Docker có container nào tạo dở"', "|| true")],
  "dung_truoc_khi_doi_gi and khong-hoi-duoc-container", "rc=0"),
 ("khong-bo-duoc-tao-do-van-di-tiep", LUI, [('|| stop "không bỏ được container tạo dở, xem lỗi Docker ở trên"', "|| true")],
  "da_bo_container_tao_do_roi_do and docker-tu-choi", "no healthcheck"),
 ("chi-don-khi-phai-doi-ban", LUI, [(_O_TRON_BAN, _O_TRON_BAN.replace("remove_created", "true"))], "da_o_tron_ban_van_bo", "rc=0"),
 ("da-bo-container-ma-noi-chua-doi-gi", LUI, [('    CHANGED=1\n    # shellcheck disable=SC2086\n    docker rm', '    # shellcheck disable=SC2086\n    docker rm')],
  "da_bo_container_tao_do_roi_do", "Lượt này CHƯA đổi gì."),
 ("marker-khong-can-phien-ban", LUI, [('versions == 1 && (version == "1" || version == "2") && ', "")], "hong_khuon_thi_ghi_lai and phien", "# deployed-sha"),
 ("so-ca-ma-container", LUI, [('= "running $(field "$service" 2 "$MARKER")" ] || return 0', '= "running $(field "$service" 2 "$MARKER")" ] && [ "$cid" = "$(field "$service" 3 "$MARKER")" ] || return 0')],
  "marker_giu_ma_container_cu", "preflight"),
 ("tin-rieng-marker", LUI, [('        [ "$(docker inspect -f \'{{.State.Status}} {{.Image}}\' "$cid")" = "running $(field "$service" 2 "$MARKER")" ] || return 0\n', "")],
  "marker_con_nguyen_ma_container", "rc=0"),
 ("duong-tat-khong-do-trang", LUI, [("if at_target; then\n", 'if [ "$(running_sha)" = "$TARGET" ] && { [ "$ACTION" = to-new ] || [ "$(running_flag)" = false ]; }; then\n')],
  "trang_web_hong_thi_sua", "rc=1"),
 ("bo-kiem-anh-nginx-rong", LUI, [('[ -n "$nginx_image" ] || stop', "true || stop")], "ban-ke-khong-co-nginx", "CHƯA XONG"),
 ("khong-danh-dau-da-doi-truoc-apply", LUI, [(_APPLY, _LENH_APPLY)], "dung_do_o_dau and do-khi-moi-thay-backend", "Lượt này CHƯA đổi gì."),
 ("chi-don-khi-da-o-tron-ban", LUI, [(_BAT_CSDL, "    databases_ready\n\n    # Step 2")], "dung_do_o_dau and moi-tao", "no healthcheck"),
 ("khong-do-lai-cuoi", LUI, [(_DONG_CUOI, "")], "dung_do_o_dau and ghi-marker-tra-0", "chưa xong mà báo xong"),
 ("doi-xong-khong-do-lai-trang", LUI, [("settled && at_target && steady_now ||", "settled && steady_now ||")], "dung_do_o_dau and ghi-marker-tra-0", "chưa xong mà báo xong"),
 ("danh-dau-da-doi-qua-som", LUI, [(_APPLY, _LENH_APPLY), (_PREFLIGHT, "    CHANGED=1\n" + _PREFLIGHT)],
  "dung_truoc_khi_doi_gi and anh-nen", "CHƯA XONG"),
 # --- Hai bản của một tag: đọc ở bản kê, không đọc ở HEAD
 ("lay-ban-moi-tu-head", LUI, [('NEW_SHA=$(field "# target-rev" 2 "$OLD_MANIFEST")', "NEW_SHA=$(git rev-parse HEAD)")],
  "head_sang_ban_khac and truoc-khi-lui", "sai tệp Compose"),
 ("to-new-lay-ban-moi-tu-head", LUI, [('else TARGET="$NEW_SHA"; fi', "else TARGET=$(git rev-parse HEAD); fi")],
  "head_sang_ban_khac and sau-khi-lui", "còn thiếu migration của bản"),
 ("lay-nginx-cua-ban-moi", LUI, [(_LAY_NGINX, _LAY_NGINX.replace("$TARGET", "$NEW_SHA"))], "ve_tron_ban_cu_roi and hai-anh", "G1: ảnh khác cây"),
 ("to-new-lay-nginx-cua-head", LUI, [(_LAY_NGINX, 'git archive "$([ "$ACTION" = to-new ] && echo HEAD || echo "$TARGET")" nginx/ | tar -x -C "$TREE"')],
  "head_sang_ban_khac and sau-khi-lui", "G1: ảnh khác cây"),
 ("bo-kiem-hai-commit", LUI, [('    git cat-file -e "$sha^{commit}" \\\n        || stop', "    true || stop")], "ban-ke-ghi-sha-la", "phải ghi hai commit"),
 ("chi-kiem-commit-ban-cu", LUI, [('for sha in "$OLD_SHA" "$NEW_SHA"; do', 'for sha in "$OLD_SHA"; do')],
  "ban-ke-ghi-sha-la-cho-ban-moi or ten_noi_giu_ban_moi", "phải ghi hai commit"),
 ("chi-kiem-commit-ban-moi", LUI, [('for sha in "$OLD_SHA" "$NEW_SHA"; do', 'for sha in "$NEW_SHA"; do')], "ban-ke-ghi-sha-la-cho-ban-cu", "phải ghi hai commit"),
 ("bo-kiem-hai-ban-giong-nhau", LUI, [('[ "$OLD_SHA" != "$NEW_SHA" ] || stop', "true || stop")], "tag-cua-luot-deploy-lai", "không có bản cũ nào để về"),
 ("may-o-ban-khac-van-di-tiep", LUI, [('*) stop "máy đang ở bản', '*) echo "máy đang ở bản')], "ban_khac_hai_ban_cua_tag", "rc=0"),
 # --- Giữ bản mới trước khi rời nó
 ("khong-giu-ban-moi", LUI, [("        keep_new\n", "        true\n")], "ve_tron_ban_cu_roi", "chưa lần nào giữ được"),
 ("co-ban-ke-roi-thi-khong-giu-lai", LUI, [("        keep_new\n", '        [ -f "$NEW_MANIFEST" ] || keep_new\n')],
  "lan_lui_sau_giu_anh", "dung-lai-backend"),
 ("giu-anh-container-dang-chay", LUI, [('        image=$(field "$service" 2 "$MARKER")\n        # Gạt',
                                         '        image=$(docker inspect -f "{{.Image}}" "$("${COMPOSE[@]}" ps -q "$service")")\n        # Gạt')],
  "marker_con_nguyen_ma_container", "cu-backend"),
 ("anh-nginx-chi-lay-theo-marker", LUI, [(_DUNG_NGINX, "            true\n")], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "không giữ được ảnh nginx"),
 ("dung-lai-anh-nginx-ma-khong-noi", LUI, [(_NOI_DUNG_NGINX, "")], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "đang dựng lại nó từ nginx/"),
 ("giu-anh-nginx-dang-chay-thay-cho-no", LUI, [(_DUNG_NGINX, _NGINX_THAY)], "nginx_da_bi_dung_lai and cay-ban-sau-anh-cu-da-mat", "G1: ảnh khác cây"),
 ("dung-lai-nginx-tu-head", LUI, [(_NGUON_NGINX, _NGUON_NGINX.replace("$NEW_SHA", "HEAD"))], "nginx_da_bi_dung_lai and cay-ban-sau-anh-cu-da-mat", "G1: ảnh khác cây"),
 ("dung-lai-nginx-tu-cay-rieng", LUI, [(_NGUON_NGINX, 'cp -r nginx "$dir/"')], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "G1: ảnh khác cây"),
 ("dung-lai-nginx-khong-don-nguon-cu", LUI, [('rm -rf -- "$dir" && mkdir -- "$dir" && git archive', 'mkdir -p -- "$dir" && git archive')], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "G1: ảnh khác cây"),
 ("dung-nginx-hong-van-di-tiep", LUI, [(_LENH_DUNG_NGINX, _LENH_DUNG_NGINX.replace("rc=1", "true"))], "khong_giu_duoc_ban_moi and nginx", "rc=0"),
 ("dung-lai-nginx-ngoai-thu-muc-cua-no", LUI, [('        && cd -- "$dir" || return 1\n', "        || return 1\n")], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "không giữ được ảnh nginx"),
 ("dung-lai-nginx-xong-khong-ve-kho", LUI, [('    cd -- "$repo" && return "$rc"\n', '    return "$rc"\n')], "nginx_da_bi_dung_lai and cay-ban-moi-anh-cu-da-mat", "scripts/rollback-preflight.sh: No such file or directory"),
 ("dung-lai-nginx-doi-tag-local", LUI, [("image: qlts-nginx:%s", "image: qlts-nginx:local"), ('"qlts-nginx:$NEW_TAG") || image=""', '"qlts-nginx:local") || image=""')],
  "nginx_da_bi_dung_lai and cay-ban-sau-anh-cu-da-mat", "lượt gạt cần hay deploy sau còn dùng tên ấy"),
 ("dung-lai-nginx-khong-qua-step", LUI, [(_LENH_DUNG_NGINX, _LENH_DUNG_NGINX.replace("step ", ""))], "treo_cung_tu_dung and dung-nginx", "Quá 3 giây"),
 ("luon-dung-lai-nginx", LUI, [(' && ! docker image inspect "$image" > /dev/null 2>&1; then', "; then")], "nginx_da_bi_dung_lai and anh-cu-con", "script-dung-nginx"),
 ("khong-giu-duoc-van-di-tiep", LUI, [('|| stop "không giữ được ảnh', '|| echo "không giữ được ảnh')], "khong_giu_duoc_ban_moi", "rc=0"),
 ("ghi-thang-vao-ban-ke", LUI, [('"$MARKER" > "$NEW_MANIFEST.part"', '"$MARKER" > "$NEW_MANIFEST"'), ('"$NEW_TAG" >> "$NEW_MANIFEST.part"', '"$NEW_TAG" >> "$NEW_MANIFEST"'),
                                 ('sync -- "$NEW_MANIFEST.part" && mv -- "$NEW_MANIFEST.part" "$NEW_MANIFEST" ||', 'sync -- "$NEW_MANIFEST" ||')],
  "khong_giu_duoc_ban_moi", "chưa lần nào giữ được ảnh"),
 ("khong-ghi-duoc-ban-ke-van-di-tiep", LUI, [('|| stop "không ghi được $NEW_MANIFEST"', '|| echo "không ghi được $NEW_MANIFEST"')], "dut_giua_luc_giu and ghi-ban-ke-do", "ops/last-switch"),
 ("bo-kiem-co-ban-ke-ban-moi", LUI, [('[ -f "$NEW_MANIFEST" ] || stop "chưa lần nào', 'true || stop "chưa lần nào')], "deploy_do_giua_chung", "chưa lần nào giữ được"),
 # --- Cây riêng: tệp Compose của bản mới, đúng tên cụm, CSDL để yên
 ("compose-lay-tren-dia", LUI, [(_LAY_COMPOSE, 'cp docker-compose.yml "$TREE/"')], "dang_do_trong_kho and tep-compose", "sai tệp Compose"),
 ("hoi-compose-bang-tep-cua-kho", LUI, [(_VAO_CAY, ""), (_PREFLIGHT, '    cd "$TREE"\n' + _PREFLIGHT)], "dang_do_trong_kho and tep-compose", "sai tệp Compose"),
 ("compose-cua-head", LUI, [(_LAY_COMPOSE, _LAY_COMPOSE.replace("$NEW_SHA", "HEAD"))], "head_sang_ban_khac and truoc-khi-lui", "sai tệp Compose"),
 ("compose-cua-ban-dich", LUI, [(_LAY_COMPOSE, _LAY_COMPOSE.replace("$NEW_SHA", "$TARGET"))], "ve_tron_ban_cu_roi and hai-anh", "sai tệp Compose"),
 ("cay-rieng-sai-ten-cum", LUI, [('TREE="$OPS/$OLD_TAG/${PWD##*/}"', 'TREE="$OPS/$OLD_TAG/tree"')], "ve_tron_ban_cu_roi and hai-anh", "sai cụm"),
 ("khong-chi-cho-git-cho-kho", LUI, [("export GIT_DIR\n", "")], "ve_tron_ban_cu_roi and hai-anh", "not a git repository"),
 ("chep-tep-env-ra-cay-rieng", LUI, [('ln -sfn -- "$PWD/.env.production" "$TREE/.env.production"', 'cp -- .env.production "$TREE/"')],
  "cay_rieng_chi_tro_toi", "is_symlink"),
 ("apply-lan-dau-dung-toi-csdl", LUI, [(_APPLY, _APPLY.replace(" --no-deps", ""))], "ve_tron_ban_cu_roi and hai-anh", "'postgres': 'running dung-lai'"),
 ("apply-lan-hai-dung-toi-csdl", LUI, [(_APPLY_2, _APPLY_2.replace(" --no-deps", ""))], "ve_tron_ban_cu_roi and hai-anh", "'postgres': 'running dung-lai'"),
 ("khong-bat-lai-csdl", LUI, [(_BAT_LAI, "")], "csdl_dang_dung and to-old", "đợi 30 giây mà postgres vẫn chưa trả lời được"),
 ("tro-lai-compose-up", LUI, _tro_lai_compose_up, "thieu_container_redis", "rc=0"),
 ("dem-ca-container-mot-lan-cua-csdl", LUI, [(_HOI_CSDL, _HOI_CSDL.replace("containers -aq False", '"${COMPOSE[@]}" ps -aq'))], "container_postgres_cua_lenh",
  "không bật lại được container postgres"),
 ("khong-doi-csdl-tra-loi", LUI, [(_DOI_CSDL, "")], "khong_tra_loi_duoc and redis", "rc=0"),
 ("hoi-csdl-mot-lan-khong-doi", LUI, [(_HAN_CSDL, _HAN_CSDL.replace('[ "$SECONDS" -lt "$deadline" ] || ', ""))], "csdl_dang_dung and to-old", "vẫn chưa trả lời được"),
 ("tim-csdl-sau-cac-buoc-ton-gio", LUI, [("declare -A DATABASE\nfor ", "declare -A DATABASE\ntim_csdl() { for "), ("    esac\ndone\n\n# marker_sha", "    esac\ndone; }\n\n# marker_sha"),
                                           ("deadline=$((SECONDS + DB_LIMIT))\n", "deadline=$((SECONDS + DB_LIMIT))\n    tim_csdl\n")],
  "thieu_container_redis and to-old", "phải biết trước các bước tốn thời gian"),
 ("khong-hoi-duoc-csdl-van-di-tiep", LUI, [(_HOI_CSDL, _HOI_CSDL.split(" || stop")[0] + " || true\n")], "khong-hoi-duoc-container-redis", "không có container redis"),
 ("hai-container-csdl-van-di-tiep", LUI, [("        *$'\\n'*) stop \"có hơn một container", "        khong-bao-gio) stop \"có hơn một container")], "hai-container-redis",
  "không bật lại được container redis"),
 ("da-o-tron-ban-thi-bo-qua-csdl", LUI, [(_O_TRON_BAN, _O_TRON_BAN.replace("    databases_ready\n", ""))], "csdl_dang_dung and da-o-tron-ban", "'postgres': 'exited goc'"),
 ("bat-lai-csdl-bang-cach-dung-lai", LUI, [(_BAT_LAI, _BAT_LAI.replace('docker start "${DATABASE[$service]}"', '"${COMPOSE[@]}" up -d --no-build --wait "$service"'))],
  "ve_tron_ban_cu_roi and hai-anh", "không đọc được mốc lược đồ của CSDL"),
 ("bat-lai-csdl-sau-khi-doi", LUI, [(_BAT_CSDL, _CHI_DON), (_APPLY, _APPLY.replace(_LENH_APPLY, "    databases_ready\n" + _LENH_APPLY))], "dung_truoc_khi_doi_gi and csdl-khong-len-redis", "CHƯA XONG"),
 # --- CSDL có đủ lược đồ cho bản đích không
 ("bo-chot-luoc-do", LUI, [(_XET_MOC, _XET_MOC.replace('"$head"', "khong-bao-gio-co"))], "csdl_da_khoi_phuc and nhay-kep", "rc=0"),
 ("da-o-tron-ban-thi-khong-hoi-luoc-do", LUI, [(_O_TRON_BAN, _O_TRON_BAN.replace("    databases_ready\n", _CSDL))], "csdl_da_khoi_phuc and nhay-kep", "rc=0"),
 ("chi-hoi-luoc-do-khi-da-o-tron-ban", LUI, [(_BAT_CSDL, _CSDL + _CHI_DON)], "csdl_da_khoi_phuc and nhay-kep", "rc=0"),
 ("chi-xet-moc-dau", LUI, [(_VONG_MOC, _VONG_MOC.replace("$at", "${at%%$'\\n'*}"))], "cu_hon_ca_ban_cu and hai-moc", "rc=0"),
 ("chi-doc-cha-tren-mot-dong", LUI, [("git grep -hEA3 ", "git grep -hE ")], "csdl_da_khoi_phuc and moi-cha-mot-dong", "rc=0"),
 ("chi-nhan-cha-trong-nhay-kep", LUI, [(_XET_MOC, _XET_MOC.replace("[\\\"\\']", '\\"'))], "csdl_da_khoi_phuc and nhay-don", "rc=0"),
 ("moc-la-mot-phan-cua-ten-khac", LUI, [(_XET_MOC, _XET_MOC.replace("[\\\"\\']", ""))], "ve_tron_ban_cu_roi and hai-anh", "CSDL đang ở mốc moc_moi, còn thiếu"),
 ("doc-cha-thieu-mot-dong", LUI, [("git grep -hEA3 ", "git grep -hEA2 ")], "csdl_da_khoi_phuc and moi-cha-mot-dong", "rc=0"),
 ("hoi-csdl-sau-khi-ghi-dau", LUI, [(_BAT_CSDL, _CHI_DON), (_GHI_LUOT, _GHI_LUOT + "    databases_ready\n")], "cu_hon_ca_ban_cu and mot-moc",
  "lượt bị từ chối mà vẫn thành lượt gần nhất"),
 ("khong-doc-duoc-moc-van-di-tiep", LUI, [('|| stop "không đọc được mốc lược đồ của CSDL', '|| return 0; : "')], "dung_truoc_khi_doi_gi and khong-doc-duoc-moc", "rc=0"),
 ("bang-moc-rong-van-di-tiep", LUI, [('&& [ -n "$at" ] \\\n        || stop "không đọc được mốc', '&& true \\\n        || stop "không đọc được mốc')], "dung_truoc_khi_doi_gi and bang-moc", "rc=0"),
 ("khoi-phuc-do-ma-tuong-xong", LUI, [(" WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)", "")], "ve_tron_ban_cu_roi and hai-anh", "psql giả không biết"),
 ("co-mot-khoa-ngoai-la-tuong-xong", LUI, [("WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)", "WHERE EXISTS (SELECT FROM pg_constraint WHERE confrelid <> 0)")], "ve_tron_ban_cu_roi and hai-anh", "psql giả không biết"),
 ("khong-doc-duoc-moc-thi-xui-khoi-phuc", LUI, [("Chưa ai khôi phục nó thì đừng khôi phục: xem lỗi ở trên rồi chạy lại đúng lệnh này. ", "")], "dung_truoc_khi_doi_gi and khong-doc-duoc-moc",
  "Chưa ai khôi phục nó thì đừng khôi phục"),
 ("khong-doc-duoc-migration-van-di-tiep", LUI, [('|| stop "không đọc được các migration của bản $TARGET từ git"', "|| return 0")],
  "dung_truoc_khi_doi_gi and khong-doc-duoc-migration", "rc=0"),
 ("migration-cua-head", LUI, [('"$TARGET" -- Backend_FastAPI', "HEAD -- Backend_FastAPI")], "head_sang_ban_khac and truoc-khi-lui", "còn thiếu migration của bản"),
 ("luon-xet-migration-cua-ban-moi", LUI, [('"$TARGET" -- Backend_FastAPI', '"$NEW_SHA" -- Backend_FastAPI')], "csdl_da_khoi_phuc and nhay-kep", "còn thiếu migration của bản"),
 ("ten-csdl-lay-tu-may-chu", LUI, [(_LENH_PSQL, _LENH_PSQL_MAY_CHU)], "ve_tron_ban_cu_roi and hai-anh", "psql giả không biết"),
 # --- Lượt gần nhất đụng tới máy
 ("cung-hai-ban-van-coi-la-luot-khac", LUI, [(_KHAC_HAI_BAN, '"$OLD_TAG" != "$latest"')], "may_do_dang_thi_tag_nao", "chỉ nhận tag của lượt gần nhất"),
 ("so-qua-it-chu-cua-ten-tag", LUI, [(_KHAC_HAI_BAN, '"${OLD_TAG%%-*}" != "${latest%%-*}"')], "sau_bo_do_thi_chi_nhan and migration and to-old", "rc=0"),
 ("so-tag-chi-ban-moi", LUI, [(_KHAC_HAI_BAN, '"${OLD_TAG%%-from-*}" != "${latest%%-from-*}"')], "khac_ban_cu_thi_la_hai_luot", "rc=0"),
 ("khong-xet-luot-gan-nhat", LUI, [(_XET_LUOT, "        true || stop")], "sau_bo_do_thi_chi_nhan and migration and to-old", "rc=0"),
 ("chi-xet-luot-gan-nhat-khi-lui", LUI, [(_KHAC_HAI_BAN, '"$ACTION" = to-old ] && [ ' + _KHAC_HAI_BAN)], "sau_bo_do_thi_chi_nhan and to-new", "rc=0"),
 ("chi-nhan-tag-moi-nhat", LUI, [(_XET_LUOT, "        false || stop")], "chua_dung_gi_toi_may and tron", "chỉ nhận tag của lượt gần nhất"),
 ("marker-hong-khuon-van-tin", LUI, [(_XET_LUOT, _XET_LUOT.replace('[ -n "$at" ] && intact', "intact"))], "marker-hong-khuon-to-old", "rc=0"),
 ("may-nguyen-ma-khong-xet-da-dung", LUI, [(_DUNG_ANH, '*" $(field "$service" 2 "$MARKER")")')], "sau_bo_do_thi_chi_nhan and migration and to-old", "rc=0"),
 ("may-nguyen-ma-khong-xet-anh", LUI, [(_DUNG_ANH, '"running "* | "restarting "*)')], "da-thay-backend-to-old", "rc=0"),
 ("chet-lap-la-khong-nguyen", LUI, [(_DUNG_ANH, '"running $(field "$service" 2 "$MARKER")")')], "chua_dung_gi_toi_may and chet-lap", "chỉ nhận tag của lượt gần nhất"),
 ("may-nguyen-chi-xet-backend", LUI, [(_VONG_NGUYEN, _VONG_NGUYEN.replace("$APP_SERVICES", "backend"))], "chi-mot-dich-vu-bi-dung", "rc=0"),
 ("may-nguyen-xet-ca-nginx", LUI, [(_VONG_NGUYEN, _VONG_NGUYEN.replace("$APP_SERVICES", "$APP_SERVICES nginx"))], "chua_dung_gi_toi_may and gat-can",
  "chỉ nhận tag của lượt gần nhất"),
 ("may-nguyen-bo-sot-container-tao-do", LUI, [(_HOI_CONTAINER, _HOI_CONTAINER.replace("-aq", "-q"))], "container-moi-tao-chua-chay", "rc=0"),
 ("mat-container-van-la-nguyen", LUI, [('        [ -n "$cids" ] || return 1\n', '        [ -n "$cids" ] || continue\n')], "mat-container-to-old", "rc=0"),
 ("may-nguyen-dem-ca-lenh-mot-lan", LUI, [(_HOI_CONTAINER, 'cids=$("${COMPOSE[@]}" ps -aq "$service")')], "chua_dung_gi_toi_may and mot-lan",
  "chỉ nhận tag của lượt gần nhất"),
 ("khong-loc-theo-cum", LUI, [('--filter "label=com.docker.compose.project=$PROJECT" ', "")], "chua_dung_gi_toi_may and cum-khac", "có hơn một container postgres"),
 ("docker-loi-thi-coi-la-nguyen", LUI, [(_HOI_NGUYEN, _HOI_NGUYEN.split(" || stop")[0] + " || continue\n")],
  "dung_truoc_khi_doi_gi and may-con-nguyen", "rc=0"),
 ("khong-doc-duoc-ten-cum-van-di-tiep", LUI, [('|| stop "không đọc được tên cụm Compose"', "|| true")], "dung_truoc_khi_doi_gi and ten-cum", "rc=0"),
 ("luot-gan-nhat-theo-ten-tag", LUI, [(_GIO_VA_TAG, _GIO_VA_TAG.replace("${tag##*-}", "$tag"))], "sau_bo_do_thi_chi_nhan and migration and to-old", "rc=0"),
 ("luot-gan-nhat-theo-gio-sua-tep", LUI, [(_GIO_VA_TAG, _GIO_VA_TAG.replace("${tag##*-}", '$(date -u -r "$manifest" +%Y%m%dT%H%M%SZ)'))],
  "sau_bo_do_thi_chi_nhan and migration and to-old", "rc=0"),
 ("bo-qua-luot-doi-ban", LUI, [(_DOC_LUOT, "")], "dut_o_chang_hai", "rc=0"),
 ("luot-doi-ban-luon-thang", LUI, [(_DOC_LUOT, _DOC_LUOT.replace('echo "$at', 'echo "9$at'))],
  "sau_bo_do_thi_chi_nhan and to-new", "rc=0"),
 ("tinh-ca-luot-deploy-lai", LUI, [('[ "${tag:4:8}" = "${tag:18:8}" ] || printf', "printf")], "deploy_lai_dung_ban", "chỉ nhận tag của lượt gần nhất"),
 ("don-container-tao-do-sau-khi-ghi-dau", LUI, [(_BAT_CSDL, "    databases_ready\n\n    # Step 2"), (_GHI_LUOT, _GHI_LUOT + "    remove_created\n")],
  "dung_truoc_khi_doi_gi and khong-hoi-duoc-container-tao-do", "lượt bị từ chối mà vẫn thành lượt gần nhất"),
 ("khong-ghi-luot-doi-ban", LUI, [(_GHI_LUOT, "")], "dut_o_chang_hai", "rc=0"),
 ("ghi-luot-doi-ban-khi-da-xong", LUI, [(_GHI_LUOT, ""), (_APPLY, _APPLY + _GHI_LUOT)], "dut_o_chang_hai and chet", "rc=0"),
 ("khong-ghi-duoc-luot-doi-ban-van-di-tiep", LUI, [('|| stop "không ghi được $LAST_SWITCH"', "|| true")], "dung_truoc_khi_doi_gi and khong-ghi-duoc-luot-doi-ban", "rc=0"),
 ("ghi-thang-len-dau-cua-luot-truoc", LUI, [(_GHI_LUOT, _GHI_LUOT.replace('" > "$LAST_SWITCH.part" && sync -- "$LAST_SWITCH.part" && mv -T -- "$LAST_SWITCH.part" "$LAST_SWITCH" ',
                                                                            '" > "$LAST_SWITCH" && sync -- "$LAST_SWITCH" '))], "dau_cua_luot_truoc_con_nguyen", "20260101T220000Z"),
 ("doi-hoi-tag-da-bi-don", LUI, [(_DOC_LUOT, _DOC_LUOT.replace(' && [ -f "$OPS/$tag/rollback_manifest_$tag.txt" ]', ""))], "dau_cua_luot_doi_ban_truoc and da-bi-don",
  "chỉ nhận tag của lượt gần nhất"),
 ("khong-nhac-con-luot-sau", LUI, [(_NHAC_LUOT_SAU, "    fi\n")], "chua_dung_gi_toi_may and tron", "người trực phải được nhắc"),
 ("lan-nao-cung-nhac-con-luot-sau", LUI, [(_NHAC_LUOT_SAU, "    fi\n" + _NHAC_LUOT_SAU.replace("    fi\n", ""))], "deploy_lai_dung_ban", "Sau tag này còn lượt"),
 ("so-8-1-khong-de-dau", SO, [(_DAU_8_1, "")], "sau_8_1_thi_nhan", "phải để dấu"),
 ("so-8-1-de-dau-sau-khi-khoi-phuc", SO, [(_DAU_8_1, ""), ("# Step 4: Deploy old images", _DAU_8_1 + "# Step 4: Deploy old images")], "sau_8_1_thi_nhan", "phải để dấu"),
 ("so-8-1-tag-rong-van-ghi-dau", SO, [(_DAU_8_1, _DAU_8_1.replace("${QLTS_ROLLBACK_TAG:?}", "$QLTS_ROLLBACK_TAG"))], "sau_8_1_thi_nhan", "cửa sổ mới chưa export tag"),
 ("script-doi-cau-ma-so-khong-theo", LUI, [("còn thiếu migration của bản $TARGET. Muốn", "chưa có migration của bản $TARGET. Muốn")], "loi_bao_nao_duoc_giai_thich", "script không in câu nào như vậy"),
 ("so-8-1-khoi-phuc-ngoai-giao-dich", SO, [(_STEP_3, _STEP_3.replace("BEGIN; ", ""))], "khoi_phuc_csdl_cua_8_1 and tron", "lệnh mở đầu"),
 ("so-8-1-quen-don-luoc-do", SO, [(_STEP_3, _STEP_3.replace(" DROP SCHEMA public CASCADE; CREATE SCHEMA public;", ""))], "khoi_phuc_csdl_cua_8_1 and tron", "lệnh mở đầu"),
 ("so-8-1-doi-khoa-mai", SO, [(_STEP_3, _STEP_3.replace("SET lock_timeout = 60000; ", ""))], "khoi_phuc_csdl_cua_8_1 and tron", "lệnh mở đầu"),
 ("so-8-1-sql-cut-van-commit", SO, [(_STEP_3, _STEP_3.replace('[[ "$(tail -n 10 "$BAN_SAO")" == *"PostgreSQL database dump complete"* ]] && cat', "cat"))],
  "khoi_phuc_csdl_cua_8_1 and sql-cut", "CSDL nhận: 'ban sao\\nCOMMENT ON DATABASE"),
 ("so-8-1-sql-chi-nhin-dong-chot", SO, [(_STEP_3, _STEP_3.replace("tail -n 10", "tail -n 1"))], "khoi_phuc_csdl_cua_8_1 and sql-tron", "CSDL nhận: ''"),
 ("so-8-1-sql-nhin-ba-dong-cuoi", SO, [(_STEP_3, _STEP_3.replace("tail -n 10", "tail -n 3"))], "khoi_phuc_csdl_cua_8_1 and sql-tron", "CSDL nhận: ''"),
 ("so-8-1-thieu-tep-env", SO, [(_STEP_3, _STEP_3.replace(" --env-file .env.production", ""))], "khoi_phuc_csdl_cua_8_1 and tron", "docker giả không biết lệnh này"),
 ("deploy-di-tiep-quen-dan-lay-tep-luot-dau", DEPLOY, [('    [ "${_DCG_DI_TIEP:-0}" = "1" ] && warn "  ⚠ lượt này ĐI TIẾP từ', '    false && warn "  ⚠ lượt này ĐI TIẾP từ')],
  "di_tiep_lai_do_o_migration", "không dặn lấy tệp của lượt đỏ ĐẦU TIÊN", _T3),
 ("deploy-luot-thuong-cung-dan-lay-tep-luot-khac", DEPLOY, [('    [ "${_DCG_DI_TIEP:-0}" = "1" ] && warn "  ⚠ lượt này ĐI TIẾP từ', '    warn "  ⚠ lượt này ĐI TIẾP từ')],
  "huong_dan_doi_soat_noi_moc", "lượt thường mà dặn lấy tệp của lượt khác", _T3),
 ("deploy-buoc-4-quen-xet-moc", DEPLOY, [("Mốc trong bảng alembic_version phải có trong mã cũ (", "Xem thêm (")],
  "huong_dan_doi_soat_noi_moc", "mở lại mã cũ trên mốc nó không biết", _T3),
 ("deploy-doi-so-lai-van-tay", DEPLOY, [("(d) khối ấy in KHÔI PHỤC XONG là CSDL đã đúng như bản sao: làm bước 4.", "(d) so lại vân tay, CHỈ KHI KHỚP mới làm bước 4.")],
  "huong_dan_doi_soat_noi_moc", "đòi so lại vân tay thì không bao giờ", _T3),
 ("so-8-1-loai-tep-la-van-commit", SO, [(_STEP_3, _STEP_3.replace(">&2; false ;;", ">&2 ;;"))], "khoi_phuc_csdl_cua_8_1 and loai-tep-la", "CSDL nhận: 'COMMENT ON DATABASE"),
 ("so-8-1-doc-dut-van-commit", SO, [(_STEP_3, _STEP_3.replace("esac && echo", "esac; echo"))], "khoi_phuc_csdl_cua_8_1 and doc-ban-sao-dut", "CSDL nhận: 'ban sao\\nCOMMENT ON DATABASE"),
 ("so-8-1-bo-pipefail", SO, [(_STEP_3, _STEP_3.replace("set -o pipefail", "true"))], "khoi_phuc_csdl_cua_8_1 and doc-ban-sao-dut", "rc=0"),
 ("so-8-1-loi-sql-van-chay-tiep", SO, [(_STEP_3, _STEP_3.replace(" -v ON_ERROR_STOP=1", ""))], "khoi_phuc_csdl_cua_8_1 and tron", "docker giả không biết lệnh này"),
 ("so-8-1-khong-lay-khoa", SO, [(_KHOA_STEP_3[0], _KHOA_STEP_3[0].replace(_KHOA_STEP_3[1], ""))], "lay_khoa_bang_dung_dong", "_lenh_dau(_step_3_cua_8_1()) == _lenh_dau(step_0)"),
 ("so-8-1-khoa-ban-van-di-tiep", SO, [(_KHOA_STEP_3[0], _KHOA_STEP_3[0].replace("exit 1; }", "}"))], "khoa_ban_thi_buoc_khoi_phuc", "rc=0"),
 ("so-8-1-khong-ghi-dau", SO, [(_GHI_DAU, 'echo "COMMIT;"')], "lenh_khoi_phuc_do_thi_hoi and mat-ket-noi-sau-commit", _CON_NGUYEN),
 ("so-8-1-ghi-dau-sau-commit", SO, [(_GHI_DAU, _GHI_DAU.replace("; COMMIT;", ";").replace("COMMENT ON", "COMMIT; COMMENT ON"))], "lenh_khoi_phuc_do_thi_hoi and mat-ket-noi-sau-commit", _CON_NGUYEN),
 ("so-8-1-dau-khong-rieng-tung-luot", SO, [("phải đợi nó hết.\nDAU=khoi-phuc-$(date +%s%N)\n", "phải đợi nó hết.\nDAU=khoi-phuc-1\n")], "khong_nhan_dau_cua_lan_truoc", "CHƯA BẮT ĐẦU"),
 ("so-8-1-khong-xem-luot-truoc", SO, [(_CHUA_BAT_DAU, "")], "chua_chac_luot_khoi_phuc_truoc and phien", "KHÔI PHỤC XONG"),
 ("so-8-1-luot-truoc-con-chay-van-bat-dau", SO, [(_CHUA_BAT_DAU, _CHUA_BAT_DAU.replace('[ "$(eval "$HOI")" = nguyen ]', '[[ "$(eval "$HOI")" == *nguyen ]]'))], "chua_chac_luot_khoi_phuc_truoc and phien", "KHÔI PHỤC XONG"),
 ("so-8-1-khong-hoi-duoc-van-bat-dau", SO, [(_CHUA_BAT_DAU, _CHUA_BAT_DAU.replace('[ "$(eval "$HOI")" = nguyen ]', '[[ "$(eval "$HOI")" != dang-chay* ]]'))], "chua_chac_luot_khoi_phuc_truoc and khong-hoi-duoc", "KHÔI PHỤC"),
 ("so-8-1-bao-chua-bat-dau-roi-van-chay", SO, [(_CHUA_BAT_DAU, _CHUA_BAT_DAU.replace("exit 1; }", "}"))], "chua_chac_luot_khoi_phuc_truoc and phien", "KHÔI PHỤC XONG"),
 ("so-8-1-phien-khong-mang-dau", SO, [(_STEP_3, _STEP_3.replace(' -e PGAPPNAME="$DAU"', ""))], "khoi_phuc_csdl_cua_8_1 and tron", "docker giả không biết lệnh này"),
 ("so-8-1-khong-hoi-phien-con-chay", SO, [(_HOI_PHIEN, " \\\n")], "lenh_khoi_phuc_do_thi_hoi and phien-con-chay-roi-commit", _CON_NGUYEN),
 ("so-8-1-hoi-dau-truoc-roi-moi-hoi-phien", SO, [(_HOI_PHIEN + _HOI_DAU, " " + _HOI_DAU + " \\\n" + _HOI_PHIEN[1:-3])], "lenh_khoi_phuc_do_thi_hoi and phien-con-chay-roi-commit", _CON_NGUYEN),
 ("so-8-1-hoi-loi-van-noi-con-nguyen", SO, [('[ "$TRA_LOI" != nguyen ]', '[ -n "$TRA_LOI" ]')], "lenh_khoi_phuc_do_thi_hoi and postgres-tat", _CON_NGUYEN),
 ("so-8-1-phien-con-chay-van-noi-con-nguyen", SO, [('[ "$TRA_LOI" != nguyen ]', '[[ "$TRA_LOI" != *nguyen ]]')], "lenh_khoi_phuc_do_thi_hoi and phien-con-chay-roi-commit", _CON_NGUYEN),
 ("so-8-1-het-han-doi-thi-noi-con-nguyen", SO, [("CHƯA BIẾT đã khôi phục hay chưa:", _CON_NGUYEN + ":")], "lenh_khoi_phuc_do_thi_hoi and phien-chay-mai", _CON_NGUYEN),
 ("so-8-1-hoi-mai-khong-han", SO, [('        [ "$SECONDS" -lt "$HAN" ] || {', "        true || {")], "lenh_khoi_phuc_do_thi_hoi and postgres-tat", "TimeoutExpired"),
 ("so-8-1-cau-hoi-lai-dua-vao-bien", SO, [(_HOI_DAU, _HOI_DAU.replace("'$DAU'", "'\\$DAU'"))], "lenh_khoi_phuc_do_thi_hoi and postgres-tat", "phải chạy được trong một cửa sổ khác"),
 ("so-8-1-cau-hoi-lai-quen-thu-muc", SO, [('HOI="(cd $PWD && timeout', 'HOI="(timeout')], "lenh_khoi_phuc_do_thi_hoi and postgres-tat", "phải chạy được trong một cửa sổ khác"),
 ("so-8-1-chua-biet-ma-khong-in-cau-hoi", SO, [('; echo "$HOI"; exit 1; }', "; exit 1; }")], "lenh_khoi_phuc_do_thi_hoi and postgres-tat", "phải chạy được trong một cửa sổ khác"),
 ("so-5-5-quen-ghi-dau", SO, [('''echo "COMMENT ON DATABASE \\"${STAGING_DB}\\" IS '$DAU'; COMMIT;"''', 'echo "COMMIT;"')], "dien_tap_khoi_phuc_o_5_5", "len(lenh) == 4"),
 ("deploy-lenh-di-tiep-thieu-co-g2", DEPLOY, [(_CO_G2 + _DI_TIEP, _DI_TIEP)], "trap_in_dung_lenh_di_tiep", "giao diện sắp lên đòi hợp đồng menu 3 nhưng backend KHÔNG chạy để kiểm", _T3),
 ("deploy-lenh-di-tiep-co-g2-sai-gia-tri", DEPLOY, [(_CO_G2 + _DI_TIEP, _CO_G2.replace("true", "1") + _DI_TIEP)], "trap_in_dung_lenh_di_tiep", "giao diện sắp lên đòi hợp đồng menu 3 nhưng backend KHÔNG chạy để kiểm", _T3),
 ("deploy-quen-dan-giu-khoa", DEPLOY, [(_DAN_KHOA, "")], "dan_giu_khoa", "không đưa lệnh lấy khoá", _T3),
 ("deploy-dan-giu-khoa-qua-muon", DEPLOY, [(_DAN_KHOA, ""), ('nên lược đồ đúng vẫn báo lệch."\n', 'nên lược đồ đúng vẫn báo lệch."\n' + _DAN_KHOA)], "dan_giu_khoa", "phải dặn trước bước 4", _T3),
 ("deploy-khoa-ban-van-di-tiep", DEPLOY, [(_DAN_KHOA, _DAN_KHOA.replace("exit 1; }", "}"))], "dan_giu_khoa", "khoá bận mà vẫn đi tiếp", _T3),
 ("deploy-khoa-ghi-cung-duong-dan", DEPLOY, [(_DAN_KHOA, _DAN_KHOA.replace("$_KHOA_DEPLOY", "/run/lock/qlts-deploy.lock"))], "dan_giu_khoa", "không phải khoá mà lượt này dùng", _T3),
 ("deploy-van-hua-do-o-dau-cung-nguyen", DEPLOY, [("và tự nói CSDL đã khôi phục xong hay còn nguyên", "đỏ ở đâu CSDL cũng nguyên như trước")], "huong_dan_doi_soat_noi_moc", "hứa CSDL còn nguyên khi chưa hỏi", _T3),
 ("deploy-g3-do-bo-qua-buoc-lay-khoa", DEPLOY, [("thì theo RUNBOOK §8.1, làm đủ từ Step 0: ", "thì theo RUNBOOK §8.1, làm từ Step 2: ")], "chi_dan_vao_8_1", "'2'"),
 ("deploy-g3-do-khong-noi-tu-buoc-nao", DEPLOY, [("thì theo RUNBOOK §8.1, làm đủ từ Step 0: ", "thì theo RUNBOOK §8.1: ")], "chi_dan_vao_8_1", "không nói bước nào"),
 ("deploy-g3-do-dua-thang-lenh-thay-container", DEPLOY, [("thì một lượt khác thay container giữa chừng được.\"\n", "thì một lượt khác thay container giữa chừng được.\"\n    warn \"   Lệnh thay container: bash scripts/rollback-up.sh apply\"\n")],
  "chi_dan_vao_8_1", "đừng đưa thẳng lệnh ấy"),
 ("deploy-dan-vao-buoc-khong-lay-khoa", DEPLOY, [("khối lệnh ở RUNBOOK §8.1 Step 3", "khối lệnh ở RUNBOOK §8.1 Step 4")], "chi_dan_vao_8_1", "'4'"),
 ("so-8-1-do-van-di-tiep", SO, [('thì bản sao .sql bị cụt"; exit 1; }', 'thì bản sao .sql bị cụt"; break; }')], "khoi_phuc_csdl_cua_8_1 and csdl-bao-loi", "rc=0"),
 ("so-5-5-dien-tap-lenh-khac", SO, [("        -U ${DB_USER} -d ${STAGING_DB} > /dev/null\n", "        -1 -U ${DB_USER} -d ${STAGING_DB} > /dev/null\n")], "dien_tap_khoi_phuc_o_5_5", "len(lenh) == 4"),
 ("so-8-5-quen-doi-ten-marker", SO, [("thì chạy `mv /opt/qlts-ops/rollback/last-deploy.marker{,.stale-tay}` và hai lệnh ở gạch trên", "thì chạy hai lệnh ở gạch trên")],
  "ve_truoc_ca_hai_ban", "sổ không còn lối ra cho ca này"),
 ("so-chuyen-tag-ma-quen-export", SO, [('`export QLTS_ROLLBACK_TAG="<tag cũ hơn>"` và `echo', '`echo')], "lenh_trong_so_mo_duong", "không còn hai lệnh"),
 # --- Migration của lượt deploy đứt còn chạy
 ("khong-xet-migration-con-chay", LUI, [('[ -z "$oneoff" ] || stop', "true || stop")], "migration_cua_luot_deploy", "rc=0"),
 ("chi-xet-migration-khi-lui", LUI, [('[ -z "$oneoff" ] || stop', '[ "$ACTION" = to-new ] || [ -z "$oneoff" ] || stop')], "migration_cua_luot_deploy and to-new", "rc=0"),
 ("migration-xong-roi-van-cho", LUI, [("containers '--format={{.Names}}: {{.Command}}, {{.RunningFor}}' True backend", "containers -aq True backend")], "migration_cua_luot_deploy",
  "backend còn lệnh chạy một lần: mot-lan"),
 ("cat-cut-lenh-dang-chay", LUI, [(" --no-trunc", "")], "migration_cua_luot_deploy", "docker-entrypo…"),
 ("khong-noi-lenh-nao-dang-chay", LUI, [("containers '--format={{.Names}}: {{.Command}}, {{.RunningFor}}' True backend", "containers -q True backend")], "migration_cua_luot_deploy",
  "backend còn lệnh chạy một lần: mot-lan"),
 ("khong-hoi-duoc-migration-van-di-tiep", LUI, [('|| stop "không hỏi được Docker có migration nào còn chạy"', "|| true")],
  "dung_truoc_khi_doi_gi and khong-hoi-duoc-migration", "rc=0"),
 ("khong-bao-truoc-la-khong-ve-lai-duoc", LUI, [(_BAO_TRUOC, "elif false; then")], "bao_truoc_va_khong_xui", "Không giữ được ảnh"),
 ("lan-nao-cung-bao-khong-ve-lai-duoc", LUI, [(_BAO_TRUOC, _BAO_TRUOC.replace(' && [ ! -f "$NEW_MANIFEST" ]', ""))],
  "ban_cu_khong_len_noi", "Không giữ được ảnh của bản mới, vì marker"),
 ("luon-xui-chay-to-new", LUI, [('    if [ -f "$NEW_MANIFEST" ]; then\n', "    if true; then\n")], "bao_truoc_va_khong_xui", "Từ đây chỉ chạy được to-old"),
 ("khong-bao-gio-chi-to-new", LUI, [('    if [ -f "$NEW_MANIFEST" ]; then\n', "    if false; then\n")], "ban_cu_khong_len_noi", "muốn ở bản mới thì chạy to-new"),
 ("quen-nhac-chi-con-to-old", LUI, [(" CSDL đã khôi phục theo §8.1 thì chỉ còn to-old.", "")], "ban_cu_khong_len_noi", "thì chỉ còn to-old"),
 # --- Cửa sổ lệnh của người trực
 ("khong-nhan-ra-chinh-cua-so-lenh", LUI, [('        [ "$pid" != "$PPID" ] || stop', "        true || stop")], "chinh_cua_so_lenh", "chính cửa sổ lệnh này"),
 ("xet-tag-sau-khi-lay-khoa", LUI, [('exec 9>> "$LOCK"\nflock -n 9 || lock_busy\n', ""),
                                      ('OLD_TAG="${QLTS_ROLLBACK_TAG:-}"\n', 'exec 9>> "$LOCK"\nflock -n 9 || lock_busy\nOLD_TAG="${QLTS_ROLLBACK_TAG:-}"\n')],
  "quen_export_tag", "Lượt này CHƯA đổi gì."),
 # --- Kế hoạch lập lại mỗi lượt
 ("khong-xoa-ke-hoach-cu", LUI, [('rm -f -- "$plan" "$plan.sha256" && ', "")], "ke_hoach_do_cua_luot_truoc", "rc=1"),
 ("chi-xoa-tep-ke-hoach", LUI, [('rm -f -- "$plan" "$plan.sha256" && ', 'rm -f -- "$plan" && ')], "ke_hoach_do_cua_luot_truoc and chi-con-niem-phong", "rc=1"),
 ("chi-xoa-niem-phong", LUI, [('rm -f -- "$plan" "$plan.sha256" && ', 'rm -f -- "$plan.sha256" && ')], "ke_hoach_do_cua_luot_truoc and chua-kip", "rc=1"),
 # --- Bốn dịch vụ ứng dụng phải chạy liền được một lúc
 ("dang-chay-la-du", LUI, [(_XET_LAU, " || return 1")], "chet_lap or vua_len_thi_doi", "rc=0"),
 ("chi-xet-dich-vu-co-healthcheck", LUI, [('    for service in $APP_SERVICES; do\n        WHY=', '    for service in backend frontend; do\n        WHY=')], "chet_lap", "rc=0"),
 ("chi-hoi-mot-lan-khong-doi", LUI, [('[ "$SECONDS" -lt "$deadline" ] || return 1', "return 1")], "khoi_dong_lai_trong_luc_doi", "không chạy liền được 6 giây"),
 ("doi-mai-khong-dung", LUI, [('        [ "$SECONDS" -lt "$deadline" ] || return 1\n', "")], "chet_lap and beat and to-old", "TimeoutExpired"),
 ("do-lan-luot-tung-dich-vu", LUI, _do_lan_luot, "khoi_dong_lai_trong_luc_doi", "báo xong mà chưa thấy ['celery-worker'] chạy liền"),
 ("bo-lan-do-cuoi", LUI, [(_DONG_CUOI, _DONG_CUOI.replace(" && steady_now", ""))], "khoi_dong_lai_trong_luc_do_trang_web", "rc=0"),
 ("bo-lan-do-cuoi-khi-ve-ban-moi", LUI, [(_DONG_CUOI, _DONG_CUOI.replace("steady_now", '{ [ "$ACTION" = to-new ] || steady_now; }'))],
  "khoi_dong_lai_trong_luc_do_trang_web", "rc=0"),
 ("nguong-0-khi-ve-ban-moi", LUI, [(_NGUONG, _NGUONG.replace('"$STEADY"', '"$([ "$ACTION" = to-new ] && echo 0 || echo "$STEADY")"'))], "chet_lap and to-new", "rc=0"),
 ("nguong-0-khi-ve-ban-cu", LUI, [(_NGUONG, _NGUONG.replace('"$STEADY"', '"$([ "$ACTION" = to-old ] && echo 0 || echo "$STEADY")"'))], "chet_lap and to-old", "rc=0"),
 ("tinh-ca-luc-docker-chua-tra-loi", LUI, [(_NGUONG, _NGUONG.replace("now -", "$(date +%s) -"))], "chet_lap", "rc=0"),
 # --- Ctrl-C khi đầu ra đi qua `| tee`
 ("ctrl-c-chet-theo-tee", LUI, [("trap '' INT TERM PIPE #", "trap '' INT TERM #")], "qua_tee", "còn giữ khoá"),
 ("ctrl-c-dung-o-cau-bao", LUI, [('tối đa $STEP_GRACE giây" >&2 || true\n        kill', 'tối đa $STEP_GRACE giây" >&2\n        kill')], "qua_tee", "còn giữ khoá"),
]

# Nạp vào pytest con: mọi lần đọc hai tệp này trả bản đã phá, không ghi gì vào cây mã. Compose thật mở tệp theo đường dẫn chứ không
# đọc qua Python, nên lệnh `docker compose -f <tệp>` cũng được trỏ sang bản đã phá.
_CHEN = '''import os, subprocess
from pathlib import Path
_that, _thay = Path.read_text, dict(x.split("=", 1) for x in os.environ["PHA"].split("|"))
def _doc(self, *a, **k):
    return _that(Path(_thay.get(str(self), self)), *a, **k)
Path.read_text = _doc
_chay_that = subprocess.run
def _chay(lenh, *a, **k):
    if isinstance(lenh, list) and lenh[:2] == ["docker", "compose"]:
        lenh = [_thay.get(x, x) for x in lenh]
    return _chay_that(lenh, *a, **k)
subprocess.run = _chay
'''


def _pha(ten, tep, thay):
    s = _NGUON[tep]
    if callable(thay):
        s = thay(s)
    else:
        for cu, moi in thay:
            assert s.count(cu) == 1, f"{ten}: chuỗi phải thấy đúng một lần, thấy {s.count(cu)}: {cu!r}"
            s = s.replace(cu, moi)
    assert s != _NGUON[tep], f"{ten}: CHƯA PHÁ"
    return s


def _chay(thay: dict[str, str], loc: str, tep_ca: str):
    with tempfile.TemporaryDirectory() as tam:
        tam = Path(tam)
        for ten, than in thay.items():
            (tam / Path(ten).name).write_text(than, encoding="utf-8", newline="\n")
        (tam / "chen_script.py").write_text(_CHEN, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "pytest", tep_ca, "--noconftest", "-p", "chen_script", "-p", "no:cacheprovider", "-q", "--tb=short",
             "--timeout=300", "-k", loc], cwd=_BE, capture_output=True, text=True, timeout=900,
            env={**os.environ, "PHA": "|".join(f"{_GOC / t}={tam / Path(t).name}" for t in thay), "PYTHONPATH": f"{tam}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"})


def _mot(b):
    ten, tep, thay, loc, vi, *tep_ca = b
    try:
        kq = _chay({tep: _pha(ten, tep, thay)}, loc, tep_ca[0] if tep_ca else _T1)
    except Exception as e:  # noqa: BLE001 — một bản phá viết sai không được che các bản còn lại
        return ten, "BAN PHA HONG", "?", [], repr(e)[:2000]
    do = sorted(set(re.findall(r"^FAILED \S+::(\S+)", kq.stdout, re.M)))
    tong = (re.findall(r"^.*(?:passed|failed|error).* in .*$", kq.stdout, re.M) or ["?"])[-1]
    if kq.returncode != 1 or not do:
        return ten, "KHONG BAT DUOC", tong, do, kq.stdout[-3000:] + kq.stderr[-1500:]
    if vi not in kq.stdout:
        return ten, "DO KHAC LY DO", tong, do, f"không thấy {vi!r}\n{kq.stdout[-6000:]}"
    return ten, "BAT DUOC", tong, do, ""


@functools.lru_cache(maxsize=None)
def ket_qua(phan: int, tong: int):
    """Chạy phần thứ `phan` trong `tong` phần, bốn bản phá một lúc."""
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        return list(ex.map(_mot, B[phan::tong]))


def ca_kiem(phan: int, tong: int):
    @pytest.mark.timeout(3000)
    @pytest.mark.parametrize("i", range(len(B[phan::tong])), ids=[b[0] for b in B[phan::tong]])
    def test_pha(i):
        ten, ket, dong, do, loi = ket_qua(phan, tong)[i]
        print(f"PHA|{ten}|{ket}|{len(do)} ca đỏ|{dong}|{do[:4]}")
        assert ket == "BAT DUOC", f"{ket}\n{loi}"

    return test_pha


_LOC_DOI_CHUNG = "doi_ban or muc_8_5 or backend_lui_ban_khong_tu_chay"


def ca_doi_chung():
    @pytest.mark.timeout(1500)
    def test_doi_chung_khong_pha_thi_xanh():
        """Cùng đường nạp mà không gỡ gì thì phải xanh hết, nếu không mọi bản phá đều "bị bắt" vì lý do khác."""
        kq = _chay({ten: than + "\n# khong pha gi\n" for ten, than in _NGUON.items()}, _LOC_DOI_CHUNG, _T1)
        tong = re.search(r"(\d+) passed", kq.stdout)
        print(kq.stdout[-300:])
        assert kq.returncode == 0 and tong and int(tong[1]) == 263, kq.stdout[-4000:]

    return test_doi_chung_khong_pha_thi_xanh
