"""Khoá ba cổng khởi động của đường deploy (F6 · F7 · F8, vá 13-08-2026).

Vì sao tệp này tồn tại
----------------------
Ba lỗ được tìm ra khi audit đường deploy trên `079ae179`, và cả ba đều thuộc
loại "xanh mà không bảo vệ gì":

* **F6** — `celery-worker` và `celery-beat` dùng CHUNG
  `Backend_FastAPI/docker-entrypoint.sh` với backend (compose ``command:`` chỉ
  đè CMD, không đè ENTRYPOINT). Khi hai cờ ``RUN_MIGRATIONS_ON_STARTUP`` và
  ``RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP`` còn nội suy ``${...:-true}`` cho
  cả ba service thì mỗi lần dựng lại Celery là thêm một tiến trình chạy
  ``alembic upgrade head`` + ``sync_notification_rules``. Đo trên prod
  13-08-2026: hai container Celery mang env ``false`` (di sản cold cutover)
  trong khi model Compose nói ``true`` ⇒ **lệch model** ⇒ Compose recreate
  chúng ngay cả với một bản vá không đụng gì tới Celery.

* **F7** — Step 5 sao lưu CSDL trước đây chỉ ``warn`` ở cả ba nhánh hỏng rồi
  đi tiếp vào Step 6, tức chạy migration khi không có đường lùi.

* **F8** — Step 7 nuốt mã thoát của ``pre_deploy_check.py`` bằng ``|| warn``.
  Script đó tự phân loại rồi mới chọn mã thoát: thiếu WARNING_POLICIES thì
  exit 0, thiếu CRITICAL_POLICIES thì exit 1 kèm "CRITICAL: DEPLOY BLOCKED".
  Nhánh ``|| warn`` biến đúng cổng chặn ấy thành một dòng chữ vàng.

Nguyên tắc của tệp: **không tin phép kiểm chuỗi**. Phần F7/F8 chạy THẬT
`scripts/deploy.sh` bằng bash với `docker`/`git` giả trên PATH, rồi đọc nhật
ký lệnh để khẳng định ``alembic upgrade head`` (Step 6) và ``up -d backend``
(Step 8) có được gọi hay không. Mỗi guard còn có một ca **kiểm ngược**: gỡ
đúng guard ấy khỏi một bản sao và chứng minh nhánh hỏng lại đi lọt — nếu
không có ca đó thì "vẫn xanh" chẳng chứng minh được điều gì.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="cần PyYAML để đọc docker-compose.yml")


def _tim_goc() -> Path:
    """Đi ngược lên tìm gốc repo bằng MỐC, không đếm số tầng thư mục.

    Cùng lý do đã ghi ở `test_nginx_template_packaging.py`: dưới lệnh mà
    CLAUDE.md ghi là cách chạy test tại máy, tệp này nằm ở `/app/tests/...`
    nên đếm tầng sẽ ra thẳng `/` và cả tệp bị bỏ qua trong im lặng.
    """
    ung_vien = list(Path(__file__).resolve().parents)
    tu_env = os.environ.get("QLTS_REPO_ROOT")
    if tu_env:
        ung_vien.insert(0, Path(tu_env))
    for thu_muc in ung_vien:
        if (thu_muc / "docker-compose.yml").is_file() and (thu_muc / ".git").exists():
            return thu_muc
    pytest.skip(
        "không thấy gốc repo (cần docker-compose.yml + .git). Chạy trong "
        "container backend thì mount cây repo và đặt QLTS_REPO_ROOT.",
        allow_module_level=True,
    )


_GOC = _tim_goc()
_COMPOSE = _GOC / "docker-compose.yml"
_DEPLOY = _GOC / "scripts" / "deploy.sh"

_CO_MIGRATION = "RUN_MIGRATIONS_ON_STARTUP"
_CO_SYNC = "RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP"
_CO_CASBIN = "RUN_CASBIN_LOAD_ON_STARTUP"

# Hai cờ PHẢI đóng cứng "false" ở Celery. Casbin cố ý KHÔNG nằm đây: worker và
# beat vẫn cần enforcer nạp policy, nên cờ ấy còn đi theo cold cutover.
_CO_DONG_CUNG = (_CO_MIGRATION, _CO_SYNC)
_DV_CELERY = ("celery-worker", "celery-beat")

# Dấu hiệu trong nhật ký lệnh giả — mốc của Step 6 và Step 8.
#
# Cố ý KHÔNG dùng chuỗi "alembic upgrade head": sau khi one-off chuyển sang
# `--entrypoint alembic backend upgrade head` thì hai từ ấy không còn liền
# nhau, và một mốc quá khít sẽ làm test xanh/đỏ theo cách viết lệnh chứ không
# theo hành vi. "upgrade head" khớp cả hai dạng, kể cả dạng cũ đang được ca
# kiểm ngược dựng lại.
_MOC_ALEMBIC = "upgrade head"
_MOC_PGDUMP = "pg_dump"
_MOC_PREFLIGHT = "preflight_config"
_MOC_STEP8 = "up -d backend celery-worker celery-beat"
# Dấu hiệu ENTRYPOINT của ảnh backend chạy KÈM một one-off (xem stub docker).
_MOC_EP_ALEMBIC = "entrypoint: alembic upgrade head"
_MOC_EP_SYNC = "entrypoint: sync_notification_rules"


# =============================================================================
# F6 — model Compose
# =============================================================================
@pytest.fixture(scope="module")
def compose() -> dict:
    if not _COMPOSE.is_file():
        pytest.skip(f"không thấy {_COMPOSE}")
    return yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))


def _vi_pham_f6(mo_hinh: dict) -> list[str]:
    """Trả về danh sách vi phạm F6 trong một mô hình compose bất kỳ.

    Tách thành hàm thuần để ca kiểm ngược chạy được ĐÚNG logic này trên một
    bản đã đột biến, thay vì viết lại một bản kiểm khác trong test — bản viết
    lại chỉ chứng minh giả định của người viết test.
    """
    vi_pham: list[str] = []
    dich_vu = mo_hinh.get("services", {})
    for ten in _DV_CELERY:
        moi_truong = (dich_vu.get(ten) or {}).get("environment") or {}
        for co in _CO_DONG_CUNG:
            if co not in moi_truong:
                vi_pham.append(f"{ten}: thiếu hẳn {co}")
                continue
            gia_tri = str(moi_truong[co])
            if "${" in gia_tri:
                vi_pham.append(
                    f"{ten}.{co} = {gia_tri!r} — còn nội suy từ biến host; "
                    "biến host bật true là Celery lại chạy alembic/sync"
                )
            elif gia_tri.strip().lower() != "false":
                vi_pham.append(f"{ten}.{co} = {gia_tri!r}, phải là \"false\"")
    return vi_pham


def test_hai_celery_dong_cung_khong_chay_migration_va_sync(compose: dict) -> None:
    assert _vi_pham_f6(compose) == []


def test_giao_dien_dung_trang_theo_gio_viet_nam(compose: dict) -> None:
    """Trang dựng sẵn trên máy chủ in giờ theo múi giờ của container.

    Thiếu ``TZ`` thì container chạy giờ quốc tế: tải lại trang lead, lịch hẹn 17:40 hiện
    10:40, và ``suppressHydrationWarning`` giữ nguyên giờ sai ấy trên màn hình.
    """
    moi_truong = compose["services"]["frontend"]["environment"]
    assert moi_truong.get("TZ") == "Asia/Ho_Chi_Minh"


@pytest.mark.parametrize("ten_dv", _DV_CELERY)
def test_celery_van_giu_casbin_theo_cold_cutover(compose: dict, ten_dv: str) -> None:
    """Casbin KHÔNG được đóng cứng — worker/beat cần enforcer có policy."""
    moi_truong = compose["services"][ten_dv]["environment"]
    assert moi_truong[_CO_CASBIN] == "${" + _CO_CASBIN + ":-true}", (
        f"{ten_dv}.{_CO_CASBIN} phải còn nội suy để cold cutover tắt được nó"
    )


@pytest.mark.parametrize("co", _CO_DONG_CUNG)
def test_backend_van_la_noi_duy_nhat_chay_migration_va_sync(
    compose: dict, co: str
) -> None:
    """Backend giữ nội suy: `COLD_CUTOVER=true` vẫn phải tắt được hai cờ này."""
    gia_tri = compose["services"]["backend"]["environment"][co]
    assert gia_tri == "${" + co + ":-true}", (
        f"backend.{co} = {gia_tri!r} — mất nội suy thì COLD_CUTOVER không còn "
        "đường nào bơm 'false' vào container"
    )


def test_kiem_nguoc_dat_lai_noi_suy_cho_celery_thi_bi_bat(compose: dict) -> None:
    """Gỡ guard ra thì phép kiểm phải ĐỎ — nếu không, nó không canh gì cả."""
    import copy

    for ten in _DV_CELERY:
        for co in _CO_DONG_CUNG:
            dot_bien = copy.deepcopy(compose)
            dot_bien["services"][ten]["environment"][co] = "${" + co + ":-true}"
            phat_hien = _vi_pham_f6(dot_bien)
            assert any(ten in v and co in v for v in phat_hien), (
                f"đặt lại nội suy cho {ten}.{co} mà _vi_pham_f6 không bắt được"
            )


def test_model_compose_that_giu_celery_false_du_bien_host_dat_true(
    tmp_path: Path,
) -> None:
    """Phép kiểm ĐỘNG: hỏi chính Compose, không suy luận từ YAML thô.

    Đây là ca tái hiện đúng tình huống prod 13-08: `.env.production` đặt cả ba
    cờ = true. Backend phải nhận `true`, hai Celery vẫn phải nhận `false`.
    """
    if shutil.which("docker") is None:
        pytest.skip("không có docker CLI để hỏi model compose")

    # Mọi service ứng dụng khai `env_file: ${QLTS_ENV_FILE:-.env.production}`,
    # mà `.env.production` KHÔNG có trong repo (và không được có). Thiếu nó thì
    # `config` đổ ngay. Trỏ biến ấy vào một tệp tạm để phép kiểm chạy được ở
    # CI y như ở máy.
    env_gia = tmp_path / "env.gia"
    env_gia.write_text("DOMAIN=vidu.test\nPOSTGRES_PASSWORD=matkhau-gia\n", encoding="utf-8")

    moi_truong = {
        **os.environ,
        # Đặt SAU `**os.environ` — nếu không, một biến cùng tên sẵn có trong
        # môi trường người chạy sẽ ghi đè và phép kiểm lại đọc `.env.production`.
        "QLTS_ENV_FILE": str(env_gia),
        _CO_MIGRATION: "true",
        _CO_SYNC: "true",
        _CO_CASBIN: "true",
        "COMPOSE_PROJECT_NAME": "qlts-kiem-model",
        # Ba biến khai bằng `${...:?}` — thiếu là `config` đổ trước khi kịp
        # render gì. Giá trị chỉ để nội suy chạy được, không service nào được
        # dựng ở đây.
        "DOMAIN": "vidu.test",
        "POSTGRES_PASSWORD": "matkhau-gia",
        "NEXT_PUBLIC_API_URL": "https://vidu.test",
    }
    ket = subprocess.run(
        ["docker", "compose", "-f", str(_COMPOSE), "config"],
        cwd=str(_GOC),
        env=moi_truong,
        capture_output=True,
        text=True,
        timeout=180,
    )
    # KHÔNG skip ở đây. Docker CLI đã có, lệnh đã chạy — mã thoát khác 0 nghĩa
    # là mô hình compose hỏng (YAML sai, biến bắt buộc thiếu, tag không hợp lệ).
    # Skip lúc này biến một CI đỏ đáng lẽ phải thấy thành một dòng "skipped"
    # trôi qua không ai đọc.
    assert ket.returncode == 0, (
        "`docker compose config` thất bại — mô hình compose không render được.\n"
        f"stderr:\n{ket.stderr[-1500:]}"
    )

    mo_hinh = yaml.safe_load(ket.stdout)
    dich_vu = mo_hinh["services"]

    for co in _CO_DONG_CUNG:
        assert str(dich_vu["backend"]["environment"][co]).lower() == "true", (
            f"backend.{co} phải theo biến host (true), nếu không thì "
            "COLD_CUTOVER mất đường vào container"
        )
        for ten in _DV_CELERY:
            thuc = str(dich_vu[ten]["environment"][co]).lower()
            assert thuc == "false", (
                f"{ten}.{co} = {thuc!r} dù biến host là true — Celery sẽ chạy "
                "alembic/sync song song với backend, và model lệch trạng thái "
                "container thật sẽ kéo theo recreate ngoài ý muốn"
            )


# =============================================================================
# F7 + F8 — chạy THẬT scripts/deploy.sh với docker/git giả
# =============================================================================
# Mô hình CỬA GHI (Step 4c, vá 12-10-2026 — đường A). MỘT nguồn cho CẢ HAI stub
# `docker` (tệp này và `test_deploy_ghim_sha.py`): chèn vào chỗ đặt dấu
# `# @MO_HINH_CUA_GHI@`, TRƯỚC giao thức sẵn có của từng stub.
#
# Trạng thái ba container ghi đọc từ NHẬT KÝ LỆNH, không từ biến: `docker stop
# <CID>` ⇒ exited; `docker start <CID>` hoặc `up -d backend celery-worker
# celery-beat` (Step 8) ⇒ running. Nhờ vậy mọi phép đo của 4c / bước (d) / nhánh
# lùi hỏi đúng HẬU QUẢ của lệnh script vừa chạy, không hỏi một hằng.
#
# Biến của SÂN KHẤU (không phải bypass trong script production):
#   STUB_HOI_SINH=chay|dung_lai   — một tác nhân NGOÀI deploy.sh bật backend cũ
#                                   lên (chay) hoặc bật rồi tắt lại (dung_lai)
#                                   trong lúc migrate; dòng nhật ký mang đuôi
#                                   `# tac-nhan-ngoai`.
#   STUB_TIN_HIEU_O_MIGRATE / _O_DUMP=<TÊN TÍN HIỆU> — gửi tín hiệu cho CHÍNH
#                                   bash đang chạy deploy.sh ($PPID) đúng lúc ấy.
#   STUB_PHIEN_LA, STUB_PHIEN_LA_SAU_MIGRATE, STUB_PSQL_RC — pg_stat_activity.
#   STUB_DEM_RC, STUB_DEM_T1_LECH — bộ đếm pg_stat_user_tables (PA2).
#   STUB_RESTART_POLICY, STUB_STOP_RC, STUB_START_RC, STUB_RESTART_RC.
#   (vòng 2) STUB_VAN_TAY_RC, STUB_VAN_TAY_LECH_SAU_MIGRATE — vân tay lược đồ;
#   STUB_IP_DOI — IP backend đổi sau khi deploy `docker start` backend cũ;
#   STUB_THAN_LECH — thân /health qua nginx khác thân từ backend;
#   STUB_TT_HONG_O_MIGRATE — tệp trạng thái bị thay bằng thư mục lúc migrate.
#   `scripts/nginx-verify.sh` của sân khấu đọc STUB_NGINX_VERIFY_RC.
#   (vòng 3) STUB_MA_HEALTH — mã /health mà đầu dò PHỤC HỒI DỊCH VỤ thấy qua nginx;
#   STUB_VAN_TAY_LECH_SAU_DUMP — lược đồ đổi (DDL ngoài) sau khi pg_dump đã chạy;
#   STUB_VAN_TAY_RC_SAU_DUMP — vân tay KHÔNG đo được sau khi pg_dump đã chạy;
#   STUB_ONEOFF=exited|running — one-off alembic của lượt còn sót sau migrate
#     (CID 66…6, tên lấy từ `--name` trong nhật ký); STUB_ONEOFF_TEN_KHAC=1 — CID
#     ghi nhận mang tên KHÁC tên lượt; `ps -aq --filter label=…oneoff=True` liệt
#     kê thêm one-off 77…7 của LƯỢT KHÁC (chỉ đột biến dọn theo nhãn mới hỏi).
#   (vòng 4) STUB_NGINX_CID_KHAC=1 — nginx đang phục vụ là container khác CID ghi;
#   STUB_CID_MAT=<service> — container ghi nhận của service ấy không còn;
#   STUB_ONEOFF_NHAN_CHAY=1 — còn one-off của service backend ĐANG CHẠY trong
#     project; STUB_ONEOFF=chay_roi_xong + STUB_ONEOFF_SO_LAN_CHAY=N — one-off của
#     lượt `running` N lần hỏi đầu rồi `exited`.
#   (vòng 4b) STUB_BAT_TAT_O_BUILD=<service> — tác nhân NGOÀI bật rồi tắt container
#     ghi nhận của service ấy đúng lúc Step 4 `build --parallel`, tức GIỮA Step 3a và
#     Step 4c của đường đi tiếp: vẫn `exited`, chỉ mốc vòng đời (đếm start/stop) đổi.
#   (vòng 5, F43) STUB_ONEOFF=da_rm — one-off của lượt TỒN TẠI (running) trong lúc
#     migration chạy, rồi bị `--rm` dọn khi lệnh migration trả về (mốc "$QLTS_STUB_LOG.mig_xong");
#   STUB_ONEOFF_DOC=loi|loi_sau_migrate|treo — phép ĐỌC Docker nhắm vào one-off của
#     lượt (inspect theo CID, `ps -a --filter id=` / `--filter name=`): `loi` = daemon
#     trả lỗi TỪ ĐẦU (bộ theo dõi nền không ghi được CID); `loi_sau_migrate` = chỉ lỗi
#     sau khi lệnh migration trả về (CID đã kịp ghi); `treo` = `docker inspect` của
#     one-off TREO STUB_TREO_GIAY giây (mặc định 3600) rồi lỗi, `ps` vẫn trả lời.
#     Stub ghi giờ bắt đầu lần treo đầu vào "$QLTS_STUB_LOG.treo".
#   STUB_PS_NHAN_LOI=1 — phép quét one-off theo nhãn project của Step 3a đọc lỗi.
#   (vòng 6, N21.07) STUB_GHI_TREO=start:<service>|restart — lệnh GHI ấy của deploy (theo CID
#     của service / nginx) TREO STUB_TREO_GIAY giây (mặc định 3600) rồi trả STUB_GHI_RC_SAU_TREO
#     (mặc định 1). STUB_GHI_TREO_KIEU: da_lam (mặc định — daemon ĐÃ làm, chỉ phản hồi bị giữ)
#     | chua_lam (lệnh chưa có hiệu lực) | dung (nginx nằm DỪNG sau đó) | khong_doc (sau đó mọi
#     phép đọc container ấy lỗi daemon). Giờ bắt đầu treo ghi vào "$QLTS_STUB_LOG.treo".
#   STUB_DO_TREO=1 — đầu dò dịch vụ qua SNI (`docker run … THAN-NGINX`) treo.
#   STUB_TREO_KHI=<mẫu glob của lệnh> [+ STUB_TREO_SAU / STUB_TREO_TRUOC=<chuỗi đã / CHƯA có
#     trong nhật ký lệnh>] — lệnh khớp TREO (đo hạn của phép đọc ở đúng một bước).
#   (vòng 6c, F46) STUB_PSQL_TREO_SAU=<chuỗi đã có trong nhật ký lệnh> — mọi `exec -T postgres
#     psql` SAU mốc ấy TREO STUB_TREO_GIAY giây rồi lỗi (độc lập với STUB_TREO_KHI: một bước
#     Docker tiêu hết ngân sách, phép psql KẾ TIẾP mới là thứ được canh).
#   (vòng 7d) STUB_NHAY_KHI=<mẫu glob> + STUB_NHAY_GIAY=<N> — lời gọi khớp "tốn" N giây ĐỒNG HỒ
#     TƯỜNG (cộng vào "$QLTS_STUB_LOG.nhay"; shim `date +%s` của ca 7d cộng dồn) — mô phỏng một
#     bước chậm mà không phải chờ thật.
#   Mọi lời gọi còn ghi TIẾN TRÌNH CHA vào "$QLTS_STUB_LOG.cha" (một dòng: base64 argv lời gọi
#     TAB base64 /proc/$PPID/cmdline) — đọc ra lời gọi ấy chạy dưới `timeout <hạn>` hay KHÔNG hạn.
#   nginx: mốc khởi động = R<số lần `docker restart` CÓ HIỆU LỰC>; "$QLTS_STUB_LOG.nginx_dung" ⇒ exited.
#   STUB_CHAY_SH_THAT=1 — `docker run … -c <đoạn sh>` chạy THẬT đoạn sh ấy (với
#     biến -e của nó và `curl` giả của sân khấu); `docker logs` đọc
#     $QLTS_NGINX_LOG. Dùng cho ca F39 chạy `nginx-verify.sh` THẬT của kho.
_MANH_STUB_CUA_GHI = r"""# --- mô hình cửa ghi (chèn từ test_deploy_startup_gates._MANH_STUB_CUA_GHI) ---
# Vòng 3b — ghi HÀNH VI của MỌI lời gọi docker vào "$QLTS_STUB_LOG.goi", một dòng:
#   <số byte stdin> TAB <sha256 stdin | -> TAB <stdin chứa bản sao 0|1>
#   TAB <đối số chứa bản sao / trỏ tới tệp chứa bản sao 0|1> TAB <base64 của argv, NUL-ngăn>
# Bản sao = đầu ra `pg_dump` của stub (chứa "ban sao gia"). Phép phát hiện phát lại
# bám vào đây — dữ liệu đi đâu — chứ không bám cách viết lệnh.
_goi_n=0; _goi_sha=-; _goi_in=0; _goi_arg=0
if [ ! -t 0 ] && ! [ /dev/stdin -ef /dev/null ]; then
    _goi_f="${QLTS_STUB_LOG}.in.$$"
    cat > "$_goi_f" 2>/dev/null || :
    _goi_n=$(wc -c < "$_goi_f" | tr -d ' ')
    if [ "$_goi_n" != "0" ]; then
        _goi_sha=$(sha256sum < "$_goi_f" | cut -d' ' -f1)
        if grep -qF 'ban sao gia' "$_goi_f"; then _goi_in=1; fi
    fi
    rm -f "$_goi_f"
fi
for _goi_a in "$@"; do
    case "$_goi_a" in *"ban sao gia"*) _goi_arg=1 ;; esac
    _goi_ifs=$IFS; IFS=':,='; set -f
    for _goi_p in $_goi_a; do
        if [ -f "$_goi_p" ] && grep -qF 'ban sao gia' "$_goi_p" 2>/dev/null; then _goi_arg=1; fi
    done
    set +f; IFS=$_goi_ifs
done
printf '%s\t%s\t%s\t%s\t%s\n' "$_goi_n" "$_goi_sha" "$_goi_in" "$_goi_arg" \
    "$(printf '%s\0' "$@" | base64 -w0)" >> "${QLTS_STUB_LOG}.goi"
# Vòng 6c: tiến trình CHA (vd. `timeout -k 2 7 docker …`, hay bash = KHÔNG hạn) — tệp RIÊNG,
# một dòng tự đủ nghĩa (không lệ thuộc thứ tự dòng của `.goi`).
printf '%s\t%s\n' "$(printf '%s\0' "$@" | base64 -w0)" \
    "$(base64 -w0 2>/dev/null < "/proc/$PPID/cmdline")" >> "${QLTS_STUB_LOG}.cha"
if [ "${STUB_CHAY_SH_THAT:-0}" = "1" ]; then
    case "$_tat_ca" in
        "run "*" -c "*)
            # Chạy THẬT đoạn `sh -c` mà script gửi vào container đo (ảnh nginx).
            _ev=(); _scr=""
            shift
            while [ "$#" -gt 0 ]; do
                case "$1" in
                    -e) _ev+=("$2"); shift 2 ;;
                    -c) _scr="$2"; shift 2 ;;
                    --network|--entrypoint) shift 2 ;;
                    *) shift ;;
                esac
            done
            exec env "${_ev[@]}" sh -c "$_scr" ;;
        "logs "*)
            cat "${QLTS_NGINX_LOG:-/khong-co}" 2>/dev/null
            exit 0 ;;
    esac
fi
_oo=6666666666666666666666666666666666666666666666666666666666666666
_oo_khac=7777777777777777777777777777777777777777777777777777777777777777
_ten_oo() { sed -n 's/.* --name \([^ ]*\) .*/\1/p' "$QLTS_STUB_LOG" | head -n 1; }
_oo_con() {
    [ -n "${STUB_ONEOFF:-}" ] && grep -q -- ' --name dcg-mig-' "$QLTS_STUB_LOG" && ! grep -qx "docker rm $_oo" "$QLTS_STUB_LOG" \
        && ! { [ "$STUB_ONEOFF" = "da_rm" ] && [ -f "${QLTS_STUB_LOG}.mig_xong" ]; }
}
# Trạng thái one-off. STUB_ONEOFF=chay_roi_xong: `running` cho STUB_ONEOFF_SO_LAN_CHAY
# lần hỏi `.State.Status` đầu (đếm trong tệp), rồi `exited` — mô phỏng alembic chạy
# tiếp một lúc sau khi deploy.sh bị ngắt (vòng 4, trap CHỜ one-off).
_oo_tt() {
    case "${STUB_ONEOFF:-}" in
        chay_roi_xong)
            _n=$(cat "${QLTS_STUB_LOG}.oo_dem" 2>/dev/null || echo 0)
            if [ "$_n" -lt "${STUB_ONEOFF_SO_LAN_CHAY:-2}" ]; then echo running; else echo exited; fi ;;
        da_rm) echo running ;;
        *) echo "${STUB_ONEOFF:-}" ;;
    esac
}
_da_dung() {
    awk -v c="$1" '
        index($0, "docker stop ") == 1 && index($0, c) { st = 1 }
        index($0, "docker start ") == 1 && index($0, c) { st = 0 }
        index($0, "up -d backend celery-worker celery-beat") { st = 0 }
        END { exit (st ? 0 : 1) }' "$QLTS_STUB_LOG"
}
_dem_lenh() { grep -c "^docker $1 .*$2" "$QLTS_STUB_LOG" || true; }
# STUB_CHAM_NGINX: có người thêm một tệp vào `nginx/` rồi xoá đi. `luc-dang-dung` ở đây; `ngay-sau-lan-so` ở `git` giả.
if [ "${STUB_CHAM_NGINX:-}" = luc-dang-dung ]; then
    case "$_tat_ca" in *" build --parallel"*) : > nginx/templates/la; rm nginx/templates/la ;; esac
fi
if [ -n "${STUB_BAT_TAT_O_BUILD:-}" ]; then
    case "$_tat_ca" in
        *" build --parallel"*)
            # Không exit: lệnh build vẫn rơi xuống giao thức sẵn có.
            echo "docker start $(_cid_gia "$STUB_BAT_TAT_O_BUILD") # tac-nhan-ngoai" >> "$QLTS_STUB_LOG"
            echo "docker stop $(_cid_gia "$STUB_BAT_TAT_O_BUILD") # tac-nhan-ngoai" >> "$QLTS_STUB_LOG" ;;
    esac
fi
_cn=$(_cid_gia nginx)
# --- Vòng 6 (N21.07) ---------------------------------------------------------
_treo_bat_dau() { [ -f "${QLTS_STUB_LOG}.treo" ] || date +%s.%N > "${QLTS_STUB_LOG}.treo"; }
# Đọc treo theo mẫu, chỉ ở ĐÚNG một bước (mốc trong nhật ký lệnh).
if [ -n "${STUB_TREO_KHI:-}" ]; then
    case "$_tat_ca" in
        $STUB_TREO_KHI)
            if { [ -z "${STUB_TREO_SAU:-}" ] || grep -qF -- "$STUB_TREO_SAU" "$QLTS_STUB_LOG"; } \
               && { [ -z "${STUB_TREO_TRUOC:-}" ] || ! grep -qF -- "$STUB_TREO_TRUOC" "$QLTS_STUB_LOG"; }; then
                _treo_bat_dau
                sleep "${STUB_TREO_GIAY:-3600}"
                echo "stub: hết giờ chờ daemon" >&2; exit 1
            fi ;;
    esac
fi
# Vòng 7d: lời gọi khớp "tốn" N giây đồng hồ tường (xem STUB_NHAY_KHI ở đầu tệp).
if [ -n "${STUB_NHAY_KHI:-}" ]; then
    case "$_tat_ca" in
        $STUB_NHAY_KHI) echo "${STUB_NHAY_GIAY:-0}" >> "${QLTS_STUB_LOG}.nhay" ;;
    esac
fi
# Vòng 6c: phép psql TREO sau một mốc (xem STUB_PSQL_TREO_SAU ở đầu tệp).
if [ -n "${STUB_PSQL_TREO_SAU:-}" ]; then
    case "$_tat_ca" in
        *" exec -T postgres psql "*)
            if grep -qF -- "$STUB_PSQL_TREO_SAU" "$QLTS_STUB_LOG"; then
                _treo_bat_dau
                sleep "${STUB_TREO_GIAY:-3600}"
                echo "stub: hết giờ chờ CSDL" >&2; exit 1
            fi ;;
    esac
fi
# Container mà một lệnh GHI treo kiểu `khong_doc` để lại: mọi phép đọc nó lỗi daemon.
for _f in "${QLTS_STUB_LOG}".doc_hong.*; do
    [ -e "$_f" ] || continue
    _x=${_f##*.doc_hong.}
    case "$_tat_ca" in
        inspect*"$_x"*|"ps -a -q --no-trunc --filter id=$_x"|*" ps -q "*|*" ps -aq "*)
            echo "Cannot connect to the Docker daemon (stub)" >&2; exit 1 ;;
    esac
done
# Lệnh GHI (`start` / `restart`) của deploy TREO theo STUB_GHI_TREO / STUB_GHI_TREO_KIEU.
_ghi_treo() {
    local dich
    case "${STUB_GHI_TREO:-}" in
        "start:"*) [ "$1" = start ] || return 0; dich=$(_cid_gia "${STUB_GHI_TREO#start:}") ;;
        restart) [ "$1" = restart ] || return 0; dich=$_cn ;;
        *) return 0 ;;
    esac
    case "$_tat_ca" in *"$dich"*) : ;; *) return 0 ;; esac
    case "${STUB_GHI_TREO_KIEU:-da_lam}" in
        chua_lam) sed -i '$ s/^docker \(start\|restart\) /docker \1-khong-hieu-luc /' "$QLTS_STUB_LOG" ;;
        dung) : > "${QLTS_STUB_LOG}.nginx_dung" ;;
        khong_doc) : > "${QLTS_STUB_LOG}.doc_hong.$dich" ;;
    esac
    _treo_bat_dau
    sleep "${STUB_TREO_GIAY:-3600}"
    exit "${STUB_GHI_RC_SAU_TREO:-1}"
}
# Vòng 5 (F43): phép ĐỌC nhắm vào one-off của lượt hỏng theo STUB_ONEOFF_DOC.
case "$_tat_ca" in
    inspect*"$_oo"*|"inspect -f {{.Id}} dcg-mig-"*|"ps -a -q --no-trunc --filter id=$_oo"|"ps -a -q --no-trunc --filter name="*)
        case "${STUB_ONEOFF_DOC:-}" in
            loi)
                echo "Cannot connect to the Docker daemon (stub)" >&2; exit 1 ;;
            loi_sau_migrate)
                if [ -f "${QLTS_STUB_LOG}.mig_xong" ]; then
                    echo "Cannot connect to the Docker daemon (stub)" >&2; exit 1
                fi ;;
            treo)
                case "$_tat_ca" in
                    inspect*"$_oo"*)
                        [ -f "${QLTS_STUB_LOG}.treo" ] || date +%s.%N > "${QLTS_STUB_LOG}.treo"
                        sleep "${STUB_TREO_GIAY:-3600}"
                        echo "stub: hết giờ chờ daemon" >&2; exit 1 ;;
                esac ;;
        esac ;;
esac
case "$_tat_ca" in
    "stop "*)
        exit "${STUB_STOP_RC:-0}" ;;
    "start "*)
        _ghi_treo start
        exit "${STUB_START_RC:-0}" ;;
    "restart "*)
        _ghi_treo restart
        exit "${STUB_RESTART_RC:-0}" ;;
    "run --network "*THAN-NGINX*)
        if [ "${STUB_DO_TREO:-0}" = "1" ]; then
            _treo_bat_dau; sleep "${STUB_TREO_GIAY:-3600}"; exit 1
        fi
        # Đầu dò PHỤC HỒI DỊCH VỤ: mã trạng thái qua SNI + so THÂN /health qua
        # nginx với thân lấy thẳng từ backend.
        echo "MA-HEALTH ${STUB_MA_HEALTH:-200}"
        echo "MA-LOGIN 200"
        echo "MA-API 401"
        echo "MA-CHUNG-THU 200"
        _h=1111111111111111111111111111111111111111111111111111111111111111
        echo "THAN-NGINX $_h"
        if [ "${STUB_THAN_LECH:-0}" = "1" ]; then
            echo "THAN-BACKEND 2222222222222222222222222222222222222222222222222222222222222222"
        else
            echo "THAN-BACKEND $_h"
        fi
        exit 0 ;;
    *"'nsp|'"*)
        # Vân tay lược đồ (catalog). STUB_VAN_TAY_LECH_SAU_MIGRATE=1: migration
        # hỏng để lại một bảng MỚI mà dump --clean không xoá.
        if [ "${STUB_VAN_TAY_RC:-0}" != "0" ]; then exit "$STUB_VAN_TAY_RC"; fi
        if [ "${STUB_VAN_TAY_RC_SAU_MIGRATE:-0}" != "0" ] && grep -q ' upgrade head' "$QLTS_STUB_LOG"; then
            exit "$STUB_VAN_TAY_RC_SAU_MIGRATE"
        fi
        if [ "${STUB_VAN_TAY_RC_SAU_DUMP:-0}" != "0" ] && grep -q 'pg_dump' "$QLTS_STUB_LOG"; then
            exit "$STUB_VAN_TAY_RC_SAU_DUMP"
        fi
        printf 'col|public.ghi_thu|khoa|text|true|\nnsp|public\nrel|public.ghi_thu|r\n'
        if [ "${STUB_VAN_TAY_LECH_SAU_MIGRATE:-0}" = "1" ] && grep -q ' upgrade head' "$QLTS_STUB_LOG"; then
            printf 'rel|public.bang_moi_r2|r\n'
        fi
        if [ "${STUB_VAN_TAY_LECH_SAU_DUMP:-0}" = "1" ] && grep -q 'pg_dump' "$QLTS_STUB_LOG"; then
            printf 'rel|public.bang_ngoai_ddl|r\n'
        fi
        exit 0 ;;
    *pg_stat_database*)
        echo "100|200|10|10|0"
        exit 0 ;;
    *" ps -q nginx"|*" ps -aq nginx")
        # STUB_NGINX_CID_KHAC=1 (vòng 4): nginx đang phục vụ là một container KHÁC CID đã ghi.
        if [ "${STUB_NGINX_CID_KHAC:-0}" = "1" ]; then
            echo 8888888888888888888888888888888888888888888888888888888888888888
        else
            echo "$_cn"
        fi
        exit 0 ;;
    inspect*".Image"*"$_cn"*)
        echo "sha256:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
        exit 0 ;;
    inspect*'$k'*".NetworkSettings.Networks"*)
        echo "dtda_default"
        exit 0 ;;
    inspect*"index .NetworkSettings.Networks"*)
        echo "172.30.0.9"
        exit 0 ;;
    *"FROM alembic_version"*)
        echo "r1_cu"
        exit 0 ;;
    *" upgrade head"*)
        if [ "${STUB_TT_HONG_O_MIGRATE:-0}" = "1" ]; then
            # Tệp trạng thái hỏng GIỮA chừng: thay bằng một THƯ MỤC cùng tên.
            for _t in backups/deploy_*.trang-thai; do rm -f -- "$_t"; mkdir -- "$_t"; done
        fi
        if [ -n "${STUB_ONEOFF:-}" ]; then sleep 1; fi
        case "${STUB_HOI_SINH:-}" in
            chay)
                echo "docker start $(_cid_gia backend) # tac-nhan-ngoai" >> "$QLTS_STUB_LOG" ;;
            dung_lai)
                echo "docker start $(_cid_gia backend) # tac-nhan-ngoai" >> "$QLTS_STUB_LOG"
                echo "docker stop $(_cid_gia backend) # tac-nhan-ngoai" >> "$QLTS_STUB_LOG" ;;
        esac
        if [ -n "${STUB_TIN_HIEU_O_MIGRATE:-}" ]; then
            kill -s "$STUB_TIN_HIEU_O_MIGRATE" "$PPID"; sleep 1
        fi
        : > "${QLTS_STUB_LOG}.mig_xong"
        exit "${STUB_ALEMBIC_RC:-0}" ;;
    *pg_dump*)
        # KHÔNG exit: gửi tín hiệu rồi rơi xuống giao thức pg_dump sẵn có.
        if [ -n "${STUB_TIN_HIEU_O_DUMP:-}" ]; then
            kill -s "$STUB_TIN_HIEU_O_DUMP" "$PPID"; sleep 1
        fi ;;
    *pg_stat_activity*)
        if [ "${STUB_PSQL_RC:-0}" != "0" ]; then exit "$STUB_PSQL_RC"; fi
        _n="${STUB_PHIEN_LA:-0}"
        if [ -n "${STUB_PHIEN_LA_SAU_MIGRATE:-}" ] && grep -q ' upgrade head' "$QLTS_STUB_LOG"; then
            _n="$STUB_PHIEN_LA_SAU_MIGRATE"
        fi
        case "$_tat_ca" in
            *"count(*)"*) echo "$_n" ;;
            *) [ "$_n" = "0" ] || echo "4242 user=gia app=psql-tay state=idle" ;;
        esac
        exit 0 ;;
    *pg_stat_user_tables*)
        if [ "${STUB_DEM_RC:-0}" != "0" ]; then exit "$STUB_DEM_RC"; fi
        _d=10
        if [ "${STUB_DEM_T1_LECH:-0}" = "1" ] && grep -q 'up -d postgres redis' "$QLTS_STUB_LOG"; then
            _d=11
        fi
        printf 'public.ghi_thu|%s\npublic.nhip|7\n' "$_d"
        exit 0 ;;
    "ps -a -q --no-trunc --filter name="*)
        # Vòng 5: tra one-off theo TÊN riêng của lượt (bộ theo dõi nền, trap, hướng dẫn).
        if _oo_con; then echo "$_oo"; fi
        exit 0 ;;
    "ps -a -q --no-trunc --filter id="*)
        # Vòng 5: "có tồn tại không?" theo CID — rc 0 + rỗng = ĐÃ XÁC NHẬN không tồn tại.
        _id=${_tat_ca##*id=}
        if [ "$_id" = "$_oo" ]; then
            if _oo_con; then echo "$_oo"; fi
            exit 0
        fi
        for _s in backend celery-worker celery-beat; do
            if [ "$_id" = "$(_cid_gia "$_s")" ]; then
                [ "${STUB_CID_MAT:-}" = "$_s" ] || echo "$_id"
                exit 0
            fi
        done
        if [ "$_id" = "$_cn" ]; then echo "$_cn"; fi
        exit 0 ;;
    inspect*"{{.Id}}"*)
        # `_dcg_theo_oneoff` hỏi CID theo TÊN riêng của lượt.
        if _oo_con && [ "$_tat_ca" = "inspect -f {{.Id}} $(_ten_oo)" ]; then echo "$_oo"; exit 0; fi
        echo "Error: No such object" >&2
        exit 1 ;;
    inspect*"{{.Name}}|"*"$_oo"*)
        _oo_con || { echo "Error: No such object: $_oo" >&2; exit 1; }
        if [ "${STUB_ONEOFF_TEN_KHAC:-0}" = "1" ]; then
            echo "/dcg-mig-luot-khac|True|backend|$(_oo_tt)"
        else
            echo "/$(_ten_oo)|True|backend|$(_oo_tt)"
        fi
        exit 0 ;;
    "ps -aq --filter label=com.docker.compose.oneoff=True"*)
        _oo_con && echo "$_oo"
        echo "$_oo_khac"
        exit 0 ;;
    "ps -q --filter label=com.docker.compose.project="*)
        # Step 3a (vòng 4) quét one-off ĐANG CHẠY của service backend trong project.
        # STUB_PS_NHAN_LOI=1 (vòng 5): phép quét ấy đọc lỗi (daemon) — phải fail-closed.
        if [ "${STUB_PS_NHAN_LOI:-0}" = "1" ]; then echo "Cannot connect to the Docker daemon (stub)" >&2; exit 1; fi
        if [ "${STUB_ONEOFF_NHAN_CHAY:-0}" = "1" ]; then echo "$_oo_khac"; fi
        exit 0 ;;
    inspect*"com.docker.compose.project"*)
        echo qlts
        exit 0 ;;
    inspect*".State.Status"*"$_oo")
        _oo_con || exit 1
        _n=$(cat "${QLTS_STUB_LOG}.oo_dem" 2>/dev/null || echo 0)
        echo $((_n + 1)) > "${QLTS_STUB_LOG}.oo_dem"
        _oo_tt
        exit 0 ;;
    inspect*".HostConfig.RestartPolicy.Name"*)
        echo "${STUB_RESTART_POLICY:-unless-stopped}"
        exit 0 ;;
    inspect*".NetworkSettings.Networks"*)
        # IP backend. STUB_IP_DOI=1: sau khi CHÍNH deploy `docker start` backend
        # cũ thì IP đổi (container khác đã chiếm IP cũ).
        if [ "${STUB_IP_DOI:-0}" = "1" ] && grep -qx "docker start $(_cid_gia backend)" "$QLTS_STUB_LOG"; then
            echo "172.30.0.7 "
        else
            echo "172.30.0.2 "
        fi
        exit 0 ;;
    inspect*".State.StartedAt"*"$_cn"*)
        # Vòng 6: nginx có mốc khởi động — R<số lần restart CÓ HIỆU LỰC>.
        _n=$(grep -c "^docker restart .*$_cn" "$QLTS_STUB_LOG" || true)
        _st=running; [ -f "${QLTS_STUB_LOG}.nginx_dung" ] && _st=exited
        case "$_tat_ca" in
            *"{{.State.Status}}|{{.State.StartedAt}}"*) echo "$_st|R$_n|-" ;;
            *) echo "R$_n" ;;
        esac
        exit 0 ;;
    inspect*".State.StartedAt"*)
        for _s in backend celery-worker celery-beat; do
            _c=$(_cid_gia "$_s")
            case "$_tat_ca" in
                *"$_c"*)
                    # STUB_CID_MAT=<service> (vòng 4): container ghi nhận đã bị xoá.
                    if [ "${STUB_CID_MAT:-}" = "$_s" ]; then echo "Error: No such object: $_c" >&2; exit 1; fi
                    if _da_dung "$_c"; then _tt=exited; else _tt=running; fi
                    echo "$_tt|S$(_dem_lenh start "$_c")|F$(_dem_lenh stop "$_c")"
                    exit 0 ;;
            esac
        done
        echo "STUB: mốc vòng đời cho container lạ: $_tat_ca" >&2
        exit 94 ;;
    inspect*".State.Status"*"$_cn")
        if [ -f "${QLTS_STUB_LOG}.nginx_dung" ]; then echo exited; exit 0; fi ;;
    inspect*".State.Status"*)
        # Container ĐÃ DỪNG trả `exited`; còn lại rơi xuống giao thức sẵn có
        # (STUB_STATUS_* của cổng health).
        for _s in backend celery-worker celery-beat; do
            _c=$(_cid_gia "$_s")
            case "$_tat_ca" in
                *"$_c"*) if _da_dung "$_c"; then echo exited; exit 0; fi ;;
            esac
        done ;;
    *" ps -q "*)
        # STUB_PS_Q_KHAC=<service> (vòng 4): một container KHÁC (không phải CID cũ
        # đã ghi) của service ấy đang chạy — CID cũ vẫn nằm `exited` đúng mốc.
        case "$_tat_ca" in
            *" ps -q ${STUB_PS_Q_KHAC:-khong-co-service-nay}")
                echo 9999999999999999999999999999999999999999999999999999999999999999
                exit 0 ;;
        esac
        # `ps -q` chỉ liệt kê container ĐANG CHẠY: đã dừng ⇒ rỗng, exit 0.
        for _s in backend celery-worker celery-beat; do
            case "$_tat_ca" in
                *" ps -q $_s") if _da_dung "$(_cid_gia "$_s")"; then exit 0; fi ;;
            esac
        done ;;
esac
"""

_STUB_DOCKER = r"""#!/usr/bin/env bash
# `docker` giả: ghi lại mọi lệnh rồi trả mã thoát theo kịch bản của test.
echo "docker $*" >> "$QLTS_STUB_LOG"
_tat_ca="$*"

# CID giả phải theo ĐÚNG hợp đồng production: `docker compose ps -q` và
# `docker inspect` trả ID ĐẦY ĐỦ 64 hex thường (đã đo: `ps -q` của compose ra
# 64, `docker ps -q` ra 12). Một fixture trả "cid-backend" làm cổng schema của
# marker không thể đòi 64 hex — tức fixture giả đang định nghĩa hợp đồng thay
# cho production. Mỗi service một chữ số hex riêng nên vẫn phân biệt bằng `case`.
_cid_gia() {
    case "$1" in
        backend)       _cc=1 ;;
        celery-worker) _cc=2 ;;
        celery-beat)   _cc=3 ;;
        frontend)      _cc=4 ;;
        *)             _cc=5 ;;
    esac
    _c8=$_cc$_cc$_cc$_cc$_cc$_cc$_cc$_cc
    printf '%s\n' "$_c8$_c8$_c8$_c8$_c8$_c8$_c8$_c8"
}

# --- Mô phỏng ENTRYPOINT của ảnh backend -----------------------------------
# `Backend_FastAPI/Dockerfile` khai ENTRYPOINT ["/app/docker-entrypoint.sh"],
# và `docker compose run` KHÔNG đè ENTRYPOINT — chỉ đè CMD. Nên mỗi one-off
# `run --rm backend <lệnh>` mà không có `--entrypoint` sẽ chạy TRỌN entrypoint
# (alembic + sync + casbin) TRƯỚC khi tới `<lệnh>`.
#
# Bản đầu của stub này bỏ qua đúng chỗ đó, nên harness xanh trong khi đường
# deploy thật chạy migration/sync thêm hai lượt mỗi lần deploy. Mô phỏng ở đây
# để test nói về hành vi thật chứ không về chuỗi ký tự.
case "$_tat_ca" in
    *" run "*)
        case "$_tat_ca" in
            *--entrypoint*)
                : # entrypoint bị đè ⇒ không chạy gì trước lệnh
                ;;
            *)
                if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" != "false" ]; then
                    echo "entrypoint: alembic upgrade head" >> "$QLTS_STUB_LOG"
                fi
                if [ "${RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP:-true}" != "false" ]; then
                    echo "entrypoint: sync_notification_rules" >> "$QLTS_STUB_LOG"
                fi
                ;;
        esac
        ;;
esac

# @MO_HINH_CUA_GHI@
case "$_tat_ca" in
    *app.scripts.canh_bao_menu_tung_vai*)
        # Lượt L3a — công cụ CẢNH BÁO menu từng vai (one-off sau `_dcg_pha xong`, không phải cổng).
        # `STUB_CANH_BAO_MENU`: khong (mặc định) | co | loi (rc 1) | rong (rc 0, không in gì). Biến của
        # SÂN KHẤU, không phải bypass trong script production.
        case "${STUB_CANH_BAO_MENU:-khong}" in
            co)   printf 'VAI=officer THUA=/reopen-requests\nCANH_BAO_MENU=CO\n'; exit 0 ;;
            loi)  exit 1 ;;
            rong) exit 0 ;;
            *)    printf 'CANH_BAO_MENU=KHONG\n'; exit 0 ;;
        esac
        ;;
    *app.scripts.kiem_hop_dong_menu*)
        # Lượt L1b — công cụ hợp đồng menu (G2 `exec -T` trên backend đang chạy; G3 `run --rm`
        # trên ảnh mới). `STUB_HOP_DONG_MENU`: dat (mặc định) | do (rc 1) | thieu-dong (rc 0, không
        # có KET_QUA=DAT). Biến của SÂN KHẤU, không phải bypass trong script production.
        case "${STUB_HOP_DONG_MENU:-dat}" in
            do)         printf 'HOP_DONG=1\nTOI_THIEU=2\nSO_MUC=52/52\nKET_QUA=DO\n'; exit 1 ;;
            thieu-dong) printf 'HOP_DONG=2\n'; exit 0 ;;
            *)          printf 'HOP_DONG=2\nTOI_THIEU=0\nSO_MUC=52/52\nKET_QUA=DAT\n'; exit 0 ;;
        esac
        ;;
    *compose*" config "*)
        # `_ra_dan_xuat_dich_vu` hỏi MODEL Compose để dẫn xuất danh sách service
        # phải ghim, thay cho một hằng chép tay. Sân khấu này khai BỐN service
        # ứng dụng — đó là thế giới mà bộ test này mô phỏng.
        #
        # ⚠️ Bất biến "bản ghim phủ HẾT tập bị build" KHÔNG thuộc về đây: nó đọc
        # `docker-compose.yml` THẬT và có một tầng chủ sở hữu duy nhất là
        # `tests/unit/test_rollback_asset_contract.py`. Khai lại 5 ảnh ở đây là
        # đẻ ra một nguồn chuẩn thứ hai, rồi hai bản sẽ trôi khỏi nhau.
        #
        # `STUB_COMPOSE_CONFIG` lái các ca HỎNG — nó là biến của SÂN KHẤU, không
        # phải bypass trong script production.
        case "${STUB_COMPOSE_CONFIG:-ok}" in
            rong)  exit 0 ;;
            hong)  printf 'khong phai json\n'; exit 0 ;;
            rc)    exit 77 ;;
            thieu) printf '{"services": {"postgres": {"image": "postgres:16"}}}\n'; exit 0 ;;
        esac
        cat <<'__QLTS_JSON__'
{"services": {
  "backend":       {"build": {"context": "./Backend_FastAPI", "dockerfile": "Dockerfile"}},
  "celery-worker": {"build": {"context": "./Backend_FastAPI", "dockerfile": "Dockerfile"}},
  "celery-beat":   {"build": {"context": "./Backend_FastAPI", "dockerfile": "Dockerfile"}},
  "frontend":      {"build": {"context": "./frontend", "dockerfile": "Dockerfile"}},
  "postgres":      {"image": "postgres:16-alpine"},
  "redis":         {"image": "redis:7-alpine"}
}}
__QLTS_JSON__
        exit 0
        ;;
    *" ps -q "*)
        # Step 3b/8c hỏi ID container theo TỪNG service. Khác hẳn `ps -aq` của
        # vòng chờ health bên dưới — đừng gộp hai giao thức làm một.
        for _sv in backend celery-worker celery-beat frontend; do
            case "$_tat_ca" in
                *" $_sv"*)
                    # Kịch bản "thiếu một container": trả RỖNG đúng như compose
                    # khi service không chạy (và vẫn exit 0 — đó mới là cái bẫy).
                    if [ "${STUB_PS_Q_THIEU:-}" = "$_sv" ]; then exit 0; fi
                    # Biến thể theo GIAI ĐOẠN: chỉ hỏng ở Step 8c. Không có nó
                    # thì Step 3b đỏ trước và nhánh lỗi của 8c không bao giờ
                    # được thi hành.
                    # Mốc là lệnh DỰNG container mới của Step 8, KHÔNG phải
                    # `build --parallel`: từ vá 12-10-2026 Step 4c (sau build)
                    # cũng đọc `ps -q` của celery-*/backend, nên mốc "sau build"
                    # làm ca 8c đỏ ở 4c — xanh vì lý do khác.
                    if [ "${STUB_PS_Q_THIEU_SAU_BUILD:-}" = "$_sv" ] \
                       && grep -q 'up -d backend celery-worker celery-beat' "$QLTS_STUB_LOG"; then exit 0; fi
                    _cid_gia "$_sv"; exit 0 ;;
            esac
        done
        echo "STUB: 'ps -q' cho service KHÔNG nhận diện được: $_tat_ca" >&2
        exit 92
        ;;
    "tag "*)
        # `STUB_TAG_RC` làm hỏng NGAY lệnh tag đầu tiên. Để dựng ca "hỏng GIỮA
        # CHỪNG" (đã tạo 1–3 tag rồi mới gãy) cần đếm lần gọi: dòng log của
        # chính lệnh này đã được ghi ở đầu tệp, nên phép đếm bao gồm nó.
        if [ -n "${STUB_TAG_FAIL_AT:-}" ]; then
            _lan=$(grep -c '^docker tag ' "$QLTS_STUB_LOG")
            if [ "$_lan" = "$STUB_TAG_FAIL_AT" ]; then exit 1; fi
            exit 0
        fi
        exit "${STUB_TAG_RC:-0}"
        ;;
    "image inspect"*)
        # Cổng chống va chạm hỏi "tag này CÓ chưa?". Mặc định là CHƯA (exit 1).
        # Trả 0 ở đây nghĩa là "đã tồn tại" ⇒ deploy phải từ chối ghi đè.
        exit "${STUB_IMAGE_INSPECT_RC:-1}"
        ;;
    *pg_isready*)
        exit "${STUB_PGISREADY_RC:-0}"
        ;;
    *pg_dump*)
        if [ "${STUB_PGDUMP_RC:-0}" != "0" ]; then exit "${STUB_PGDUMP_RC}"; fi
        # Ca "dump rỗng": thoát 0 mà không in gì, đúng như pg_dump chết giữa
        # chừng sau khi `>` đã tạo tệp.
        if [ "${STUB_PGDUMP_EMPTY:-0}" = "1" ]; then exit 0; fi
        printf -- '-- ban sao gia\nSELECT 1;\n'
        exit 0
        ;;
    *preflight_config*)
        # Khớp CẢ ``scripts/preflight_config.py`` lẫn ``-m scripts.preflight_config``:
        # mốc phải bám hành vi, không bám cách viết lệnh. Bản trước chỉ khớp
        # đuôi ``.py`` nên khi lệnh đổi sang module mode, stub im lặng trả 0 và
        # ba ca P2 xanh trong khi cổng không còn được kiểm.
        exit "${STUB_PREFLIGHT_RC:-0}"
        ;;
    *pre_deploy_check.py*)
        exit "${STUB_PREDEPLOY_RC:-0}"
        ;;
    *"alembic upgrade head"*)
        exit "${STUB_ALEMBIC_RC:-0}"
        ;;
    *" ps -aq "*)
        # Cổng health đọc ID container rồi hỏi `docker inspect`, KHÔNG grep một
        # dòng chữ dành cho người đọc.
        #
        # Bản trước của stub này trả "qlts-gia   running   healthy" cho MỌI lệnh
        # chứa " ps ", tức nó bám đúng bản cài đặt CÓ LỖI (`ps <svc> | grep -q
        # healthy`). Hệ quả: vòng chờ luôn thoát ở vòng đầu, nên nhánh quá hạn
        # CHƯA TỪNG được thi hành trong bất kỳ ca nào — guard xanh mà không canh
        # gì. Nay stub mô phỏng đúng giao thức: một ID cho mỗi service.
        case "$_tat_ca" in
            *" backend"*)  _cid_gia backend  ; exit 0 ;;
            *" frontend"*) _cid_gia frontend ; exit 0 ;;
        esac
        echo "STUB: 'ps -aq' cho service KHÔNG nhận diện được: $_tat_ca" >&2
        exit 90
        ;;
    inspect*)
        # Trả theo ĐÚNG trường được hỏi. Định dạng lạ ⇒ FAIL to tiếng, tuyệt đối
        # không im lặng trả rỗng: chuỗi rỗng trôi qua mọi phép so và biến một
        # thay đổi giao thức thành một ca xanh giả.
        case "$_tat_ca" in
            *".Image"*)
                # Image ID của container đang chạy — thứ Step 3b ghim, và thứ
                # Step 8c ghi vào marker. Một service có thể bị "đổi ảnh" qua
                # STUB_IMG_LECH để dựng ca marker lệch.
                for _sv in backend celery-worker celery-beat frontend; do
                    case "$_tat_ca" in
                        *"$(_cid_gia "$_sv")"*)
                            if [ "${STUB_IMG_LECH:-}" = "$_sv" ]; then
                                _z=9999999999999999
                                echo "sha256:$_z$_z$_z$_z"
                            elif [ "${STUB_IMG_RONG:-}" = "$_sv" ]; then
                                echo ""
                            elif [ "${STUB_IMG_RONG_SAU_BUILD:-}" = "$_sv" ] \
                                 && grep -q 'build --parallel' "$QLTS_STUB_LOG"
                            then
                                echo ""
                            else
                                case "$_sv" in
                                    backend)       _k=b ;;
                                    celery-worker) _k=c ;;
                                    celery-beat)   _k=d ;;
                                    frontend)      _k=f ;;
                                esac
                                _r=$_k$_k$_k$_k$_k$_k$_k$_k
                                echo "sha256:$_r$_r$_r$_r$_r$_r$_r$_r"
                            fi
                            exit 0 ;;
                    esac
                done
                echo "STUB: '{{.Image}}' container lạ: $_tat_ca" >&2
                exit 93
                ;;
            *".State.Status"*)
                case "$_tat_ca" in
                    *"$(_cid_gia frontend)"*) echo "${STUB_STATUS_FRONTEND:-running}" ;;
                    *)              echo "${STUB_STATUS_BACKEND:-running}"  ;;
                esac
                exit 0
                ;;
            *".State.Health"*)
                case "$_tat_ca" in
                    *"$(_cid_gia frontend)"*) echo "${STUB_HEALTH_FRONTEND:-healthy}" ;;
                    *)              echo "${STUB_HEALTH_BACKEND:-healthy}"  ;;
                esac
                exit 0
                ;;
            *".State.ExitCode"*)
                echo "${STUB_EXITCODE:-0}"
                exit 0
                ;;
        esac
        echo "STUB: 'docker inspect' với định dạng KHÔNG nhận diện được: $_tat_ca" >&2
        exit 91
        ;;
    *)
        # Các họ lệnh còn lại (up/build/exec/run/…) vốn trả 0 trên đường thuận
        # lợi. Chúng vẫn được GHI vào $QLTS_STUB_LOG ở đầu tệp, nên một lệnh
        # ngoài dự kiến đọc lại được, không biến mất.
        exit 0
        ;;
esac
"""
assert _STUB_DOCKER.count("# @MO_HINH_CUA_GHI@\n") == 1, "stub docker mất dấu chèn mô hình cửa ghi"
_STUB_DOCKER = _STUB_DOCKER.replace("# @MO_HINH_CUA_GHI@\n", _MANH_STUB_CUA_GHI, 1)

_STUB_GIT = r"""#!/usr/bin/env bash
case "$1" in
    rev-parse) echo "1111111111111111111111111111111111111111" ;;
    pull)      echo "[git gia] pull" ;;
    log)       : ;;
    # Step 4 hỏi cây `nginx/` có đúng HEAD không. Phép so với git THẬT: test_nginx_template_packaging.py.
    status)    printf '%s' "${STUB_GIT_NGINX_LECH:-}"
               [ "${STUB_CHAM_NGINX:-}" != ngay-sau-lan-so ] || { : > nginx/templates/la; rm nginx/templates/la; }
               exit "${STUB_GIT_STATUS_RC:-0}" ;;
    *)         : ;;
esac
exit 0
"""

#: Lượt L1b — `curl` giả cho phép đo G3 (`/api/me/navigation` qua SNI thật, không phiên ⇒ 401).
#: Không có nó thì sân khấu gọi `curl` THẬT tới 127.0.0.1:443 của máy chạy test.
_STUB_CURL = r"""#!/usr/bin/env bash
echo "curl $*" >> "$QLTS_STUB_LOG"
printf '%s' "${STUB_CURL_MA:-401}"
exit 0
"""

_STUB_NGINX_APPLY = r"""#!/usr/bin/env bash
echo "nginx-apply $*" >> "$QLTS_STUB_LOG"
exit 0
"""

# Step 4 gọi `scripts/nginx-anh-nen.sh chuan-bi` (ảnh nền nginx vào image store
# ngay TRƯỚC build, trước 4c). Hành vi thật của script được kiểm ở
# test_nginx_template_packaging.py; ở đây chỉ cần dấu vết lượt gọi, ngân sách
# TỔNG của bước (F101) + cần gạt mã thoát. Một nguồn cho cả hai bộ deploy
# (test_deploy_ghim_sha import hằng này).
_STUB_NGINX_ANH_NEN = r"""#!/usr/bin/env bash
echo "nginx-anh-nen $*" >> "$QLTS_STUB_LOG"
echo "nginx-anh-nen ngan_sach=${QLTS_NGINX_NEN_NGAN_SACH:-KHONG_DAT}" >> "$QLTS_STUB_LOG"
exit "${STUB_NGINX_ANH_NEN_RC:-0}"
"""

# Nhánh lùi của Step 4c đo nginx ĐANG PHỤC VỤ bằng `scripts/nginx-verify.sh`.
# Một nguồn cho cả hai bộ deploy (test_deploy_ghim_sha import hằng này).
_STUB_NGINX_VERIFY = r"""#!/usr/bin/env bash
echo "nginx-verify $*" >> "$QLTS_STUB_LOG"
# Vòng 6: STUB_NGINX_VERIFY_TREO=1 — kiểm PII (thông tin) treo.
if [ "${STUB_NGINX_VERIFY_TREO:-0}" = "1" ]; then
    [ -f "${QLTS_STUB_LOG}.treo" ] || date +%s.%N > "${QLTS_STUB_LOG}.treo"
    sleep "${STUB_TREO_GIAY:-3600}"
fi
exit "${STUB_NGINX_VERIFY_RC:-0}"
"""

_STUB_ROLLBACK_PREFLIGHT = r"""#!/usr/bin/env bash
# Ghi lại HỢP ĐỒNG chứ không chỉ "đã được gọi": ba biến này là toàn bộ giao
# diện giữa deploy.sh và preflight. Một lượt gọi thiếu `LOCAL_ONLY=1` sẽ đi
# nhánh GHCR và dừng ở cổng đăng nhập — test phải thấy được điều đó.
_L="$QLTS_STUB_LOG"
echo "rollback-preflight tag=${QLTS_ROLLBACK_TAG:-KHONG_DAT}" >> "$_L"
echo "rollback-preflight local_only=${QLTS_ROLLBACK_LOCAL_ONLY:-KHONG_DAT}" >> "$_L"
echo "rollback-preflight manifest=${QLTS_ROLLBACK_MANIFEST:-KHONG_DAT}" >> "$_L"
if [ -f "${QLTS_ROLLBACK_MANIFEST:-/khong-co}" ]; then
    echo "rollback-preflight manifest_ton_tai=1" >> "$QLTS_STUB_LOG"
fi
exit "${STUB_ROLLBACK_PREFLIGHT_RC:-0}"
"""

# Bản đồ image ID phải TRÙNG KHÍT với `docker` giả ở trên. Lệch một ký tự là
# mọi ca marker-khớp biến thành ca marker-lệch mà không ai nhận ra.
_ANH_GIA = {
    "backend": "sha256:" + "b" * 64,
    "celery-worker": "sha256:" + "c" * 64,
    "celery-beat": "sha256:" + "d" * 64,
    "frontend": "sha256:" + "f" * 64,
}
_DICH_VU_RA = ("backend", "celery-worker", "celery-beat", "frontend")
_SHA_CU = "a" * 40          # SHA trong marker = phiên bản ĐANG chạy
_SHA_MOI = "1" * 40         # `git` giả trả cái này cho rev-parse = phiên bản MỚI

_MOC_BUILD = "build --parallel"
_MOC_TAG_ANH = "docker tag"
_MOC_PREFLIGHT_RA = "rollback-preflight tag="

_ENV_PRODUCTION = (
    "DOMAIN=vidu.test\n"
    "POSTGRES_USER=qlts\n"
    "POSTGRES_DB=qlts_production\n"
    "POSTGRES_PASSWORD=matkhau-gia\n"
)

_bo_qua_neu_khong_posix = pytest.mark.skipif(
    os.name == "nt" or shutil.which("bash") is None,
    reason="cần bash và PATH kiểu POSIX để chạy thật scripts/deploy.sh",
)

# `bash` mà `_chay_deploy` gọi: CÙNG hàm chọn bash với test_nginx_template_packaging.py (một nguồn, Codex L1b
# lượt 2 K5) — KHÔNG gọi "bash" trần (trên Windows CreateProcess ra `System32\bash.exe` của WSL trước PATH).
from tests._bash_that import tim_bash  # noqa: E402

_BASH = tim_bash()


def _chi_chay_tren_posix() -> None:
    """Cổng của `_chay_deploy`: chạy TRỌN deploy.sh chỉ trên POSIX (CI Linux, container).

    Trên Windows sân khấu không dựng được (Git Bash không có `flock`, đường dẫn kiểu Windows trong stub…) nên
    mọi ca đều đỏ vì môi trường, và mỗi lượt là một lần thử gọi lệnh qua PATH của máy. Bỏ qua TRƯỚC khi chạy.
    Linux thiếu bash là lỗi môi trường ⇒ ĐỎ, không bỏ qua (số ca chạy trên CI không được âm thầm giảm).
    """
    if os.name == "nt":
        pytest.skip("chạy trọn scripts/deploy.sh cần POSIX (CI Linux / container) — Windows bỏ qua")
    if _BASH is None:
        pytest.fail("không tìm thấy bash chạy được để chạy scripts/deploy.sh")


def _cid_gia(sv: str) -> str:
    """CID giả — ID ĐẦY ĐỦ 64 hex thường, đúng hợp đồng production.

    Phải khớp từng byte với hàm `_cid_gia` trong stub `docker`: marker do
    script ghi lấy CID từ stub, còn các ca kiểm ở đây so chuỗi trên tệp.
    """
    ky = {"backend": "1", "celery-worker": "2", "celery-beat": "3",
          "frontend": "4"}.get(sv, "5")
    return ky * 64


def _noi_dung_marker(sha: str = _SHA_CU, anh: dict[str, str] | None = None) -> str:
    """Marker hợp lệ: SHA đang chạy + image ID của bốn container đang chạy."""
    anh = anh if anh is not None else _ANH_GIA
    dong = [
        "# marker-version\t1",
        f"# deployed-sha\t{sha}",
        "# deployed-at\t2026-09-18T00:00:00Z",
    ]
    dong += [f"{s}\t{anh[s]}\t{_cid_gia(s)}" for s in _DICH_VU_RA if s in anh]
    return "\n".join(dong) + "\n"


# --- NGỮ CẢNH production: root + root:root ----------------------------------
# `deploy.sh` đòi uid 0 và `700 root:root` / `600 root:root`. Runner của
# required CI (`runs-on: ubuntu-latest`, KHÔNG khai `container:`) chạy dưới một
# user thường, nên sandbox KHÔNG dựng được trạng thái ấy thật. Đo ngày
# 21-09-2026 trên cùng một cây: chạy non-root cho **83 failed / 354 passed /
# 1 skipped**, chạy root cho **437 passed / 1 skipped**. Nghĩa là "xanh ở máy"
# đã KHÔNG chứng minh gì về PR gate.
#
# Harness này vốn ĐÃ mô phỏng `docker`, `git`, `mktemp`, `mv`, `ln`… bằng stub
# trên PATH. Chủ sở hữu và uid là mảnh còn thiếu của đúng lớp mô phỏng ấy.
#
# ⚠️ Hai shim dưới đây KHÔNG nới cổng của mã production — `deploy.sh` vẫn đòi
# đúng `0` và đúng `root:root`. Chúng dựng NGỮ CẢNH mà cổng ấy được thiết kế để
# chạy trong đó. Và mỗi cổng vẫn có ca riêng lái shim sang giá trị SAI
# (`QLTS_TEST_UID`, `QLTS_TEST_CHU_SO_HUU`) để chứng minh nó còn canh — trước
# bản vá này cổng uid KHÔNG có ca nào, nó chỉ "tình cờ xanh" vì người chạy
# đang là root.
_SHIM_NGU_CANH_STAT = """#!/usr/bin/env bash
# Thay ĐÚNG trường `%U:%G`, và CHỈ cho đường dẫn nằm trong sandbox của test.
# Mọi trường khác (`%a`, `%s`, `%h`, `%d:%i`) vẫn là giá trị THẬT của tệp thật.
_THAT=/usr/bin/stat
if [ "${1:-}" = "-c" ] && [ -n "${2:-}" ]; then
    _dang="$2"
    _dich="${@: -1}"
    case "$_dich" in
        "${QLTS_TEST_SANDBOX:-/khong/bao/gio/khop}"/*)
            _dang=${_dang//%U:%G/${QLTS_TEST_CHU_SO_HUU:-root:root}} ;;
    esac
    shift 2
    exec "$_THAT" -c "$_dang" "$@"
fi
exec "$_THAT" "$@"
"""

_SHIM_STAT = """#!/usr/bin/env bash
# Lớp mỏng. Ca kiểm nào cần can thiệp `stat` thì GHI ĐÈ tệp này, và PHẢI kết
# bằng `exec _ngu_canh_stat "$@"` chứ không phải `/usr/bin/stat` — nếu không,
# chính ca đó tự đánh rơi ngữ cảnh chủ sở hữu rồi đỏ vì một lý do khác hẳn.
exec _ngu_canh_stat "$@"
"""

_SHIM_ID = """#!/usr/bin/env bash
if [ "$#" = "1" ] && [ "${1:-}" = "-u" ]; then
    printf '%s\\n' "${QLTS_TEST_UID:-0}"
    exit 0
fi
exec /usr/bin/id "$@"
"""



def _viet_shim_ngu_canh(goc: Path) -> None:
    """Ghi ba shim ngữ cảnh vào `bin/` — dùng chung cho MỌI bộ test deploy."""
    for ten, than in (
        ("bin/_ngu_canh_stat", _SHIM_NGU_CANH_STAT),
        ("bin/stat", _SHIM_STAT),
        ("bin/id", _SHIM_ID),
    ):
        duong = goc / ten
        duong.write_text(than, encoding="utf-8", newline="\n")
        duong.chmod(0o755)


def _sandbox_cua(goc: Path) -> str:
    """Gốc sandbox mà shim `stat` coi là "trong phạm vi" — CHA của `goc`.

    Lấy cha chứ không lấy chính `goc`: vài ca cố ý đẩy `$OPS` hoặc nạn nhân
    symlink ra NGOÀI cây dự án (`ops_ngoai_pham_vi`, `nan_nhan_*`) và vẫn cần
    ngữ cảnh chủ sở hữu ở đó, nếu không chúng sẽ đỏ vì lý do sai.
    """
    return str(goc.parent)


def _dung_san_khau(
    tmp_path: Path,
    deploy_sh: str | None = None,
    marker: str | None = "MAC_DINH",
    env_them: str = "",
) -> Path:
    """Dựng một cây dự án tối thiểu đủ để `scripts/deploy.sh` chạy tới Step 8.

    ``marker``: ``"MAC_DINH"`` ⇒ marker hợp lệ khớp 4/4 (đường thuận lợi);
    ``None`` ⇒ KHÔNG tạo marker; chuỗi khác ⇒ ghi nguyên văn chuỗi đó.
    """
    goc = tmp_path / "qlts"
    (goc / "scripts").mkdir(parents=True)
    (goc / "nginx" / "templates").mkdir(parents=True)
    (goc / "bin").mkdir()
    _viet_shim_ngu_canh(goc)
    # Hop dong MOI cua deploy.sh: $OPS phai duoc cap quyen TRUOC; script
    # KHONG con "mkdir -p" + "chmod 700" de sua ho. Fixture phai dung dung
    # trang thai production, khong phai trang thai tien cho test.
    (goc / "ops").mkdir(mode=0o700)
    os.chmod(goc / "ops", 0o700)
    if marker is not None:
        than = _noi_dung_marker() if marker == "MAC_DINH" else marker
        _mk = goc / "ops" / "last-deploy.marker"
        _mk.write_text(than, encoding="utf-8", newline="\n")
        # Step 8c tu choi thay mot marker sai quyen; 600 la quyen that.
        os.chmod(_mk, 0o600)

    noi_dung = deploy_sh if deploy_sh is not None else _DEPLOY.read_text(encoding="utf-8")
    (goc / "scripts" / "deploy.sh").write_text(noi_dung, encoding="utf-8", newline="\n")
    for ten, than in (
        ("scripts/nginx-apply.sh", _STUB_NGINX_APPLY),
        ("scripts/nginx-verify.sh", _STUB_NGINX_VERIFY),
        ("scripts/nginx-anh-nen.sh", _STUB_NGINX_ANH_NEN),
        ("scripts/rollback-preflight.sh", _STUB_ROLLBACK_PREFLIGHT),
        ("bin/docker", _STUB_DOCKER),
        ("bin/git", _STUB_GIT),
        ("bin/curl", _STUB_CURL),
    ):
        duong = goc / ten
        duong.write_text(than, encoding="utf-8", newline="\n")
        duong.chmod(0o755)
    # Lượt L1b G2: công cụ đọc `frontend/nav-contract.json` là bản THẬT (không stub); giao diện của
    # sân khấu chưa đòi hợp đồng (0) ⇒ G2 bỏ qua; G3 vẫn chạy (stub docker trả KET_QUA=DAT).
    shutil.copy(_DEPLOY.parent / "nav_contract_gate.py", goc / "scripts" / "nav_contract_gate.py")
    (goc / "frontend").mkdir()
    (goc / "frontend" / "nav-contract.json").write_text(
        '{"required_nav_contract": 0}\n', encoding="utf-8", newline="\n"
    )

    (goc / ".env.production").write_text(
        _ENV_PRODUCTION + env_them, encoding="utf-8", newline="\n"
    )
    (goc / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8", newline="\n")
    (goc / "nginx" / "templates" / "default.conf.template").write_text(
        "server { server_name ${DOMAIN}; }\n", encoding="utf-8", newline="\n"
    )
    return goc


def _chay_deploy(
    goc: Path, _giu_nhat_ky: bool = False, _boc: str | None = None, **kich_ban: str
) -> tuple[subprocess.CompletedProcess, str]:
    """Chạy `scripts/deploy.sh` của sân khấu.

    ``_boc`` (vòng 7b): đoạn bash chạy TRƯỚC `bash scripts/deploy.sh` trong CÙNG một
    shell (vd. lấy khoá fd 9 như deploy.yml) — None = gọi thẳng như cũ.

    ``_giu_nhat_ky=True`` (vòng 4): KHÔNG xoá nhật ký lệnh/hành vi của lượt trước —
    mô hình container của stub suy trạng thái từ nhật ký, nên lượt "đi tiếp" phải
    thấy đúng các container mà lượt đỏ đã dừng. Chuỗi trả về vẫn là TOÀN BỘ nhật ký.
    """
    nhat_ky = goc / "lenh.log"
    if not _giu_nhat_ky or not nhat_ky.exists():
        nhat_ky.write_text("", encoding="utf-8")
    if not _giu_nhat_ky or not (goc / "lenh.log.goi").exists():
        # Nhật ký HÀNH VI (vòng 3b): stub ghi stdin + argv của mọi lời gọi docker.
        (goc / "lenh.log.goi").write_text("", encoding="utf-8")
        # Vòng 6c: tiến trình cha của từng lời gọi (có `timeout <hạn>` hay không).
        (goc / "lenh.log.cha").write_text("", encoding="utf-8")
    moi_truong = {
        **os.environ,
        # `os.pathsep`, không ":" (Codex L1b lượt 2 K5): trên Windows ":" dán stub với mục PATH kế tiếp thành một
        # mục hỏng ⇒ `docker` rơi về bản THẬT của máy. Khoá: `test_chay_deploy_noi_path_bang_os_pathsep`.
        "PATH": f"{goc / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        "QLTS_STUB_LOG": str(nhat_ky),
        # Mặc định của script là /opt/qlts-ops/rollback — tuyệt đối không để
        # test ghi ra đó. Trỏ vào tmp_path để mỗi ca có ops dir riêng.
        "QLTS_ROLLBACK_OPS_DIR": str(goc / "ops"),
        # Ngữ cảnh production mà shim `stat`/`id` mô phỏng.
        "QLTS_TEST_SANDBOX": _sandbox_cua(goc),
        # Vòng 7b: khoá VPS của RIÊNG sân khấu này (mặc định /run/lock/… là của máy).
        "QLTS_KHOA_DEPLOY": str(goc / "deploy.lock"),
    }
    # Vòng 7b: khoá kế thừa chỉ do ca nào cần tự dựng (qua `_boc`).
    moi_truong.pop("QLTS_KHOA_DEPLOY_FD", None)
    # Cùng lý do với ba cờ entrypoint bên dưới: hai biến thoát hiểm PHẢI đến từ
    # kịch bản của test. Nếu môi trường người chạy đang đặt chúng thì mọi ca
    # fail-closed sẽ xanh giả vì khối asset bị bỏ qua hoàn toàn.
    # `QLTS_TEST_UID` / `QLTS_TEST_CHU_SO_HUU` cũng vậy: chúng lái shim ngữ
    # cảnh, nên một biến còn sót trong shell người chạy sẽ làm cả hai ca cổng
    # uid và chủ sở hữu xanh giả.
    for co in ("QLTS_SKIP_ROLLBACK_ASSET", "QLTS_SKIP_ROLLBACK_ASSET_REASON",
               "QLTS_TEST_UID", "QLTS_TEST_CHU_SO_HUU"):
        moi_truong.pop(co, None)
    # Ba cờ này quyết định stub có mô phỏng entrypoint hay không, nên chúng
    # PHẢI đến từ kịch bản của test chứ không từ môi trường người chạy. Bỏ sót
    # chỗ này thì `docker compose run ... -e RUN_MIGRATIONS_ON_STARTUP=false`
    # (đúng cách chạy test tại máy) làm ca kiểm ngược đỏ oan, và tệ hơn: nếu
    # ai đó chạy với `=true` thì ca P1 xanh mà chẳng chứng minh gì.
    for co in (_CO_MIGRATION, _CO_SYNC, _CO_CASBIN):
        moi_truong.pop(co, None)
    # Lượt L1b: cờ G2 (triển khai nguội) chỉ được đến từ kịch bản của test.
    # Lượt L3a: biến lái công cụ cảnh báo menu (K-L3a-8e) cũng chỉ đến từ kịch bản của test.
    for co in ("QLTS_G2_TRIEN_KHAI_NGUOI_ENABLED", "STUB_HOP_DONG_MENU", "STUB_CURL_MA", "STUB_CANH_BAO_MENU"):
        moi_truong.pop(co, None)
    moi_truong.update(kich_ban)
    _chi_chay_tren_posix()
    ket = subprocess.run(
        [_BASH, "scripts/deploy.sh"] if _boc is None else [_BASH, "-c", _boc + "\nbash scripts/deploy.sh"],
        cwd=str(goc),
        env=moi_truong,
        # stdin RỖNG xác định: stub đọc stdin của từng lời gọi docker để biết dữ
        # liệu nào được đẩy vào container (vòng 3b) — không được treo vì kế thừa
        # một pipe còn mở của tiến trình chạy test.
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return ket, nhat_ky.read_text(encoding="utf-8")


def _chup_lenh_cua_chay_deploy(tmp_path: Path, monkeypatch) -> tuple[Path, dict]:
    """Gọi `_chay_deploy` với `subprocess.run` GIẢ: KHÔNG chạy gì, chỉ chụp lệnh + môi trường nó định chạy.

    Cổng POSIX được gỡ trong ca để đo được cả trên Windows (máy dev) lẫn Linux (CI) — chính dòng chọn lệnh /
    PATH mới là thứ được khoá, không phải deploy.sh.
    """
    bat: dict = {}

    def _run_gia(lenh, **kw):
        bat["lenh"], bat["env"] = lenh, kw.get("env")
        return subprocess.CompletedProcess(lenh, 0, "", "")

    monkeypatch.setattr(sys.modules[__name__], "_chi_chay_tren_posix", lambda: None)
    monkeypatch.setattr(subprocess, "run", _run_gia)
    goc = tmp_path / "san-khau"
    goc.mkdir()
    _chay_deploy(goc)
    assert "lenh" in bat, "_chay_deploy không gọi subprocess.run — phép chụp hỏng"
    return goc, bat


def test_chay_deploy_noi_path_bang_os_pathsep(tmp_path: Path, monkeypatch) -> None:
    """Stub `bin/` của sân khấu đứng ĐẦU PATH, nối bằng `os.pathsep` (Codex L1b lượt 2 K5).

    Giả lập Windows bằng `os.pathsep = ";"` để ca bắt được cả trên CI Linux: nối bằng ":" trần thì trên Linux
    trùng `os.pathsep` (đột biến tương đương), còn trên Windows dán stub với mục PATH kế tiếp ⇒ `docker` thật.
    """
    monkeypatch.setattr(os, "pathsep", ";")
    goc, bat = _chup_lenh_cua_chay_deploy(tmp_path, monkeypatch)
    assert bat["env"]["PATH"] == f"{goc / 'bin'};{os.environ.get('PATH', '')}", bat["env"]["PATH"][:200]


def test_chay_deploy_goi_bash_da_kiem_khong_goi_bash_tran(tmp_path: Path, monkeypatch) -> None:
    """`_chay_deploy` gọi ĐÚNG bash do `tim_bash()` chọn (một nguồn với test nginx), không "bash" trần.

    "bash" trần trên Windows: CreateProcess tìm `System32` trước PATH ⇒ `bash.exe` của WSL, nơi docker giả của
    tiến trình test không che được docker thật (Codex L1b lượt 2 K5).
    """
    assert _BASH, "tim_bash() không tìm được bash nào chạy được"
    _, bat = _chup_lenh_cua_chay_deploy(tmp_path, monkeypatch)
    assert bat["lenh"] == [_BASH, "scripts/deploy.sh"], bat["lenh"]


# =============================================================================
# Vòng 3b — phát hiện theo HÀNH VI (đọc "$QLTS_STUB_LOG.goi" do stub ghi)
# =============================================================================
# Review độc lập 13-10 trên 57b21155: phép "không phát lại" cũ chỉ nhận dòng có
# `postgres psql` mà thiếu ` -c ` ⇒ `exec -T postgres sh -c 'psql …' < bản_sao`
# LỌT (59 passed). Nay hỏi DỮ LIỆU đi đâu và lệnh nào chạm vào container, bất kể
# cách viết. Ba luật phát lại, mỗi luật một ca kiểm ngược riêng
# (`test_deploy_dong_cua_ghi.py::test_kiem_nguoc_phat_lai_bien_the`):
#   R1 — kể từ mốc alembic, MỌI `exec` (vào bất kỳ container/service nào) phải
#        đúng dạng phép đo `_dcg_psql`: `psql … -c <câu>`, không `-f`/`--file`,
#        câu không mở đầu bằng lệnh `\` của psql, VÀ stdin rỗng;
#   R2 — không lời gọi docker nào nhận stdin chứa nội dung bản sao;
#   R3 — không lời gọi docker nào mang nội dung bản sao trong đối số, hay trỏ tới
#        một tệp chứa bản sao (`docker cp`, `-v nguồn:đích`, `--mount source=`…).
_DAU_BAN_SAO = "ban sao gia"   # đầu ra `pg_dump` của stub chứa chuỗi này


def _cac_loi_goi(goc: Path) -> list[dict]:
    """Mọi lời gọi `docker` của lượt chạy, theo thứ tự, kèm thông tin stdin."""
    import base64

    ra: list[dict] = []
    p = goc / "lenh.log.goi"
    for dong in p.read_text(encoding="utf-8").splitlines():
        n, sha, vao, doi_so, b64 = dong.split("\t")
        tho = base64.b64decode(b64) if b64 else b""
        args = [a.decode("utf-8", "replace") for a in tho.split(b"\0")[:-1]]
        ra.append({"stdin_byte": int(n), "stdin_sha": sha, "stdin_ban_sao": vao == "1",
                   "doi_so_ban_sao": doi_so == "1", "args": args})
    return ra


def _vi_tri_alembic(goi: list[dict]) -> int:
    """Chỉ số lời gọi migration (`… upgrade head`) đầu tiên; -1 nếu không có."""
    for i, g in enumerate(goi):
        a = g["args"]
        if any(a[k] == "upgrade" and a[k + 1] == "head" for k in range(len(a) - 1)):
            return i
    return -1


_CO_EXEC_KEM_GIA_TRI = {"-u", "--user", "-e", "--env", "-w", "--workdir", "--index", "--detach-keys", "--env-file"}


def _tach_exec(args: list[str]) -> tuple[str, list[str]] | None:
    """`docker [compose …|container] exec [cờ] ĐÍCH lệnh…` ⇒ (ĐÍCH, lệnh); không phải exec ⇒ None."""
    if "exec" not in args:
        return None
    j = args.index("exec") + 1
    while j < len(args) and args[j].startswith("-"):
        j += 2 if args[j] in _CO_EXEC_KEM_GIA_TRI else 1
    if j >= len(args):
        return None
    return args[j], args[j + 1:]


def _la_phep_do_psql(lenh: list[str]) -> bool:
    """Đúng dạng `_dcg_psql`: `psql … -c <câu>`, không `-f`/`--file`, câu không mở bằng `\\`."""
    if not lenh or lenh[0] != "psql" or "-c" not in lenh:
        return False
    k = lenh.index("-c")
    if k + 1 >= len(lenh) or lenh[k + 1].lstrip().startswith("\\"):
        return False
    return not any(t in ("-f", "--file") or t.startswith("--file=") for t in lenh)


def _vi_pham_phat_lai(goc: Path, tu: int = 0) -> list[str]:
    """Các vi phạm "KHÔNG phát lại bản sao" (R1/R2/R3) kể từ lời gọi thứ ``tu``; rỗng = sạch."""
    goi = _cac_loi_goi(goc)[tu:]
    moc = _vi_tri_alembic(goi)
    ra: list[str] = []
    for i, g in enumerate(goi):
        mo_ta = " ".join(g["args"])[:140]
        if g["stdin_ban_sao"]:
            ra.append(f"R2 stdin mang bản sao ({g['stdin_byte']} byte): {mo_ta}")
        if g["doi_so_ban_sao"]:
            ra.append(f"R3 đối số mang/trỏ tới bản sao: {mo_ta}")
        if moc >= 0 and i > moc:
            ex = _tach_exec(g["args"])
            if ex is not None and not (_la_phep_do_psql(ex[1]) and g["stdin_byte"] == 0):
                ra.append(f"R1 exec ngoài dạng phép đo (stdin {g['stdin_byte']} byte) vào '{ex[0]}': {mo_ta}")
    return ra


# --- "KHÔNG mở ứng dụng" / "KHÔNG dựng container" theo HÀNH VI -----------------
_DV_UNG_DUNG = ("backend", "celery-worker", "celery-beat", "frontend", "nginx", "certbot")
_CO_COMPOSE_KEM_GIA_TRI = {"-f", "--file", "-p", "--project-name", "--profile", "--env-file",
                           "--project-directory", "--ansi", "--progress", "--parallel"}
_LENH_BAT = {"start", "restart", "unpause"}
_LENH_DUNG = {"up", "create", "run", "scale"}


def _tach_lenh(args: list[str]) -> tuple[str, str, list[str]]:
    """⇒ (họ, lệnh con, phần còn lại): họ ∈ {compose, docker}; `docker container X` ≡ `docker X`."""
    if args and args[0] == "compose":
        i = 1
        while i < len(args) and args[i].startswith("-"):
            i += 1 if ("=" in args[i] or args[i] not in _CO_COMPOSE_KEM_GIA_TRI) else 2
        return ("compose", args[i] if i < len(args) else "", args[i + 1:])
    if len(args) >= 2 and args[0] == "container":
        return ("docker", args[1], args[2:])
    return ("docker", args[0] if args else "", args[1:])


_CO_LENH_CON_KEM_GIA_TRI = {
    "--name", "--entrypoint", "-e", "--env", "-u", "--user", "-w", "--workdir", "-v", "--volume",
    "-p", "--publish", "-l", "--label", "--pull", "--scale", "-t", "--timeout", "--wait-timeout",
    "--exit-code-from", "--attach", "--no-attach", "--cap-add", "--cap-drop", "--env-from-file", "--index",
}


def _dich_cua(con: list[str]) -> list[str]:
    """Đối số vị trí (service / CID / ảnh…) của lệnh con — bỏ cờ VÀ giá trị của cờ."""
    ra, i = [], 0
    while i < len(con):
        t = con[i]
        if t.startswith("-"):
            i += 2 if (t in _CO_LENH_CON_KEM_GIA_TRI and "=" not in t) else 1
            continue
        ra.append(t)
        i += 1
    return ra


def _la_mot_lan_khong_phuc_vu(con: list[str]) -> bool:
    """`run`/`create` một-lần có `--entrypoint` và KHÔNG chạy nền ⇒ công cụ, không phải ứng dụng."""
    return "--entrypoint" in con and not any(t in ("-d", "--detach") for t in con)


def _lenh_dung_moi(goc: Path, tu: int = 0) -> list[str]:
    """Lời gọi DỰNG/BẬT container ứng dụng qua Compose, hoặc `docker run/create` chạy nền."""
    ra = []
    for g in _cac_loi_goi(goc)[tu:]:
        ho, lenh, con = _tach_lenh(g["args"])
        mo_ta = " ".join(g["args"])[:140]
        if ho == "compose" and lenh in _LENH_BAT | _LENH_DUNG:
            if lenh in ("run", "create") and _la_mot_lan_khong_phuc_vu(con):
                continue
            dich = _dich_cua(con)
            if lenh in ("up", "start", "restart", "unpause", "create") and not dich:
                ra.append(f"compose {lenh} KHÔNG nêu service (= tất cả): {mo_ta}")
            elif any(t in _DV_UNG_DUNG for t in dich) or any(
                t.split("=", 1)[0] in _DV_UNG_DUNG for t in con if t.count("=") == 1 and not t.startswith("-")
            ):
                ra.append(f"compose {lenh} service ứng dụng: {mo_ta}")
        elif ho == "docker" and lenh in ("run", "create") and not _la_mot_lan_khong_phuc_vu(con):
            ra.append(f"docker {lenh} (chạy nền / không phải công cụ một-lần): {mo_ta}")
    return ra


def _lenh_mo_lai_cu(goc: Path, tu: int = 0) -> list[str]:
    """`docker [container] start|restart|unpause` vào CID của backend/worker/beat/frontend."""
    cu = {_cid_gia(s): s for s in ("backend", "celery-worker", "celery-beat", "frontend")}
    ra = []
    for g in _cac_loi_goi(goc)[tu:]:
        ho, lenh, con = _tach_lenh(g["args"])
        if ho == "docker" and lenh in _LENH_BAT and any(t in cu for t in con):
            ra.append(" ".join(g["args"])[:140])
    return ra


def _lenh_mo_app(goc: Path, tu: int = 0) -> list[str]:
    return _lenh_dung_moi(goc, tu) + _lenh_mo_lai_cu(goc, tu)


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,kich_ban",
    [
        ("postgres không sẵn sàng", {"STUB_PGISREADY_RC": "1"}),
        ("pg_dump hỏng", {"STUB_PGDUMP_RC": "1"}),
        ("bản sao rỗng", {"STUB_PGDUMP_EMPTY": "1"}),
    ],
)
def test_f7_moi_nhanh_sao_luu_hong_deu_dung_truoc_alembic(
    tmp_path: Path, ten_ca: str, kich_ban: dict
) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, **kich_ban)

    assert ket.returncode != 0, f"{ten_ca}: deploy phải dừng, nhưng thoát 0"
    assert _MOC_ALEMBIC not in nhat_ky, (
        f"{ten_ca}: đã chạy `{_MOC_ALEMBIC}` dù không có đường lùi.\n"
        f"nhật ký:\n{nhat_ky}"
    )
    assert _lenh_dung_moi(goc) == [], f"{ten_ca}: đã dựng/bật container ứng dụng mới: {_lenh_dung_moi(goc)}"


@_bo_qua_neu_khong_posix
def test_f7_duong_thuan_loi_van_di_toi_alembic(tmp_path: Path) -> None:
    """Guard không được chặn nhầm ca lành — nếu không, nó vô dụng theo cách khác."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc)

    assert _MOC_ALEMBIC in nhat_ky, f"đường thuận lợi mà không tới migration:\n{nhat_ky}"
    assert ket.returncode == 0, f"stdout:\n{ket.stdout[-2000:]}\nstderr:\n{ket.stderr[-2000:]}"
    ban_sao = list((goc / "backups").glob("pre_deploy_*.sql"))
    assert ban_sao and ban_sao[0].stat().st_size > 0, "bản sao lưu phải tồn tại và khác rỗng"


@_bo_qua_neu_khong_posix
def test_f8_pre_deploy_check_do_thi_chan_truoc_step8(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_PREDEPLOY_RC="1")

    assert ket.returncode != 0, "pre_deploy_check exit 1 mà deploy vẫn thoát 0"
    assert _lenh_dung_moi(goc) == [], (
        "đã mở traffic (Step 8) vào hệ thống mà pre_deploy_check vừa tuyên bố là "
        f"UNUSABLE.\nnhật ký:\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
def test_f8_pre_deploy_check_chi_canh_bao_thi_van_di_tiep(tmp_path: Path) -> None:
    """`pre_deploy_check.py` exit 0 khi chỉ thiếu WARNING_POLICIES — không được chặn."""
    goc = _dung_san_khau(tmp_path)
    _, nhat_ky = _chay_deploy(goc, STUB_PREDEPLOY_RC="0")
    assert _MOC_STEP8 in nhat_ky, f"cảnh báo suông mà đã chặn deploy:\n{nhat_ky}"


# =============================================================================
# P1 — one-off KHÔNG được kéo theo ENTRYPOINT
# =============================================================================
# `docker compose run --rm backend <lệnh>` chỉ đè CMD. ENTRYPOINT của ảnh
# (`/app/docker-entrypoint.sh`) vẫn chạy trọn vẹn trước `<lệnh>`, nên mỗi
# one-off là thêm một lượt `alembic upgrade head` + `sync_notification_rules`
# mà không ai gọi. Nặng nhất là ở cold cutover: Step 7 xảy ra TRƯỚC khi Step 8
# export ba cờ = false, nên nó tự migrate/sync đúng lúc quy trình đang hứa với
# người trực rằng mọi thứ do họ chạy tay.
def _truoc_step8(nhat_ky: str) -> str:
    """Phần nhật ký TRƯỚC khi Step 8 bắt đầu dựng container ứng dụng."""
    vi_tri = nhat_ky.find(_MOC_STEP8)
    return nhat_ky if vi_tri < 0 else nhat_ky[:vi_tri]


@_bo_qua_neu_khong_posix
def test_p1_one_off_khong_keo_theo_entrypoint(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    _, nhat_ky = _chay_deploy(goc)

    assert _MOC_EP_ALEMBIC not in nhat_ky, (
        "một one-off đã chạy TRỌN entrypoint (alembic) trước lệnh của nó — "
        f"thiếu `--entrypoint`.\nnhật ký:\n{nhat_ky}"
    )
    assert _MOC_EP_SYNC not in nhat_ky, (
        f"một one-off đã chạy sync qua entrypoint — thiếu `--entrypoint`.\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
def test_p1_routine_dung_mot_alembic_va_mot_preflight(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    _, nhat_ky = _chay_deploy(goc)

    # Chỉ đếm lệnh TƯỜNG MINH (dòng bắt đầu bằng "docker "), để không lẫn với
    # dòng "entrypoint: ..." mà stub ghi khi một one-off kéo theo entrypoint.
    so_alembic = sum(
        1
        for dong in nhat_ky.splitlines()
        if dong.startswith("docker ") and _MOC_ALEMBIC in dong
    )
    so_preflight = nhat_ky.count("pre_deploy_check.py")
    so_sync = nhat_ky.count("sync_notification_rules")

    assert so_alembic == 1, f"routine chạy {so_alembic} lượt alembic, phải đúng 1"
    assert so_preflight == 1, f"routine chạy {so_preflight} lượt preflight, phải đúng 1"
    assert so_sync == 0, (
        f"routine chạy {so_sync} lượt sync từ one-off — sync là việc của "
        "container backend ở Step 8, đúng MỘT lần"
    )


@_bo_qua_neu_khong_posix
def test_p1_cold_cutover_khong_tu_migrate_hay_sync_truoc_step8(tmp_path: Path) -> None:
    """Cold cutover hứa: operator chạy tay. Không lệnh nào được đi trước họ."""
    goc = _dung_san_khau(tmp_path)
    _, nhat_ky = _chay_deploy(goc, COLD_CUTOVER="true")
    som = _truoc_step8(nhat_ky)

    for moc in (_MOC_ALEMBIC, _MOC_EP_ALEMBIC, _MOC_EP_SYNC, "sync_notification_rules"):
        assert moc not in som, (
            f"cold cutover đã chạy {moc!r} trước Step 8 — phá đúng ngữ nghĩa "
            f"'operator chạy tay'.\nnhật ký (phần sớm):\n{som}"
        )


@pytest.mark.parametrize("co", ["--entrypoint", "--no-deps"])
def test_p1_moi_one_off_deu_khai_co(co: str) -> None:
    """Quét tĩnh: MỌI `compose run --rm` trong deploy.sh phải mang cả hai cờ.

    Canh theo mẫu chứ không theo số lượng, để lệnh one-off thứ ba thêm sau này
    cũng bị bắt.
    """
    ma = _DEPLOY.read_text(encoding="utf-8")
    # Nối các dòng bị gấp bằng `\` để mỗi lệnh nằm trên một dòng logic.
    lien = ma.replace("\\\n", " ")
    thieu = [
        dong.strip()
        for dong in lien.splitlines()
        if "run --rm" in dong and co not in dong
    ]
    assert thieu == [], f"lệnh one-off thiếu `{co}`: {thieu}"


# --- Kiểm ngược: gỡ guard ra thì nhánh hỏng phải đi lọt trở lại --------------
# Ba guard của Step 5 CHE NHAU, nên gỡ một cái chưa chắc làm nhánh hỏng đi lọt
# — bản đầu của ca kiểm ngược này đã đỏ đúng vì lẽ đó: gỡ `pg_dump THẤT BẠI`
# thì `rm -f` vẫn chạy, và guard "bản sao rỗng" bắt tiếp. Nên mỗi guard phải
# được gỡ CÙNG những guard nằm sau nó trên đúng đường đi của kịch bản ấy; đó
# mới là "hình dạng mã trước bản vá" cho riêng nhánh đang xét.
@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_guard,can_go,kich_ban",
    [
        (
            "PostgreSQL không sẵn sàng",
            ["PostgreSQL không sẵn sàng"],
            {"STUB_PGISREADY_RC": "1"},
        ),
        (
            "bản sao rỗng",
            ["Bản sao lưu RỖNG"],
            {"STUB_PGDUMP_EMPTY": "1"},
        ),
        (
            "pg_dump hỏng (che bởi guard rỗng ⇒ phải gỡ cả hai)",
            ["pg_dump THẤT BẠI", "Bản sao lưu RỖNG"],
            {"STUB_PGDUMP_RC": "1"},
        ),
    ],
)
def test_kiem_nguoc_go_guard_sao_luu_thi_alembic_chay_lai(
    tmp_path: Path, ten_guard: str, can_go: list[str], kich_ban: dict
) -> None:
    """Gỡ guard ra thì migration PHẢI chạy lại — nếu không, ca F7 xanh vì lý do khác."""
    goc_ban = _DEPLOY.read_text(encoding="utf-8")
    dot_bien = goc_ban
    for neo in can_go:
        truoc = dot_bien
        dot_bien = dot_bien.replace(f'error "{neo}', f'warn "{neo}')
        assert dot_bien != truoc, f"không tìm thấy guard {neo!r} — test này đã lỗi thời"

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien)
    _, nhat_ky = _chay_deploy(goc, **kich_ban)

    assert _MOC_ALEMBIC in nhat_ky, (
        f"gỡ guard {ten_guard!r} mà migration VẪN không chạy ⇒ ca F7 tương ứng "
        f"xanh vì lý do khác, không phải nhờ guard.\nnhật ký:\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_buoc,truoc,sau",
    [
        (
            "Step 6 alembic",
            "--no-deps --entrypoint alembic backend upgrade head",
            "--no-deps backend alembic upgrade head",
        ),
        (
            "Step 7 preflight",
            "--no-deps --entrypoint python backend scripts/pre_deploy_check.py",
            "--no-deps backend python scripts/pre_deploy_check.py",
        ),
    ],
)
def test_kiem_nguoc_bo_entrypoint_thi_one_off_keo_theo_entrypoint(
    tmp_path: Path, ten_buoc: str, truoc: str, sau: str
) -> None:
    """Bỏ `--entrypoint` ở một bước ⇒ entrypoint chạy lại — đúng hình dạng mã cũ."""
    goc_ban = _DEPLOY.read_text(encoding="utf-8")
    assert truoc in goc_ban, f"không tìm thấy lệnh {ten_buoc} — test này đã lỗi thời"
    dot_bien = goc_ban.replace(truoc, sau, 1)

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien)
    _, nhat_ky = _chay_deploy(goc)

    assert _MOC_EP_ALEMBIC in nhat_ky, (
        f"bỏ `--entrypoint` ở {ten_buoc} mà entrypoint VẪN không chạy ⇒ ca P1 "
        f"xanh vì lý do khác.\nnhật ký:\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
def test_kiem_nguoc_cold_cutover_bo_entrypoint_thi_tu_migrate_truoc_step8(
    tmp_path: Path,
) -> None:
    """Ca đắt nhất: cold cutover mất override là tự migrate/sync trước Step 8."""
    goc_ban = _DEPLOY.read_text(encoding="utf-8")
    dot_bien = goc_ban.replace(
        "--no-deps --entrypoint python backend scripts/pre_deploy_check.py",
        "--no-deps backend python scripts/pre_deploy_check.py",
        1,
    )
    assert dot_bien != goc_ban, "không tìm thấy lệnh preflight — test này đã lỗi thời"

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien)
    _, nhat_ky = _chay_deploy(goc, COLD_CUTOVER="true")
    som = _truoc_step8(nhat_ky)

    assert _MOC_EP_SYNC in som, (
        "bỏ `--entrypoint` ở Step 7 mà cold cutover VẪN không tự sync trước "
        f"Step 8 ⇒ ca P1 cold-cutover xanh vì lý do khác.\n{som}"
    )


@_bo_qua_neu_khong_posix
def test_kiem_nguoc_khoi_phuc_or_warn_thi_step8_chay_lai(tmp_path: Path) -> None:
    """Khôi phục `|| warn` — đúng hình dạng mã TRƯỚC bản vá F8."""
    goc_ban = _DEPLOY.read_text(encoding="utf-8")
    neo = "    run --rm --no-deps --entrypoint python backend scripts/pre_deploy_check.py\n"
    assert neo in goc_ban, "không tìm thấy lệnh pre_deploy_check — test này đã lỗi thời"
    dot_bien = goc_ban.replace(
        neo,
        "    run --rm --no-deps --entrypoint python backend scripts/pre_deploy_check.py \\\n"
        '        || warn "Pre-deploy checks had warnings (non-fatal)"\n',
        1,
    )

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien)
    _, nhat_ky = _chay_deploy(goc, STUB_PREDEPLOY_RC="1")

    assert _MOC_STEP8 in nhat_ky, (
        "khôi phục `|| warn` mà Step 8 VẪN không chạy ⇒ ca F8 ở trên xanh vì lý "
        "do khác, không phải nhờ việc bỏ nhánh nuốt mã thoát"
    )


# =============================================================================
# P2 — Cấu hình hỏng phải dừng TRƯỚC pg_dump, không được vào nhánh restore
# =============================================================================
# Trước bản vá 24-08-2026, thứ tự là: build → pg_dump → alembic → pre_deploy_check.
# ``alembic upgrade head`` import ``app.config``, nên một biến môi trường thiếu
# làm ``Settings()`` raise BÊN TRONG Step 6, nơi mọi mã thoát khác 0 bị phân
# loại là "Migration failed" và kích hoạt replay bản sao lên CSDL production —
# cho một CSDL chưa hề thay đổi.
#
# Bốn ca dưới đây khoá đúng chuỗi nhân quả ấy bằng cách CHẠY THẬT `deploy.sh`
# với `docker` giả, rồi đọc nhật ký lệnh. Ca cuối là kiểm ngược: đưa preflight
# xuống SAU backup trên một bản sao và chứng minh nhánh hỏng lại đi lọt — không
# có nó thì "vẫn xanh" chẳng chứng minh được gì.


@_bo_qua_neu_khong_posix
def test_p2_cau_hinh_hong_dung_truoc_pg_dump(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_PREFLIGHT_RC="1")

    assert ket.returncode != 0, "cấu hình hỏng mà deploy vẫn thoát 0"
    assert _MOC_PREFLIGHT in nhat_ky, f"preflight không hề chạy:\n{nhat_ky}"
    assert _MOC_PGDUMP not in nhat_ky, (
        "đã chạy pg_dump dù cấu hình hỏng — bản sao thừa, và bước kế tiếp sẽ "
        f"phân loại lỗi cấu hình thành migration failure.\nnhật ký:\n{nhat_ky}"
    )
    assert _MOC_ALEMBIC not in nhat_ky, f"đã chạy migration:\n{nhat_ky}"
    assert _lenh_dung_moi(goc) == [], f"đã dựng/bật container ứng dụng mới:\n{nhat_ky}"
    # Không có bản sao nào được tạo ⇒ không có gì để nhánh restore chạm vào.
    assert not list((goc / "backups").glob("pre_deploy_*.sql")), (
        "cấu hình hỏng mà vẫn tạo bản sao lưu"
    )


@_bo_qua_neu_khong_posix
def test_p2_preflight_chay_sau_build_va_truoc_pg_dump(tmp_path: Path) -> None:
    """Thứ tự, không chỉ sự tồn tại.

    Một preflight đặt sai chỗ vẫn "có chạy" mà không bảo vệ gì: sau ``pg_dump``
    thì bản sao thừa đã được tạo, sau ``alembic`` thì đã quá muộn hoàn toàn.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc)
    assert ket.returncode == 0, f"stdout:\n{ket.stdout[-2000:]}"

    dong = nhat_ky.splitlines()
    vt_build = next(
        i
        for i, d in enumerate(dong)
        if " build " in d or d.endswith(" build --parallel")
    )
    vt_preflight = next(i for i, d in enumerate(dong) if _MOC_PREFLIGHT in d)
    vt_pgdump = next(i for i, d in enumerate(dong) if _MOC_PGDUMP in d)

    assert vt_build < vt_preflight < vt_pgdump, (
        f"thứ tự sai: build={vt_build} preflight={vt_preflight} pg_dump={vt_pgdump}.\n"
        f"nhật ký:\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
def test_p2_preflight_khong_keo_theo_entrypoint(tmp_path: Path) -> None:
    """Thiếu ``--entrypoint`` thì chính preflight chạy migration nó sinh ra để ngăn."""
    goc = _dung_san_khau(tmp_path)
    _, nhat_ky = _chay_deploy(goc)

    truoc_pgdump = nhat_ky.split(_MOC_PGDUMP)[0]
    assert "entrypoint: alembic upgrade head" not in truoc_pgdump, (
        "preflight kéo theo entrypoint ⇒ đã migrate TRƯỚC cả khi có bản sao.\n"
        f"nhật ký trước pg_dump:\n{truoc_pgdump}"
    )
    assert "entrypoint: sync_notification_rules" not in truoc_pgdump


@_bo_qua_neu_khong_posix
def test_p2_kiem_nguoc_dat_preflight_sau_backup_thi_bi_bat(tmp_path: Path) -> None:
    """Gỡ đúng thứ đang được canh: chuyển preflight xuống SAU Step 5.

    Bản đột biến vẫn "có preflight", vẫn dừng deploy — nhưng đã kịp tạo bản sao
    lưu. Nếu ca P2 đầu tiên không đỏ ở đây thì nó chỉ đang canh sự tồn tại của
    một dòng lệnh, không canh thứ tự.
    """
    goc_that = _DEPLOY.read_text(encoding="utf-8")
    moc_dau = 'log "Step 4b/8: Config preflight (candidate image)..."'
    moc_cuoi = 'log "Config preflight passed — CSDL chưa bị chạm"'
    assert moc_dau in goc_that and moc_cuoi in goc_that, "neo đột biến không còn khớp"

    i = goc_that.index(moc_dau)
    j = goc_that.index(moc_cuoi) + len(moc_cuoi) + 1
    khoi = goc_that[i:j]
    con_lai = goc_that[:i] + goc_that[j:]

    neo_sau_backup = 'log "Database backup saved: pre_deploy_${TIMESTAMP}.sql"\n'
    assert neo_sau_backup in con_lai
    dot_bien = con_lai.replace(neo_sau_backup, neo_sau_backup + khoi, 1)

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien)
    ket, nhat_ky = _chay_deploy(goc, STUB_PREFLIGHT_RC="1")

    assert ket.returncode != 0, "đột biến phải vẫn dừng deploy"
    assert _MOC_PGDUMP in nhat_ky, (
        "đột biến đáng lẽ chạy pg_dump TRƯỚC preflight — nếu không, phép đột "
        f"biến này không mô phỏng đúng lỗi cũ.\nnhật ký:\n{nhat_ky}"
    )
    assert list((goc / "backups").glob("pre_deploy_*.sql")), (
        "đột biến đáng lẽ để lại bản sao thừa"
    )


# =============================================================================
# P3 — Đường deploy không được in credential ra log
# =============================================================================


_BIEN_BI_MAT = {
    "DATABASE_URL",
    "REDIS_URL",
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND_URL",
    "SECRET_KEY",
    "JWT_SECRET_KEY",
}


def _cac_lat_cat_bi_mat(nguon: str) -> list[str]:
    """Tìm mọi phép CẮT trên một biến bí mật, đọc bằng AST.

    Cố ý KHÔNG khớp chuỗi trên nội dung tệp: chú thích giải thích lỗi cũ có
    nhắc tới ``url[:30]``, nên một phép kiểm chuỗi sẽ đỏ vì đúng dòng văn mô tả
    bản vá — canh chữ chứ không canh mã.
    """
    cay = ast.parse(nguon)
    thay = []
    for nut in ast.walk(cay):
        if not isinstance(nut, ast.Subscript) or not isinstance(nut.slice, ast.Slice):
            continue
        goc = nut.value
        ten = goc.attr if isinstance(goc, ast.Attribute) else getattr(goc, "id", None)
        if ten in _BIEN_BI_MAT:
            thay.append(f"{ten}[...] tại dòng {nut.lineno}")
    return thay


def test_p3_config_khong_cat_gia_tri_bi_mat_vao_log() -> None:
    """``DATABASE_URL[:30]`` cắt đúng vào 5 ký tự đầu của MẬT KHẨU.

    ``postgresql+asyncpg://qlts:`` dài 25 ký tự. Log deploy nhiều người đọc và
    giữ rất lâu — lâu hơn chính cái mật khẩu.
    """
    nguon = (_tim_goc() / "Backend_FastAPI" / "app" / "config.py").read_text(
        encoding="utf-8"
    )
    lat = _cac_lat_cat_bi_mat(nguon)
    assert not lat, f"config.py còn cắt giá trị bí mật: {lat}"


def test_p3_kiem_nguoc_phep_do_bat_duoc_mot_lat_cat() -> None:
    """Chứng minh phép đo trên biết đỏ — nếu không, "sạch" chẳng nói lên gì."""
    assert _cac_lat_cat_bi_mat(
        "print(f'{settings.DATABASE_URL[:30]}')"
    ), "AST không bắt được lát cắt hiển nhiên"
    assert not _cac_lat_cat_bi_mat("# settings.DATABASE_URL[:30] trong chú thích")


@pytest.mark.parametrize(
    "van_ban,cam",
    [
        ("postgresql+asyncpg://qlts:SieuMatKhau@db:5432/x", "SieuMatKhau"),
        ("redis://user:p@ssw0rd@h:6379/1", "ssw0rd"),
        ("rediss://u:token-bi-mat@h:6380/2", "token-bi-mat"),
    ],
)
def test_p3_che_userinfo_khong_de_lot_mat_khau(van_ban: str, cam: str) -> None:
    from app.utils.redact import che_userinfo

    ra = che_userinfo(van_ban)
    assert cam not in ra, f"mật khẩu lọt qua bộ che: {ra!r}"
    assert "***:***@" in ra


def test_p3_che_userinfo_khong_pha_url_khong_co_credential() -> None:
    """Che quá tay làm thông báo vô dụng, và người vận hành sẽ đi tìm giá trị
    thật ở chỗ khác."""
    from app.utils.redact import che_userinfo

    assert che_userinfo("redis://h:6379/1") == "redis://h:6379/1"
    ra = che_userinfo("loi o redis://u:pw@h va mail a@b.com")
    assert "a@b.com" in ra, f"đã nuốt nhầm địa chỉ email: {ra!r}"
    assert "pw" not in ra


def test_p3_module_che_khong_co_side_effect() -> None:
    """``app.utils.redact`` phải import được KHÔNG kéo theo ``Settings``.

    Đây là điều kiện để nó dùng được ở đúng ca cần nhất: khi ``Settings()`` vừa
    raise và ``app.config`` không import nổi. Nếu hàm che nằm trong config.py
    thì ca hỏng ấy vừa mất cấu hình vừa mất cách in lỗi an toàn.

    Đọc bằng AST, không khớp chuỗi: docstring của redact.py CÓ nhắc chữ
    "Settings" để giải thích chính lý do này.
    """
    cay = ast.parse(
        (_tim_goc() / "Backend_FastAPI" / "app" / "utils" / "redact.py").read_text(
            encoding="utf-8"
        )
    )
    nhap = []
    for nut in ast.walk(cay):
        if isinstance(nut, ast.Import):
            nhap += [a.name for a in nut.names]
        elif isinstance(nut, ast.ImportFrom):
            nhap.append("." * (nut.level or 0) + (nut.module or ""))
    # ``__future__`` là chỉ thị biên dịch, không kéo theo gì lúc chạy.
    that_su = [x for x in nhap if x != "__future__"]
    assert that_su == ["re"], (
        f"redact.py chỉ được import `re` (ngoài __future__), đang import: {nhap}"
    )


def test_p3_preflight_dung_module_che_khong_side_effect() -> None:
    nguon = (
        _tim_goc() / "Backend_FastAPI" / "scripts" / "preflight_config.py"
    ).read_text(encoding="utf-8")
    # Đọc bằng AST. Ba lần liên tiếp trong chính tệp này, một phép kiểm bằng
    # ``in`` đã đỏ vì trúng đoạn docstring GIẢI THÍCH điều nó đang cấm — canh
    # chữ chứ không canh mã, đúng thứ docstring đầu tệp cảnh báo.
    cay = ast.parse(nguon)

    nhap = {
        a.name
        for nut in ast.walk(cay)
        if isinstance(nut, ast.ImportFrom) and (nut.module or "").endswith("redact")
        for a in nut.names
    }
    assert "mo_ta_loi_an_toan" in nhap, f"preflight không dùng bộ mô tả an toàn: {nhap}"

    goi_str_exc = [
        nut.lineno
        for nut in ast.walk(cay)
        if isinstance(nut, ast.Call)
        and isinstance(nut.func, ast.Name)
        and nut.func.id == "str"
        and any(isinstance(t, ast.Name) and t.id == "exc" for t in nut.args)
    ]
    assert not goi_str_exc, (
        "preflight in message thô của exception tại dòng "
        f"{goi_str_exc} — pydantic nhúng input_value=<giá trị> vào đó"
    )


# =============================================================================
# P4 — Preflight phải CHẠY ĐƯỢC, và không rò giá trị cấu hình
# =============================================================================
# Ba ca P2 ở trên chạy `deploy.sh` với `docker` GIẢ; stub chỉ nhìn thấy tên
# `preflight_config.py` rồi trả mã thoát theo kịch bản — nó KHÔNG chạy script.
# Vì vậy chúng xanh kể cả khi script chết ngay ở dòng import.
#
# Đó không phải giả định: bản đầu của Step 4b gọi
# ``python scripts/preflight_config.py``. Chạy theo đường tệp thì
# ``sys.path[0]`` là ``/app/scripts`` chứ không phải ``/app``, nên ``import
# app`` chết bằng ModuleNotFoundError TRƯỚC mọi phép kiểm — mọi deploy dừng ở
# Step 4b kể cả khi cấu hình hoàn toàn đúng. Toàn bộ P2 vẫn xanh.
#
# Bốn ca dưới đây chạy THẬT script bằng subprocess, đúng cách production gọi.

_CANARY = "canary-cau-hinh-khong-duoc-log"


def _chay_preflight(*lenh: str, them_env: dict | None = None, bo_env: tuple = ()):
    """Chạy preflight bằng chính interpreter đang chạy test, cwd = Backend_FastAPI.

    Lấy thư mục từ vị trí CHÍNH TỆP TEST chứ không từ ``_tim_goc()``: production
    chạy với ``WORKDIR /app``, và dưới lệnh chạy test tại máy thì cây repo có
    thể được mount ở chỗ khác (thậm chí chỉ-đọc) — khi ấy ``import app.config``
    chết vì ``os.makedirs`` thư mục upload chứ không vì cấu hình, và ca kiểm đỏ
    vì lý do môi trường.

    ``bo_env``: tên biến GỠ khỏi môi trường tiến trình con (K4: dòng ``APP_ENV``
    thiếu hẳn trong ``.env.production``, không phải đặt rỗng).
    """
    thu_muc = Path(__file__).resolve().parents[2]
    moi_truong = {**os.environ, **(them_env or {})}
    for ten in bo_env:
        moi_truong.pop(ten, None)
    # Bỏ PYTHONPATH của môi trường test: nếu nó tình cờ chứa thư mục app thì ca
    # kiểm ngược (đường tệp phải hỏng) sẽ xanh oan.
    moi_truong.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, *lenh],
        cwd=str(thu_muc),
        env=moi_truong,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _env_production_hop_le() -> dict:
    """Môi trường PRODUCTION hợp lệ tối thiểu cho tiến trình con preflight — đủ để ``Settings`` dựng được VÀ
    ``_validate_production_secrets()`` (config.py) qua, với ``SOCKET_PROXY_KEY`` hợp lệ.

    K4 (Codex rà mã S-SD + S-IP lượt 1, 17-12-2026): preflight nay đòi ``APP_ENV == "production"``, nên cấu hình
    HỢP LỆ của Step 4b là cấu hình production — môi trường test (``APP_ENV=test``) phải ĐỎ. Mọi bí mật SINH lúc chạy
    (``secrets`` / ``Fernet``), dạng hex nên không thể chứa chuỗi giữ chỗ mà validator từ chối (``TODO``, ``CHANGE_ME``…);
    không giá trị nào vào tên ca hay log. ``ALLOW_DOCKER_INTERNAL_NETWORK=true`` như production (Postgres / Redis cùng
    mạng Docker) ⇒ không đòi ``sslmode`` / ``rediss://``; ``DATABASE_URL`` trỏ một máy ``.invalid`` — preflight không mở
    kết nối CSDL nào."""
    import secrets

    from cryptography.fernet import Fernet

    return {
        "APP_ENV": "production",
        "SOCKET_PROXY_KEY": secrets.token_hex(32),
        "SECRET_KEY": secrets.token_hex(32),
        "JWT_SECRET_KEY": secrets.token_hex(32),
        "DEVICE_FINGERPRINT_SALT": secrets.token_hex(32),
        "MFA_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "MFA_BACKUP_CODE_PEPPER": secrets.token_hex(32),
        "LOG_LEVEL": "INFO",
        "FRONTEND_URL": "https://qlts-preflight.example.invalid",
        "PUBLIC_BACKEND_URL": "https://qlts-preflight.example.invalid",
        "DATABASE_URL": "postgresql+asyncpg://preflight:preflight@csdl-preflight.invalid:5432/qlts_preflight",
        "ALLOW_DOCKER_INTERNAL_NETWORK": "true",
    }


def test_p4_preflight_chay_duoc_voi_cau_hinh_hop_le() -> None:
    """Đối chứng DƯƠNG (K5 d): cấu hình production hợp lệ + khoá hợp lệ ⇒ rc 0 và đúng dòng ĐẠT — qua ĐƯỜNG THẬT
    ``python -m scripts.preflight_config``. Thiếu ca này thì mọi ca đỏ của K4 xanh oan được bằng một preflight luôn đỏ."""
    ket = _chay_preflight("-m", "scripts.preflight_config", them_env=_env_production_hop_le())
    assert ket.returncode == 0, (
        "preflight chặn một cấu hình HỢP LỆ ⇒ mọi deploy dừng ở Step 4b.\n"
        f"stdout:\n{ket.stdout[-1500:]}\nstderr:\n{ket.stderr[-1500:]}"
    )
    assert "PREFLIGHT CẤU HÌNH: ĐẠT — APP_ENV=production" in ket.stdout, ket.stdout[-1500:]


def test_p4_kiem_nguoc_goi_theo_duong_tep_thi_hong() -> None:
    """Chứng minh ``-m`` là bắt buộc, không phải sở thích viết lệnh.

    Nếu ca này xanh (đường tệp cũng chạy được) thì phép khoá cách gọi ở dưới
    chỉ đang canh một chuỗi ký tự.
    """
    ket = _chay_preflight("scripts/preflight_config.py")
    assert ket.returncode != 0, (
        "đường tệp lại chạy được ⇒ ca khoá cách gọi mất ý nghĩa nhân quả"
    )
    assert "ModuleNotFoundError" in ket.stderr, ket.stderr[-800:]


def test_p4_deploy_goi_preflight_bang_module_mode() -> None:
    noi_dung = _DEPLOY.read_text(encoding="utf-8")
    assert "-m scripts.preflight_config" in noi_dung, (
        "deploy.sh không gọi preflight ở module mode"
    )
    assert "python backend scripts/preflight_config.py" not in noi_dung


def test_p4_loi_cau_hinh_khong_ro_gia_tri_ra_log() -> None:
    """Canary đặt vào một biến SAI KIỂU: pydantic nhúng ``input_value=`` vào
    ``str(exc)``. Đo trên đúng runtime của image: rò nguyên văn.

    Ca này chạy thật rồi soi CẢ stdout LẪN stderr — nhánh lỗi in ở cả hai chỗ
    (``config.py`` in ra stdout, preflight in ra stderr).

    K4 (17-12-2026): nền là môi trường PRODUCTION hợp lệ, chỉ khác MỘT biến sai
    kiểu — trên nền ``APP_ENV=test`` thì preflight đỏ sẵn vì luật ``APP_ENV``, và
    khẳng định "rc ≠ 0" dưới đây mất ý nghĩa nhân quả.
    """
    ket = _chay_preflight(
        "-m",
        "scripts.preflight_config",
        them_env={**_env_production_hop_le(), "ACCESS_TOKEN_EXPIRE_MINUTES": _CANARY},
    )
    assert ket.returncode != 0, "cấu hình sai kiểu mà preflight vẫn ĐẠT"

    ca_hai = ket.stdout + ket.stderr
    assert _CANARY not in ca_hai, (
        "giá trị cấu hình lọt vào log deploy — với một biến bí mật thì đây là "
        f"secret nằm thẳng trong log CI/CD.\n{ca_hai[-1500:]}"
    )
    # Vẫn phải đủ dùng: nêu tên biến và loại lỗi.
    assert "ACCESS_TOKEN_EXPIRE_MINUTES" in ca_hai
    assert "ValidationError" in ca_hai


@pytest.mark.parametrize("co_khoa", [False, True], ids=["khoa_rong", "co_khoa"])
def test_ip_u7_preflight_production_thieu_khoa_proxy_thi_dung(co_khoa, capsys, monkeypatch) -> None:
    """IP-15 (owner chọn A, 16-12-2026): ``preflight_config.main()`` ở production với ``SOCKET_PROXY_KEY`` rỗng ⇒ trả 1 và
    stderr nêu TÊN biến (Step 4b dừng TRƯỚC khi chạm CSDL); có khoá ⇒ 0. Gọi ``main()`` trong tiến trình với ``settings``
    giả: dựng ``Settings`` production thật ở đây sẽ đỏ vì các bí mật production khác của môi trường test, không vì khoá.
    Khoá thử SINH lúc chạy. (Đường THẬT, production dựng trong tiến trình con: ``test_p4_preflight_chay_duoc_…`` +
    ``test_k4_preflight_that_…`` với ``_env_production_hop_le()``.)"""
    import importlib
    import secrets
    from types import SimpleNamespace

    pf = importlib.import_module("scripts.preflight_config")
    khoa = secrets.token_hex(32) if co_khoa else ""
    monkeypatch.setattr(pf, "settings", SimpleNamespace(APP_ENV="production", SOCKET_PROXY_KEY=khoa))
    rc = pf.main()
    ra = capsys.readouterr()
    if co_khoa:
        assert rc == 0, ra.err[-600:]
    else:
        assert (rc, "SOCKET_PROXY_KEY" in ra.err) == (1, True), (rc, ra.err[-600:])


# =============================================================================
# K4 — preflight đòi APP_ENV ĐÚNG chuỗi "production" (Codex rà mã S-SD + S-IP lượt 1; owner chốt 17-12-2026)
# =============================================================================
# Bản ``7655d705``: ``.env.production`` thiếu dòng ``APP_ENV`` ⇒ ``Settings.APP_ENV`` mặc định ``development`` ⇒ preflight
# bỏ qua phép kiểm khoá, ``_validate_production_secrets()`` tự tắt lúc nạp; deploy chỉ dừng ở Step 8b (nginx từ chối khởi
# động) — SAU ``pg_dump`` + migration. Mỗi ca dưới đây vi phạm MỘT bất biến so với nền hợp lệ (``_env_production_hop_le()``
# ở đường thật; ``production`` + khoá hợp lệ ở ca trong tiến trình). Đối chứng dương: ``test_p4_preflight_chay_duoc_…``.

_MOC_K4_APP_ENV = "PREFLIGHT CẤU HÌNH: THẤT BẠI — APP_ENV"
_MOC_K4_KHOA = "PREFLIGHT CẤU HÌNH: THẤT BẠI — SOCKET_PROXY_KEY"


def _main_trong_tien_trinh(monkeypatch, capsys, app_env: str, khoa: str):
    """Gọi ``preflight_config.main()`` với ``settings`` GIẢ — chỉ hai trường ``main()`` đọc. Trả ``(rc, stdout, stderr)``
    của RIÊNG ``main()`` (xả đầu ra cũ trước)."""
    import importlib
    from types import SimpleNamespace

    pf = importlib.import_module("scripts.preflight_config")
    monkeypatch.setattr(pf, "settings", SimpleNamespace(APP_ENV=app_env, SOCKET_PROXY_KEY=khoa))
    capsys.readouterr()
    rc = pf.main()
    ra = capsys.readouterr()
    return rc, ra.out, ra.err


def test_k4_preflight_that_thieu_dong_app_env_thi_dung() -> None:
    """K5 (a) — ĐƯỜNG THẬT ``python -m scripts.preflight_config``: nền production hợp lệ, khoá hợp lệ, GỠ HẲN ``APP_ENV``
    khỏi môi trường (dòng thiếu trong ``.env.production``) ⇒ ``Settings`` rơi về mặc định ⇒ thoát 1 + lý do ``APP_ENV``.

    Chỉ đường thật bắt được biến thể "bỏ qua khi biến KHÔNG có trong môi trường": ca trong tiến trình luôn chạy dưới
    ``APP_ENV=test`` của ``tests/conftest.py``."""
    ket = _chay_preflight(
        "-m", "scripts.preflight_config", them_env=_env_production_hop_le(), bo_env=("APP_ENV",)
    )
    assert (ket.returncode, _MOC_K4_APP_ENV in ket.stderr) == (1, True), (
        f"rc={ket.returncode}\nstdout:\n{ket.stdout[-1500:]}\nstderr:\n{ket.stderr[-1500:]}"
    )


@pytest.mark.parametrize(
    "app_env",
    ["development", "Production", "production ", ""],
    ids=["development", "viet_hoa", "dau_cach_cuoi", "rong"],
)
def test_k4_preflight_app_env_khac_dung_chuoi_production_thi_dung(app_env, capsys, monkeypatch) -> None:
    """K5 (b) + so lỏng: ``APP_ENV`` KHÁC đúng chuỗi ``production`` (``development``, viết hoa, dấu cách cuối, rỗng), khoá
    HỢP LỆ ⇒ thoát 1 + lý do ``APP_ENV``. Mọi phép kiểm production của ứng dụng so ``== "production"``, nên một giá trị
    "gần đúng" vẫn là chế độ KHÔNG production — preflight so lỏng (``strip`` / ``lower``) là lọt."""
    import secrets

    rc, _, err = _main_trong_tien_trinh(monkeypatch, capsys, app_env, secrets.token_hex(32))
    assert (rc, _MOC_K4_APP_ENV in err) == (1, True), (rc, err[-600:])


def test_k4_preflight_app_env_sai_khong_in_gia_tri(capsys, monkeypatch) -> None:
    """K4: thất bại vì ``APP_ENV`` chỉ nói "thiếu / khác production" — KHÔNG in giá trị đọc được, kể cả MỘT ĐOẠN (log
    Deploy của kho PUBLIC; dòng ``APP_ENV=`` đặt sai có thể chứa bất cứ thứ gì). Giá trị giả SINH lúc chạy từ bảng chữ
    ``QZXJWVK`` — chữ cố định của preflight không có hai chữ nào trong bảng ấy đứng liền nhau ⇒ soi mọi đoạn 3 ký tự mà
    không đỏ oan. (Giới hạn của ca này: chỉ ``main()`` với ``settings`` giả — KHÔNG đi qua ``app/config.py`` lúc nạp. Phần
    ấy và biến thể "in độ dài thay giá trị" do các ca ``test_l2_…`` bên dưới khoá, qua ĐƯỜNG THẬT.)"""
    import secrets

    gia = "".join(secrets.choice("QZXJWVK") for _ in range(24))
    rc, out, err = _main_trong_tien_trinh(monkeypatch, capsys, gia, secrets.token_hex(32))
    assert rc == 1, f"TIỀN ĐỀ: APP_ENV lạ mà không vào nhánh thất bại (rc={rc})"
    ca_hai = out + err
    lo = {gia[i:i + 3] for i in range(len(gia) - 2)} & {ca_hai[i:i + 3] for i in range(len(ca_hai) - 2)}
    assert not lo, f"giá trị APP_ENV lọt vào log Deploy ({len(lo)} đoạn 3 ký tự trùng)\n{err[-600:]}"


def test_k4_preflight_khoa_rong_van_bao_khi_app_env_sai(capsys, monkeypatch) -> None:
    """K4: phép kiểm ``SOCKET_PROXY_KEY`` KHÔNG phụ thuộc ``APP_ENV``. ``APP_ENV`` sai + khoá rỗng (``.env.production`` thiếu
    CẢ HAI dòng — đúng ca Codex nêu) ⇒ stderr nêu CẢ lý do khoá, để người vận hành sửa đủ trong MỘT lượt deploy.

    Mã thoát KHÔNG phân biệt được bản phá "kiểm khoá lại phụ thuộc APP_ENV" (lý do ``APP_ENV`` đã đủ làm đỏ) — chỉ dòng lý
    do khoá phân biệt; vì vậy ca này khẳng định dòng ấy, không khẳng định mã thoát."""
    rc, _, err = _main_trong_tien_trinh(monkeypatch, capsys, "development", "")
    assert _MOC_K4_KHOA in err, (rc, err[-600:])


# =============================================================================
# L2 — ĐẦU RA CỦA CẢ LỆNH preflight không phụ thuộc giá trị APP_ENV lạ (Codex rà lượt 2 L1 / L2 / L4; owner chốt Q1 17-12-2026)
# =============================================================================
# Lượt 1 chỉ khoá "LÝ DO LỖI của ``preflight_config.py`` không in giá trị" (``main()`` + ``settings`` giả). Codex lượt 2: CẢ LỆNH
# còn in giá trị lúc nạp ``app/config.py`` (dòng ``Determining env file …`` trải nhiều dòng, và ``Settings loaded successfully.
# APP_ENV=…``) — vào log Deploy của kho PUBLIC; và một biến thể kín hơn — in ``len(APP_ENV)`` thay giá trị — vẫn qua phép dò
# đoạn 3 ký tự. Luật nay: giá trị thuộc {production, development, test} thì in nguyên; giá trị lạ ⇒ MỘT chuỗi cố định
# (``app.config.app_env_for_log``).
#
# Ba ca đường THẬT dưới đây chạy ``python -m scripts.preflight_config`` (tiến trình con; nền ``_env_production_hop_le()``, CHỈ
# thay ``APP_ENV``), mỗi ca MỘT bất biến. KHÔNG chuẩn hoá đầu ra: chuỗi import (``app``, ``app.core.log_redaction``,
# ``app.utils.redact``, ``app.config``) không in giờ / pid — chỉ chữ cố định và đường dẫn ``.env`` (cùng cwd ⇒ cùng chuỗi giữa
# hai lượt). Nếu CI cho thấy phần đầu ra đổi giữa hai lượt MÀ KHÔNG do giá trị ⇒ chuẩn hoá ĐÚNG phần ấy, ghi lý do, đừng nới.


def _chay_preflight_that_voi_app_env(nen: dict, app_env: str):
    """Đường THẬT với MỘT giá trị ``APP_ENV`` — ``nen`` dựng MỘT lần, các lượt so sánh chỉ khác đúng giá trị này."""
    return _chay_preflight("-m", "scripts.preflight_config", them_env={**nen, "APP_ENV": app_env})


def test_l2_preflight_that_dau_ra_giong_het_nhau_voi_hai_app_env_la_khac_do_dai() -> None:
    """L2 (a) — hai giá trị ``APP_ENV`` lạ SINH lúc chạy (``secrets``), KHÁC độ dài (10 và 22 ký tự), khoá hợp lệ ⇒ cả hai mã
    thoát ≠ 0 VÀ stdout + stderr GIỐNG HỆT nhau. Bắt cả lộ GIÁ TRỊ lẫn lộ ĐỘ DÀI, ở cả ``config.py`` lẫn ``preflight_config.py``
    — phép dò đoạn 3 ký tự không thấy biến thể "in ``len(APP_ENV)``" (Codex lượt 2 L2)."""
    import secrets

    nen = _env_production_hop_le()
    ngan = _chay_preflight_that_voi_app_env(nen, secrets.token_hex(5))
    dai = _chay_preflight_that_voi_app_env(nen, secrets.token_hex(11))
    assert (ngan.returncode != 0, dai.returncode != 0) == (True, True), (
        "TIỀN ĐỀ: APP_ENV lạ mà preflight vẫn ĐẠT\n"
        f"rc={ngan.returncode}/{dai.returncode}\nstderr(ngắn):\n{ngan.stderr[-800:]}\nstderr(dài):\n{dai.stderr[-800:]}"
    )
    assert (ngan.stdout, ngan.stderr) == (dai.stdout, dai.stderr), (
        "đầu ra PHỤ THUỘC giá trị APP_ENV lạ (giá trị hoặc độ dài lọt vào log Deploy)\n"
        f"--- stdout(ngắn) ---\n{ngan.stdout[-1200:]}\n--- stdout(dài) ---\n{dai.stdout[-1200:]}\n"
        f"--- stderr(ngắn) ---\n{ngan.stderr[-1200:]}\n--- stderr(dài) ---\n{dai.stderr[-1200:]}"
    )


def test_l2_preflight_that_dau_ra_khong_chua_doan_3_ky_tu_cua_app_env_la() -> None:
    """L2 (b) — đầu ra của MỘT lượt đường thật với ``APP_ENV`` lạ không chứa đoạn 3 ký tự nào của giá trị (giữ đúng kiểu dò của
    ``test_k4_preflight_app_env_sai_khong_in_gia_tri``, nhưng qua TOÀN BỘ lệnh chứ không riêng ``main()``). Giá trị giả SINH lúc
    chạy từ bảng chữ ``QZXJWVK`` — chữ cố định của đầu ra (config.py + preflight + đường dẫn ``.env``) không có hai chữ nào
    trong bảng ấy đứng liền nhau ⇒ soi mọi đoạn 3 ký tự không đỏ oan."""
    import secrets

    gia = "".join(secrets.choice("QZXJWVK") for _ in range(24))
    ket = _chay_preflight_that_voi_app_env(_env_production_hop_le(), gia)
    assert ket.returncode != 0, f"TIỀN ĐỀ: APP_ENV lạ mà preflight vẫn ĐẠT (rc={ket.returncode})"
    ca_hai = ket.stdout + ket.stderr
    lo = {gia[i:i + 3] for i in range(len(gia) - 2)} & {ca_hai[i:i + 3] for i in range(len(ca_hai) - 2)}
    assert not lo, f"giá trị APP_ENV lọt vào đầu ra của lệnh ({len(lo)} đoạn 3 ký tự trùng)\n{ca_hai[-1500:]}"


def test_l2_preflight_that_giu_gia_tri_chuan_o_hai_dong_config() -> None:
    """L2 (c) — ĐỐI CHỨNG DƯƠNG: ``APP_ENV=production`` + khoá hợp lệ ⇒ mã 0 và ``config.py`` VẪN in giá trị chuẩn ở cả hai dòng
    (``Determining env file …`` và ``Settings loaded successfully. APP_ENV=…``). Thiếu ca này thì mọi ca "không rò" của L2 xanh
    oan được bằng một hàm nuốt luôn cả giá trị chuẩn (log Deploy mất dấu vết chế độ đang chạy)."""
    ket = _chay_preflight("-m", "scripts.preflight_config", them_env=_env_production_hop_le())
    assert ket.returncode == 0, (
        "TIỀN ĐỀ: cấu hình production hợp lệ mà preflight đỏ\n"
        f"stdout:\n{ket.stdout[-1200:]}\nstderr:\n{ket.stderr[-1200:]}"
    )
    dong = ket.stdout.splitlines()
    co = (
        "INFO [config.py]: Determining env file based on APP_ENV_FOR_CONFIG = production" in dong,
        "INFO [config.py]: Settings loaded successfully. APP_ENV=production" in dong,
    )
    assert co == (True, True), f"config.py nuốt giá trị chuẩn: {co}\n{ket.stdout[-1200:]}"


@pytest.mark.parametrize("gia_tri", ["production", "development", "test"])
def test_l2_app_env_for_log_giu_nguyen_gia_tri_chuan(gia_tri) -> None:
    """``app_env_for_log``: giá trị thuộc tập chuẩn ⇒ trả đúng giá trị (cả ba giá trị — ca đường thật chỉ chạy ``production``)."""
    from app.config import app_env_for_log

    assert app_env_for_log(gia_tri) == gia_tri


@pytest.mark.parametrize(
    "gia_tri",
    ["Production", "production ", " test", "", "staging", None],
    ids=["viet_hoa", "dau_cach_cuoi", "dau_cach_dau", "rong", "gia_tri_la", "khong_phai_chuoi"],
)
def test_l2_app_env_for_log_gia_tri_la_ra_chuoi_co_dinh(gia_tri) -> None:
    """``app_env_for_log``: ngoài tập chuẩn (khớp NGUYÊN chuỗi, phân biệt hoa thường, không ``strip``) ⇒ ĐÚNG hằng
    ``APP_ENV_LA_THAY_THE`` — không có gì phụ thuộc giá trị (độ dài, ký tự đầu / cuối, băm)."""
    from app.config import APP_ENV_LA_THAY_THE, app_env_for_log

    assert app_env_for_log(gia_tri) == APP_ENV_LA_THAY_THE


# --- Khoá tĩnh: lệnh in / log trong app/ + preflight KHÔNG nhận APP_ENV thô ---------------------------------------------------
# Ca ``app/main.py`` log khởi động không dựng lifespan được (cần CSDL / Redis / Casbin) ⇒ khoá bằng AST, KHÔNG theo dòng:
# ``config.py:13-15`` là lệnh ``print`` TRẢI NHIỀU DÒNG nên ``grep`` theo dòng không thấy. Giới hạn (nói thật): chỉ bắt đối số
# TRỰC TIẾP chứa ``.APP_ENV`` / ``APP_ENV_FOR_CONFIG`` / ``environment`` / chuỗi ``"APP_ENV"``; gán ra biến trung gian rồi in
# thì khoá không theo dấu.

_LENH_LOG_THUOC_TINH = frozenset({"debug", "info", "warning", "warn", "error", "critical", "exception", "log", "fatal", "msg"})
_TEN_APP_ENV_THO = frozenset({"APP_ENV_FOR_CONFIG", "environment"})


def _nhac_app_env_tho(nut: ast.AST) -> bool:
    """Cây con ``nut`` có nhắc ``APP_ENV`` THÔ không — cây con của lời gọi ``app_env_for_log(...)`` được bỏ qua."""
    if isinstance(nut, ast.Call):
        ham = nut.func
        if (ham.id if isinstance(ham, ast.Name) else getattr(ham, "attr", None)) == "app_env_for_log":
            return False
    if isinstance(nut, ast.Attribute) and nut.attr == "APP_ENV":
        return True
    if isinstance(nut, ast.Name) and nut.id in _TEN_APP_ENV_THO:
        return True
    if isinstance(nut, ast.Constant) and nut.value == "APP_ENV":
        return True
    return any(_nhac_app_env_tho(con) for con in ast.iter_child_nodes(nut))


def _lenh_in_hay_log_nhan_app_env_tho(ma_nguon: str) -> list[int]:
    """Số dòng ĐẦU của mọi lệnh ``print(...)`` / ``<log>.info|warning|…(...)`` có một đối số (vị trí hoặc từ khoá) nhắc
    ``APP_ENV`` thô. Lệnh trải nhiều dòng tính ở dòng mở."""
    dong = []
    for nut in ast.walk(ast.parse(ma_nguon)):
        if not isinstance(nut, ast.Call):
            continue
        ham = nut.func
        la_lenh = (isinstance(ham, ast.Name) and ham.id == "print") or (
            isinstance(ham, ast.Attribute) and ham.attr in _LENH_LOG_THUOC_TINH
        )
        if la_lenh and any(_nhac_app_env_tho(d) for d in [*nut.args, *(k.value for k in nut.keywords)]):
            dong.append(nut.lineno)
    return sorted(dong)


def test_l2_khong_lenh_in_hay_log_nao_nhan_app_env_tho() -> None:
    """Mọi lệnh in / log trong ``app/`` và ``scripts/preflight_config.py`` đưa ``APP_ENV`` qua ``app_env_for_log`` (``config.py``
    ×2, ``main.py`` ×3, ``sentry_init.py``, preflight). Script dev / seed / smoke ngoài ``app/`` không chạy trên đường deploy —
    ngoài phạm vi. Khoá bắt cả ``main.py`` log khởi động (không dựng lifespan được) lẫn lệnh ``print`` trải nhiều dòng."""
    goc = _tim_goc() / "Backend_FastAPI"
    tep = sorted((goc / "app").rglob("*.py")) + [goc / "scripts" / "preflight_config.py"]
    quet = {p.relative_to(goc).as_posix() for p in tep}
    assert {"app/config.py", "app/main.py", "app/core/sentry_init.py", "scripts/preflight_config.py"} <= quet, (
        "khoá tĩnh không nhìn thấy tệp nó canh: " + str(sorted(quet)[:5])
    )
    thay = [
        f"{p.relative_to(goc).as_posix()}:{d}"
        for p in tep
        for d in _lenh_in_hay_log_nhan_app_env_tho(p.read_text(encoding="utf-8"))
    ]
    assert not thay, (
        "lệnh in / log nhận APP_ENV THÔ — giá trị lạ vào log Deploy / docker logs; bọc bằng app.config.app_env_for_log: "
        f"{thay}"
    )


@pytest.mark.parametrize(
    "ma_nguon, dong_mong_doi",
    [
        ('print(\n    f"INFO: {APP_ENV_FOR_CONFIG}"\n)  # log\n', [1]),
        ('log.info("start", environment=settings.APP_ENV)\n', [1]),
        ('print("so %s" % (os.getenv("APP_ENV"),))\n', [1]),
        ('print(f"INFO: {app_env_for_log(settings.APP_ENV)}")\n', []),
        ('x = settings.APP_ENV == "production"\nlog.info("ok")\n', []),
    ],
    ids=["print_nhieu_dong_tho", "log_tu_khoa_tho", "print_getenv_tho", "da_boc_ham", "doc_app_env_khong_in"],
)
def test_l2_khoa_tinh_app_env_tho_bat_dung_lenh(ma_nguon, dong_mong_doi) -> None:
    """ĐỐI CHỨNG của khoá tĩnh (không để nó xanh vì mù): bắt lệnh ``print`` TRẢI NHIỀU DÒNG (``config.py:13-15``), log nhận
    ``APP_ENV`` bằng từ khoá, ``getenv("APP_ENV")`` thô; KHÔNG bắt lệnh đã bọc ``app_env_for_log`` và KHÔNG bắt việc chỉ ĐỌC
    ``APP_ENV`` để so sánh."""
    assert _lenh_in_hay_log_nhan_app_env_tho(ma_nguon) == dong_mong_doi


# =============================================================================
# P5 — Không tệp nào trong app/ + scripts/ được cắt giá trị bí mật vào log
# =============================================================================
# Mở rộng từ một tệp ra toàn bộ mã chạy trong ảnh production. Đường rò đầu tiên
# tìm được là ``config.py`` (``DATABASE_URL[:30]``), nhưng
# ``scripts/rebuild_database.py`` in ``DATABASE_URL[:60]`` — đủ để lộ TRỌN mật
# khẩu, host và một phần tên CSDL, trong một tệp có khả năng phá huỷ dữ liệu.
# Loại trừ ``tests/`` vì test có quyền dựng chuỗi giả để kiểm chính bộ che.

_BIEN_BI_MAT_TOAN_CUC = _BIEN_BI_MAT | {
    "MFA_ENCRYPTION_KEY",
    "POSTGRES_PASSWORD",
    "DEVICE_FINGERPRINT_SALT",
    "MAIL_PASSWORD",
    "SOCKET_PROXY_KEY",  # khoá nginx–máy chủ (gói S-IP, kế hoạch vòng 2 mục 3.9)
}


def test_p5_khong_tep_nao_cat_gia_tri_bi_mat() -> None:
    thu_muc_goc = _tim_goc() / "Backend_FastAPI"
    thay: list[str] = []
    for goc in ("app", "scripts"):
        for duong in (thu_muc_goc / goc).rglob("*.py"):
            cay = ast.parse(duong.read_text(encoding="utf-8"))
            for nut in ast.walk(cay):
                if not isinstance(nut, ast.Subscript) or not isinstance(
                    nut.slice, ast.Slice
                ):
                    continue
                muc = nut.value
                ten = (
                    muc.attr
                    if isinstance(muc, ast.Attribute)
                    else getattr(muc, "id", None)
                )
                if ten in _BIEN_BI_MAT_TOAN_CUC:
                    thay.append(f"{duong.relative_to(thu_muc_goc)}:{nut.lineno} {ten}")
    assert not thay, f"còn cắt giá trị bí mật vào log: {thay}"


# =============================================================================
# P6 — mo_ta_loi_an_toan không được tin `msg` của pydantic
# =============================================================================
# Bản trước xuất ``loc``/``msg``/``type`` và tuyên bố là an toàn vì đã bỏ
# ``input``. Sai: với validator TỰ VIẾT, ``msg`` chính là text của
# ``ValueError`` mà tác giả raise, nên nó mang được bất cứ thứ gì —
# ``raise ValueError(f"gia tri bi mat la {value}")``. Đo được: canary nằm
# nguyên văn trong ``msg`` NGAY CẢ khi đã gọi ``errors(include_input=False,
# include_context=False, include_url=False)``.
#
# Ca canary cũ (P4) dùng lỗi ``int_parsing`` có sẵn — message của nó TÌNH CỜ
# không chứa giá trị, nên nó không canh được biến thể này. Đó là một guard canh
# hụt vì ca kiểm quá dễ.

_CANARY_MSG = "canary-trong-msg-khong-duoc-log"


def test_p6_validator_tu_viet_nhet_gia_tri_vao_msg_khong_lot() -> None:
    from pydantic import BaseModel, field_validator

    from app.utils.redact import mo_ta_loi_an_toan

    class _Mau(BaseModel):
        secret: str = ""

        @field_validator("secret")
        @classmethod
        def _tu_choi(cls, x):
            raise ValueError(f"gia tri bi mat la {x}")

    with pytest.raises(Exception) as thong_tin:
        _Mau(secret=_CANARY_MSG)

    ra = mo_ta_loi_an_toan(thong_tin.value)
    assert _CANARY_MSG not in ra, f"msg của validator tự viết lọt vào log: {ra}"
    # Vẫn phải đủ để sửa: nêu tên field và mã lỗi.
    assert "secret" in ra and "value_error" in ra


def test_p6_khoa_do_nguoi_dung_dat_trong_loc_bi_thay_bang_dau_hoi() -> None:
    """``loc`` có thể chứa KHOÁ của một dict — chính khoá ấy là dữ liệu."""
    from typing import Dict

    from pydantic import BaseModel

    from app.utils.redact import mo_ta_loi_an_toan

    class _Mau(BaseModel):
        m: Dict[str, int] = {}

    with pytest.raises(Exception) as thong_tin:
        _Mau(m={_CANARY_MSG: "khong-phai-so"})

    ra = mo_ta_loi_an_toan(thong_tin.value)
    assert _CANARY_MSG not in ra, f"khoá người dùng lọt vào log: {ra}"
    assert "?" in ra


class _LoiGiaKhongNhanCo(Exception):
    """``errors()`` kiểu cũ: không nhận cờ loại trừ."""

    def __init__(self):
        super().__init__("khong dung message nay")
        self.so_lan_goi_tran = 0

    def errors(self, **kwargs):
        if kwargs:
            raise TypeError("errors() got an unexpected keyword argument")
        self.so_lan_goi_tran += 1
        return [{"type": "value_error", "loc": ("x",), "msg": _CANARY_MSG}]


def test_p6_errors_khong_nhan_co_thi_ve_ten_lop_va_khong_goi_lai() -> None:
    """Không được "thử lại không tham số" — bản trần chính là bản MANG giá trị."""
    from app.utils.redact import mo_ta_loi_an_toan

    loi = _LoiGiaKhongNhanCo()
    ra = mo_ta_loi_an_toan(loi)

    assert _CANARY_MSG not in ra, ra
    assert loi.so_lan_goi_tran == 0, (
        "đã gọi lại errors() không tham số — đó đúng là bản mang giá trị"
    )
    assert "_LoiGiaKhongNhanCo" in ra


class _LoiGiaCauTrucLa(Exception):
    def errors(self, **kwargs):
        return ["khong phai dict", 123]


def test_p6_cau_truc_la_thi_ve_ten_lop() -> None:
    from app.utils.redact import mo_ta_loi_an_toan

    ra = mo_ta_loi_an_toan(_LoiGiaCauTrucLa())
    assert "_LoiGiaCauTrucLa" in ra
    assert "khong phai dict" not in ra


def test_p6_loi_cau_hinh_van_duoc_in_message() -> None:
    """``LoiCauHinh`` là lời cam kết theo KIỂU rằng message chỉ nêu tên biến.

    Nếu ca này đỏ thì mọi thông báo cấu hình thành "chỉ tên lớp", và người vận
    hành mất hẳn manh mối — che quá tay cũng là một kiểu hỏng.
    """
    from app.utils.redact import LoiCauHinh, mo_ta_loi_an_toan

    ra = mo_ta_loi_an_toan(LoiCauHinh("CRITICAL: MFA_ENCRYPTION_KEY must be set"))
    assert "MFA_ENCRYPTION_KEY" in ra


def test_p6_mo_ta_khong_lay_msg_tu_pydantic() -> None:
    """Cổng cấu trúc: bộ mô tả không được đọc khoá ``msg``.

    Đọc bằng AST — một phép kiểm bằng ``in`` sẽ trúng chính đoạn docstring giải
    thích vì sao KHÔNG dùng ``msg``.
    """
    nguon = (
        _tim_goc() / "Backend_FastAPI" / "app" / "utils" / "redact.py"
    ).read_text(encoding="utf-8")
    cay = ast.parse(nguon)
    ham = next(
        n
        for n in ast.walk(cay)
        if isinstance(n, ast.FunctionDef) and n.name == "mo_ta_loi_an_toan"
    )
    doc_msg = [
        n.lineno
        for n in ast.walk(ham)
        if isinstance(n, ast.Constant) and n.value == "msg"
    ]
    assert not doc_msg, f"mo_ta_loi_an_toan còn đọc 'msg' tại dòng {doc_msg}"


# =============================================================================
# Step 4 — ảnh nền nginx vào image store ngay TRƯỚC build, trước 4c (run 40184923904)
# =============================================================================
# Run 40184923904 (25-10-2026): build thành công trên image store containerd mà
# không để lại ảnh nền mang tên tham chiếu ⇒ Step 8b dừng ở cổng G1 SAU KHI ứng
# dụng đã được thay. Bất biến: chuẩn bị ảnh nền chạy TRƯỚC build và trước khi
# đóng cửa ghi (4c); hỏng thì dừng ngay — chưa build, chưa dừng, chưa CSDL. Nó
# đứng SAU 3b có chủ ý: đặt trước 3b thì hạn động của nó che cổng kế hoạch phiên
# (xem test_kiem_nguoc_v7d_go_tung_guard_phien[G0]). Hành vi của chính
# `nginx-anh-nen.sh` được kiểm ở test_nginx_template_packaging.py.

_MOC_ANH_NEN = "nginx-anh-nen chuan-bi"


@_bo_qua_neu_khong_posix
def test_anh_nen_nginx_chuan_bi_TRUOC_build_va_dong_cua(tmp_path: Path) -> None:
    """Đường thuận lợi: gọi ĐÚNG MỘT lần, trước build và trước `docker stop` đầu tiên (4c)."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode == 0, (
        f"stdout:\n{ket.stdout[-3000:]}\nstderr:\n{ket.stderr[-3000:]}"
    )
    dong = nhat_ky.splitlines()
    goi = [i for i, d in enumerate(dong) if d == _MOC_ANH_NEN]
    assert len(goi) == 1, f"phải gọi `{_MOC_ANH_NEN}` đúng một lần, thấy {len(goi)}:\n{nhat_ky}"
    vt_build = next(i for i, d in enumerate(dong) if _MOC_BUILD in d)
    vt_dung = next(i for i, d in enumerate(dong) if d.startswith("docker stop "))
    assert goi[0] < vt_build, "chuẩn bị ảnh nền chạy SAU build (4)"
    assert goi[0] < vt_dung, "chuẩn bị ảnh nền chạy SAU khi đã đóng cửa ghi (4c)"
    # Đường TAY (không phiên): ngân sách CẢ bước (đọc + kéo + đọc lại) là trần 300 s. Đường phiên: xem
    # test_v7d_keo_anh_nen_* .
    assert "nginx-anh-nen ngan_sach=300" in dong, (
        f"ngân sách bước chuẩn bị ảnh nền ở đường tay không phải trần 300 s:\n{nhat_ky}"
    )


@_bo_qua_neu_khong_posix
def test_anh_nen_nginx_hong_thi_DUNG_truoc_build_va_dong_cua(tmp_path: Path) -> None:
    """Chuẩn bị ảnh nền hỏng ⇒ deploy dừng: không build, không đóng cửa ghi, không chạm CSDL."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_NGINX_ANH_NEN_RC="3")
    ra = ket.stdout + ket.stderr

    assert ket.returncode != 0, f"ảnh nền hỏng mà deploy vẫn xanh:\n{ra[-3000:]}"
    assert _MOC_ANH_NEN in nhat_ky, "deploy không gọi bước chuẩn bị ảnh nền"
    assert "chưa chuẩn bị được ảnh nền nginx" in ra, f"thông điệp không nói đúng ca:\n{ra[-2000:]}"
    for moc, buoc in (
        (_MOC_BUILD, "4 build"),
        ("docker stop", "4c đóng cửa ghi"),
        (_MOC_PGDUMP, "5 pg_dump"),
        (_MOC_ALEMBIC, "6 migration"),
    ):
        assert moc not in nhat_ky, f"ảnh nền hỏng mà vẫn chạy tới Step {buoc}:\n{nhat_ky}"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("kich_ban, vi", [
    ({"STUB_GIT_NGINX_LECH": " M nginx/nginx.conf\n"}, "nginx/ trên đĩa KHÁC HEAD"),
    ({"STUB_GIT_STATUS_RC": "128"}, "không so được nginx/ với HEAD"),
], ids=["khac-head", "git-loi"])
def test_nginx_khac_head_thi_dung_truoc_build_va_dong_cua(tmp_path: Path, kich_ban: dict, vi: str) -> None:
    """Sau `rollback-keep-data.sh to-old`, `nginx/` trên đĩa là của bản cũ. Dựng ảnh từ đó thì mọi cổng sau đều xanh."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, **kich_ban)
    ra = ket.stdout + ket.stderr

    assert ket.returncode != 0 and vi in ra, ra[-3000:]
    for moc in (_MOC_BUILD, "docker stop", _MOC_PGDUMP, _MOC_ALEMBIC):
        assert moc not in nhat_ky, f"cây nginx/ sai bản mà vẫn chạy tới `{moc}`:\n{nhat_ky}"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("luc_nao", ["ngay-sau-lan-so", "luc-dang-dung"])
def test_nginx_bi_cham_vao_trong_luc_dung_anh_thi_dung_truoc_dong_cua(tmp_path: Path, luc_nao: str) -> None:
    """Khoá deploy không khoá trình soạn thảo. Dựng xong thì cây lại đúng y HEAD, nên hỏi lại `git status` cũng không thấy gì."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_CHAM_NGINX=luc_nao)
    ra = ket.stdout + ket.stderr

    assert ket.returncode != 0 and "bị chạm vào trong lúc dựng ảnh" in ra, ra[-3000:]
    assert _MOC_BUILD in nhat_ky, nhat_ky
    for moc in ("preflight_config", "docker stop", _MOC_PGDUMP, _MOC_ALEMBIC):
        assert moc not in nhat_ky, f"không biết ảnh mang bản nào mà vẫn chạy tới `{moc}`:\n{nhat_ky}"


# =============================================================================
# Step 3b — tài sản rollback: mọi nhánh hỏng đều phải DỪNG TRƯỚC build
# =============================================================================
# Bất biến của cả nhóm: khi tài sản rollback KHÔNG tạo được, `docker compose
# build` không được chạy. Build là biên đầu tiên tốn kém và là biên cuối cùng
# còn rẻ để quay đầu — sau nó là pg_dump, alembic, rồi thay container.
#
# Mỗi ca dưới đây vi phạm ĐÚNG MỘT bất biến, để khi đỏ thì biết đỏ vì gì.

_MARKER_THIEU_SHA = (
    "# marker-version\t1\n"
    "backend\t" + _ANH_GIA["backend"] + "\t" + _cid_gia("backend") + "\n"
)


def _manifest_da_xuat_ban(goc: Path) -> list[Path]:
    return sorted((goc / "ops").glob("pre-*/rollback_manifest_*.txt"))


@_bo_qua_neu_khong_posix
def test_ra_duong_thuan_loi_tao_du_bon_tag_va_goi_preflight(tmp_path: Path) -> None:
    """Guard không được chặn nhầm ca lành — nếu không, nó vô dụng theo cách khác."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode == 0, (
        f"stdout:\n{ket.stdout[-3000:]}\nstderr:\n{ket.stderr[-3000:]}"
    )
    assert _MOC_BUILD in nhat_ky, "đường thuận lợi mà không tới build"

    # Bốn tag, không phải hai: celery-worker/celery-beat có ảnh RIÊNG.
    for dv in _DICH_VU_RA:
        assert f"docker tag {_ANH_GIA[dv]} qlts-{dv}:pre-" in nhat_ky, (
            f"thiếu lệnh tag cho '{dv}' — rollback sẽ lùi thiếu service.\n{nhat_ky}"
        )

    ban_ke = _manifest_da_xuat_ban(goc)
    assert len(ban_ke) == 1, f"phải có đúng một bản kê, thấy {ban_ke}"
    noi_dung = ban_ke[0].read_text(encoding="utf-8")

    # `# git-rev` phải là SHA CŨ (từ marker), KHÔNG phải HEAD hiện tại. Đây là
    # toàn bộ lý do marker tồn tại: deploy.yml đã ff-merge nên HEAD đã là SHA mới.
    assert f"# git-rev\t{_SHA_CU}" in noi_dung, (
        f"bản kê phải ghim SHA CŨ {_SHA_CU}, không phải HEAD.\n{noi_dung}"
    )
    assert f"# target-rev\t{_SHA_MOI}" in noi_dung
    for dv in _DICH_VU_RA:
        assert (
            f"{dv}\t{_cid_gia(dv)}\t{_ANH_GIA[dv]}\t" in noi_dung
        ), f"bản kê thiếu dòng '{dv}'"

    # Preflight phải chạy NGAY, và phải ở chế độ local-only: nhánh GHCR sẽ dừng
    # ở cổng đăng nhập vì VPS có `auths` rỗng.
    assert _MOC_PREFLIGHT_RA in nhat_ky, "không gọi rollback-preflight"
    assert "rollback-preflight local_only=1" in nhat_ky, (
        f"preflight phải được gọi với LOCAL_ONLY=1.\n{nhat_ky}"
    )
    assert "rollback-preflight manifest_ton_tai=1" in nhat_ky, (
        "preflight được gọi trước khi bản kê tồn tại — sai thứ tự"
    )

    # Marker mới phải mô tả SHA vừa deploy.
    marker = (goc / "ops" / "last-deploy.marker").read_text(encoding="utf-8")
    assert f"# deployed-sha\t{_SHA_MOI}" in marker, f"marker chưa cập nhật:\n{marker}"
    for dv in _DICH_VU_RA:
        assert f"{dv}\t{_ANH_GIA[dv]}\t" in marker, f"marker thiếu '{dv}'"


@_bo_qua_neu_khong_posix
def test_ra_thieu_marker_thi_dung_truoc_build(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path, marker=None)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode != 0, "thiếu marker mà deploy vẫn thoát 0"
    assert _MOC_BUILD not in nhat_ky, (
        f"đã build dù không biết ảnh cũ thuộc commit nào:\n{nhat_ky}"
    )
    assert _MOC_PGDUMP not in nhat_ky, "đã chạm CSDL"
    assert not _manifest_da_xuat_ban(goc), "không được xuất bản bản kê nào"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,than_marker",
    [
        ("thiếu dòng deployed-sha", _MARKER_THIEU_SHA),
        ("sha không đủ 40 ký tự", _noi_dung_marker(sha="a" * 39)),
        ("sha có ký tự không phải hex", _noi_dung_marker(sha="g" * 40)),
        (
            "marker chỉ có 3/4 service",
            _noi_dung_marker(
                anh={k: v for k, v in _ANH_GIA.items() if k != "frontend"}
            ),
        ),
    ],
)
def test_ra_marker_hong_thi_dung_truoc_build(
    tmp_path: Path, ten_ca: str, than_marker: str
) -> None:
    goc = _dung_san_khau(tmp_path, marker=than_marker)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode != 0, f"{ten_ca}: deploy phải dừng"
    assert _MOC_BUILD not in nhat_ky, f"{ten_ca}: đã build\n{nhat_ky}"
    assert not _manifest_da_xuat_ban(goc), f"{ten_ca}: đã xuất bản bản kê"


def _them_dong(dong: str) -> str:
    return _noi_dung_marker() + dong + "\n"


def _doi(cu: str, moi: str) -> str:
    assert cu in _noi_dung_marker(), cu
    return _noi_dung_marker().replace(cu, moi, 1)


# Mỗi marker chỉ khác bản tốt ĐÚNG MỘT chỗ. Cột hai: có dùng được không.
_MARKER_DOI_CHIEU = {
    "phien-ban-1": (_noi_dung_marker(), True),
    "phien-ban-2": (_doi("# marker-version\t1", "# marker-version\t2"), True),
    "co-dong-trong": (_doi("backend\t", "\nbackend\t"), True),
    "phien-ban-3": (_doi("# marker-version\t1", "# marker-version\t3"), False),
    "phien-ban-co-CR": (_doi("# marker-version\t1", "# marker-version\t1\r"), False),
    "thieu-phien-ban": (_doi("# marker-version\t1\n", ""), False),
    "hai-dong-phien-ban": (_them_dong("# marker-version\t1"), False),
    "thieu-sha": (_doi(f"# deployed-sha\t{_SHA_CU}\n", ""), False),
    "hai-dong-sha": (_them_dong(f"# deployed-sha\t{_SHA_CU}"), False),
    "sha-39-ky-tu": (_noi_dung_marker(sha="a" * 39), False),
    "sha-41-ky-tu": (_noi_dung_marker(sha="a" * 41), False),
    "sha-khong-phai-hex": (_noi_dung_marker(sha="g" * 40), False),
    "sha-chu-hoa": (_noi_dung_marker(sha="A" * 40), False),
    "ba-dich-vu": (_noi_dung_marker(anh={k: v for k, v in _ANH_GIA.items() if k != "frontend"}), False),
    "hai-dong-mot-dich-vu": (_them_dong(f"backend\t{_ANH_GIA['backend']}\t{_cid_gia('backend')}"), False),
    "dich-vu-la": (_them_dong(f"postgres\t{_ANH_GIA['backend']}\t{_cid_gia('backend')}"), False),
    "dich-vu-khong-co-anh": (_doi(f"backend\t{_ANH_GIA['backend']}", "backend\t"), False),
    "anh-khong-phai-sha256": (_doi(_ANH_GIA["backend"], "sha512:" + "b" * 64), False),
    "anh-63-ky-tu": (_doi(_ANH_GIA["backend"], "sha256:" + "b" * 63), False),
    "anh-khong-phai-hex": (_doi(_ANH_GIA["backend"], "sha256:" + "z" * 64), False),
    # Dựng lại container bằng chính ảnh ấy (gạt cần đóng băng tuyển sinh): marker giữ mã container cũ mà vẫn đúng bản.
    "ma-container-khac": (_doi(_cid_gia("backend"), "9" * 64), True),
}


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("than_marker, dung_duoc", list(_MARKER_DOI_CHIEU.values()), ids=list(_MARKER_DOI_CHIEU))
def test_marker_sha_cua_rollback_keep_data_cung_luat_voi_step_3b(tmp_path: Path, than_marker: str, dung_duoc: bool) -> None:
    """`rollback-keep-data.sh` đọc marker bằng hàm RIÊNG của nó. Dễ hơn Step 3b thì `before-deploy` báo xong rồi deploy lại
    dừng; chặt hơn thì nó từ chối một máy mà deploy vẫn chạy được."""
    goc = _dung_san_khau(tmp_path, marker=than_marker)
    script = (_DEPLOY.parent / "rollback-keep-data.sh").read_text(encoding="utf-8")
    ham = re.search(r"^marker_sha\(\) \{\n.*?^\}\n", script, re.M | re.S)
    assert ham, "rollback-keep-data.sh không còn hàm marker_sha"
    doc = subprocess.run(
        [_BASH, "-c", f'APP_SERVICES="{" ".join(_DICH_VU_RA)}"\n{ham[0]}marker_sha "$1"', "_", str(goc / "ops" / "last-deploy.marker")],
        capture_output=True, text=True, timeout=30)
    assert (doc.returncode, doc.stdout.strip()) == (0, _SHA_CU if dung_duoc else ""), doc.stderr

    ket, nhat_ky = _chay_deploy(goc)
    assert (_MOC_BUILD in nhat_ky) == dung_duoc, f"Step 3b nói khác:\n{(ket.stdout + ket.stderr)[-3000:]}"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("dich_vu", _DICH_VU_RA)
def test_ra_marker_lech_mot_service_thi_dung(tmp_path: Path, dich_vu: str) -> None:
    """Lệch DÙ CHỈ MỘT service thì dừng.

    Ca này chạy cho cả bốn service vì một guard chỉ so `backend` sẽ xanh ở ba
    ca còn lại — đúng lớp lỗi "vá một nhánh còn bốn nhánh".
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_IMG_LECH=dich_vu)

    assert ket.returncode != 0, f"'{dich_vu}' lệch mà deploy vẫn thoát 0"
    assert (
        dich_vu in ket.stdout + ket.stderr
    ), "thông điệp lỗi phải nêu ĐÍCH DANH service lệch"
    assert _MOC_BUILD not in nhat_ky, f"đã build dù marker lệch ở '{dich_vu}'"
    assert not _manifest_da_xuat_ban(goc)


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("dich_vu", _DICH_VU_RA)
def test_ra_thieu_mot_container_thi_dung(tmp_path: Path, dich_vu: str) -> None:
    """`compose ps -q` trả RỖNG mà vẫn exit 0 — đúng cái bẫy "lệnh trả 0"."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_PS_Q_THIEU=dich_vu)

    assert ket.returncode != 0, f"thiếu container '{dich_vu}' mà deploy vẫn thoát 0"
    assert _MOC_BUILD not in nhat_ky, f"đã build dù thiếu container '{dich_vu}'"
    assert not _manifest_da_xuat_ban(goc)


@_bo_qua_neu_khong_posix
def test_ra_image_id_rong_thi_dung(tmp_path: Path) -> None:
    """Chuỗi rỗng trôi qua mọi phép so — phải bắt tại chỗ đọc, không để nó đi xa."""
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_IMG_RONG="celery-beat")

    assert ket.returncode != 0, "image ID rỗng mà deploy vẫn thoát 0"
    assert _MOC_BUILD not in nhat_ky
    assert not _manifest_da_xuat_ban(goc)


@_bo_qua_neu_khong_posix
def test_ra_tag_da_ton_tai_thi_khong_ghi_de(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_IMAGE_INSPECT_RC="0")

    assert ket.returncode != 0, "tag đã tồn tại mà deploy vẫn thoát 0"
    assert _MOC_TAG_ANH not in nhat_ky, f"đã ghi đè tag có sẵn:\n{nhat_ky}"
    assert _MOC_BUILD not in nhat_ky
    assert not _manifest_da_xuat_ban(goc)


@_bo_qua_neu_khong_posix
def test_ra_loi_giua_chung_khong_xuat_ban_ban_ke(tmp_path: Path) -> None:
    """`docker tag` hỏng ở giữa thì KHÔNG được để lại bản kê nào.

    Bản kê nửa vời nguy hiểm hơn không có bản kê: preflight của lượt sau sẽ đọc
    được vài dòng đầu rồi tuyên bố có đường lùi cho một bộ ảnh không đủ.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_TAG_RC="1")

    assert ket.returncode != 0, "tag hỏng mà deploy vẫn thoát 0"
    assert not _manifest_da_xuat_ban(goc), "đã xuất bản bản kê dù tag hỏng giữa chừng"
    assert _MOC_BUILD not in nhat_ky
    assert (
        _MOC_PREFLIGHT_RA not in nhat_ky
    ), "gọi preflight trên bộ tài sản chưa hoàn chỉnh"


@_bo_qua_neu_khong_posix
@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,gia_tri",
    [
        ("compose config in RỖNG", "rong"),
        ("compose config in JSON hỏng", "hong"),
        ("compose config thoát khác 0", "rc"),
        ("model KHÔNG có service nào `build:`", "thieu"),
    ],
)
def test_ra_stub_compose_config_hong_thi_deploy_DUNG(
    tmp_path: Path, ten_ca: str, gia_tri: str
) -> None:
    """Kiểm ngược cho chính SÂN KHẤU vừa thêm.

    Stub `docker` nay trả lời `compose config --format json`, vì `deploy.sh` dẫn
    xuất danh sách service ghim từ model Compose thay cho một hằng chép tay. Một
    sân khấu mới mà không có phép kiểm ngược thì nó chỉ đang **làm xanh** mọi ca
    đi qua Step 3b — đúng loại xanh giả mà bộ test này tồn tại để chặn.

    Bốn biến thể dưới đây phá ĐÚNG MỘT thứ mỗi lần, và cả bốn phải làm `deploy.sh`
    DỪNG TRƯỚC build, trước khi chạm CSDL.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_COMPOSE_CONFIG=gia_tri)

    assert ket.returncode != 0, (
        f"{ten_ca}: model Compose không dùng được mà deploy vẫn thoát 0 ⇒ danh "
        f"sách ghim rỗng/sai vẫn đi tiếp:\n{nhat_ky}"
    )
    assert _MOC_BUILD not in nhat_ky, (
        f"{ten_ca}: đã BUILD dù chưa biết phải ghim những ảnh nào — build ghi đè "
        f"tag trước khi tài sản rollback tồn tại:\n{nhat_ky}"
    )
    assert _MOC_PGDUMP not in nhat_ky, f"{ten_ca}: đã chạm CSDL"


def test_ra_stub_compose_config_DUNG_thi_deploy_di_tiep(tmp_path: Path) -> None:
    """Đối chứng cho bốn ca trên: sân khấu mặc định phải XANH.

    Không có ca này thì bốn ca kia vẫn đỏ ngay cả khi `deploy.sh` hỏng vì một lý
    do khác hẳn, và ta không biết mình đang đo cái gì.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode == 0, f"đường thuận lợi mà vẫn chặn:\n{nhat_ky}"
    assert _MOC_BUILD in nhat_ky, "đường thuận lợi phải tới được build"


def test_ra_preflight_do_thi_dung_truoc_build(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_ROLLBACK_PREFLIGHT_RC="1")

    assert ket.returncode != 0, "preflight đỏ mà deploy vẫn thoát 0"
    assert _MOC_PREFLIGHT_RA in nhat_ky, "preflight phải được gọi rồi mới đỏ"
    assert _MOC_BUILD not in nhat_ky, (
        f"đã build dù tài sản rollback không dùng được:\n{nhat_ky}"
    )
    assert _MOC_PGDUMP not in nhat_ky, "đã chạm CSDL"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,kich_ban",
    [
        ("bật mà thiếu lý do", {"QLTS_SKIP_ROLLBACK_ASSET": "1"}),
        (
            "lý do rỗng",
            {"QLTS_SKIP_ROLLBACK_ASSET": "1", "QLTS_SKIP_ROLLBACK_ASSET_REASON": ""},
        ),
        (
            "lý do có xuống dòng",
            {
                "QLTS_SKIP_ROLLBACK_ASSET": "1",
                "QLTS_SKIP_ROLLBACK_ASSET_REASON": "vi\nly do",
            },
        ),
        (
            "lý do có tab",
            {
                "QLTS_SKIP_ROLLBACK_ASSET": "1",
                "QLTS_SKIP_ROLLBACK_ASSET_REASON": "vi\tly do",
            },
        ),
        (
            "giá trị 'true' không được coi là bật",
            {
                "QLTS_SKIP_ROLLBACK_ASSET": "true",
                "QLTS_SKIP_ROLLBACK_ASSET_REASON": "co ly do",
            },
        ),
        ("giá trị 'yes'", {"QLTS_SKIP_ROLLBACK_ASSET": "yes"}),
        ("giá trị rỗng", {"QLTS_SKIP_ROLLBACK_ASSET": ""}),
    ],
)
def test_ra_thoat_hiem_khong_hop_le_thi_dung(
    tmp_path: Path, ten_ca: str, kich_ban: dict
) -> None:
    """Cổng thoát hiểm phải fail-closed ở MỌI cách dùng sai.

    Đặc biệt: một giá trị lạ (`true`, `yes`, rỗng) KHÔNG được hiểu là "bật".
    Biến đặt sai chính tả mà được coi như bỏ qua là cách cổng tự tắt đúng lúc
    cần canh nhất.
    """
    goc = _dung_san_khau(tmp_path, marker=None)
    ket, nhat_ky = _chay_deploy(goc, **kich_ban)

    assert ket.returncode != 0, f"{ten_ca}: deploy phải dừng"
    assert _MOC_BUILD not in nhat_ky, f"{ten_ca}: đã build\n{nhat_ky}"


@_bo_qua_neu_khong_posix
def test_ra_thoat_hiem_hop_le_thi_di_tiep_va_ghi_vet(tmp_path: Path) -> None:
    """Bỏ qua ĐÚNG CÁCH thì deploy chạy — nhưng phải để lại vết đọc được."""
    goc = _dung_san_khau(tmp_path, marker=None)
    ket, nhat_ky = _chay_deploy(
        goc,
        QLTS_SKIP_ROLLBACK_ASSET="1",
        QLTS_SKIP_ROLLBACK_ASSET_REASON="hotfix P0, registry dang sap",
    )

    assert ket.returncode == 0, (
        f"stdout:\n{ket.stdout[-3000:]}\nstderr:\n{ket.stderr[-3000:]}"
    )
    assert _MOC_BUILD in nhat_ky, "bỏ qua hợp lệ mà không tới build"
    assert not _manifest_da_xuat_ban(goc), "bỏ qua rồi mà vẫn tạo bản kê"
    assert "hotfix P0" in ket.stdout, "lý do phải xuất hiện trong log deploy"

    marker = (goc / "ops" / "last-deploy.marker").read_text(encoding="utf-8")
    assert "# asset-skipped\thotfix P0, registry dang sap" in marker, (
        f"marker phải ghi lại rằng lượt này KHÔNG có tài sản:\n{marker}"
    )


@_bo_qua_neu_khong_posix
def test_kiem_nguoc_go_khoi_tai_san_thi_thieu_marker_van_build(tmp_path: Path) -> None:
    """Gỡ đúng khối đang canh và xác nhận nó ĐỎ — không thì "vẫn xanh" vô nghĩa.

    Biến thể tinh vi nhất: xoá trọn Step 3b nhưng giữ nguyên mọi thứ khác. Nếu
    build vẫn không chạy sau khi gỡ, guard này không phải thứ đang chặn và cả
    nhóm ca trên đang xanh nhờ một cơ chế khác.
    """
    van = _DEPLOY.read_text(encoding="utf-8")
    dau = van.rindex("# ====", 0, van.index("# Step 3b: TÀI SẢN ROLLBACK"))
    cuoi = van.rindex("# ====", 0, van.index("# Step 4: Build Docker images"))
    dot_bien = van[:dau] + van[cuoi:]
    # Bám vào THÂN guard, không bám chữ "Step 3b": chuỗi đó còn xuất hiện trong
    # chú thích của Step 8c, nên phép kiểm theo tên mục sẽ luôn đỏ và ca đột
    # biến không bao giờ chạy tới phần có nghĩa.
    assert "LỆCH marker ở" not in dot_bien, "đột biến chưa gỡ được thân guard"
    assert "rollback-preflight.sh" not in dot_bien, "đột biến còn sót lời gọi preflight"

    goc = _dung_san_khau(tmp_path, deploy_sh=dot_bien, marker=None)
    _, nhat_ky = _chay_deploy(goc)

    assert _MOC_BUILD in nhat_ky, (
        "gỡ Step 3b mà build VẪN không chạy ⇒ thứ chặn build không phải guard này.\n"
        f"nhật ký:\n{nhat_ky}"
    )


# =============================================================================
# Bốn lỗ fail-closed phát hiện khi rà lại (18-09-2026) — mỗi lỗ một nhóm ca
# =============================================================================


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,env_them",
    [
        (
            "cả hai biến",
            "QLTS_SKIP_ROLLBACK_ASSET=1\nQLTS_SKIP_ROLLBACK_ASSET_REASON=x\n",
        ),
        ("chỉ biến cờ", "QLTS_SKIP_ROLLBACK_ASSET=1\n"),
        ("chỉ biến lý do", "QLTS_SKIP_ROLLBACK_ASSET_REASON=x\n"),
        ("cờ đặt =0", "QLTS_SKIP_ROLLBACK_ASSET=0\n"),
    ],
)
def test_ra_thoat_hiem_trong_env_production_thi_dung(
    tmp_path: Path, ten_ca: str, env_them: str
) -> None:
    """Cổng thoát hiểm KHÔNG được trở thành cấu hình thường trực.

    `deploy.sh` `source .env.production`, nên hai biến ghi vào tệp đó một lần
    rồi quên sẽ khiến MỌI deploy sau tự bỏ qua tài sản — trái hợp đồng "gõ tay
    mỗi lượt". Kể cả `=0` cũng phải từ chối: vấn đề là chúng NẰM TRONG TỆP,
    không phải giá trị chúng mang.
    """
    goc = _dung_san_khau(tmp_path, env_them=env_them)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode != 0, f"{ten_ca}: deploy phải dừng"
    assert ".env.production" in ket.stdout, f"{ten_ca}: thông điệp phải nêu đúng nguồn"
    assert _MOC_BUILD not in nhat_ky, f"{ten_ca}: đã build"


@_bo_qua_neu_khong_posix
def test_ra_thoat_hiem_dong_lenh_van_chay_du_env_sach(tmp_path: Path) -> None:
    """Kiểm ngược của ca trên: gõ tay trên dòng lệnh thì VẪN phải đi tiếp.

    Không có ca này thì một guard chặn nhầm cả đường hợp lệ vẫn xanh.
    """
    goc = _dung_san_khau(tmp_path, marker=None)
    ket, _ = _chay_deploy(
        goc,
        QLTS_SKIP_ROLLBACK_ASSET="1",
        QLTS_SKIP_ROLLBACK_ASSET_REASON="hotfix P0",
    )
    assert ket.returncode == 0, f"stdout:\n{ket.stdout[-2500:]}"


@_bo_qua_neu_khong_posix
def test_ra_ly_do_co_backslash_thi_dung(tmp_path: Path) -> None:
    """`\\n` là HAI ký tự, không phải newline — phép kiểm cntrl không bắt được.

    Với `echo -e` nó từng đẻ ra một dòng log giả. Hai lớp phòng thủ: log đã
    chuyển sang `printf '%s'`, và lý do từ chối dấu gạch chéo ngược.
    """
    goc = _dung_san_khau(tmp_path, marker=None)
    ket, _ = _chay_deploy(
        goc,
        QLTS_SKIP_ROLLBACK_ASSET="1",
        QLTS_SKIP_ROLLBACK_ASSET_REASON="hotfix\\n[DEPLOY] gia mao",
    )
    assert ket.returncode != 0, "lý do chứa backslash mà deploy vẫn chạy"
    assert "\n[DEPLOY] gia mao" not in ket.stdout, "đã đẻ ra dòng log giả"


@_bo_qua_neu_khong_posix
def test_ra_log_khong_dien_giai_escape_trong_thong_diep(tmp_path: Path) -> None:
    """Chứng minh chính hàm log đã hết diễn giải escape, độc lập với guard lý do."""
    goc = _dung_san_khau(tmp_path, marker=None)
    (goc / "scripts" / "thu.sh").write_text(
        "source scripts/deploy.sh 2>/dev/null || true\n", encoding="utf-8", newline="\n"
    )
    ket = subprocess.run(
        ["bash", "-c", 'sed -n "/^log()/,/^cutover()/p" scripts/deploy.sh > /tmp/f.sh; '
         'RED=; GREEN=; YELLOW=; NC=; . /tmp/f.sh; log "a\\nb"'],
        cwd=str(goc), capture_output=True, text=True, timeout=60,
    )
    assert ket.stdout.count("\n") == 1, (
        f"log() vẫn tách '\\n' thành dòng mới: {ket.stdout!r}"
    )
    assert "a\\nb" in ket.stdout, f"log() phải in nguyên văn: {ket.stdout!r}"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,than_marker",
    [
        (
            "thiếu marker-version",
            _noi_dung_marker().replace("# marker-version\t1\n", ""),
        ),
        (
            # ĐỔI 24-09-2026: `2` nay là phiên bản HỢP LỆ (marker v2 ghi đủ mọi
            # image runtime bị build ghi đè, kể cả nginx). Đường ĐỌC chấp nhận cả
            # 1 lẫn 2; đường GHI luôn là 2. Nên ca "phiên bản lạ" phải dùng một
            # số thật sự lạ — giữ `2` ở đây là canh một hợp đồng đã hết hiệu lực.
            "marker-version ngoài {1,2}",
            _noi_dung_marker().replace("# marker-version\t1", "# marker-version\t3"),
        ),
        (
            "marker-version hai lần",
            "# marker-version\t1\n" + _noi_dung_marker(),
        ),
        (
            "deployed-sha hai lần mâu thuẫn",
            _noi_dung_marker() + f"# deployed-sha\t{'e' * 40}\n",
        ),
        (
            "một service khai hai lần",
            _noi_dung_marker() + f"backend\t{_ANH_GIA['backend']}\t{_cid_gia('backend')}\n",
        ),
        (
            "có dòng service lạ",
            _noi_dung_marker() + f"postgres\t{_ANH_GIA['backend']}\t{_cid_gia('postgres')}\n",
        ),
        (
            "image ID thiếu tiền tố sha256",
            _noi_dung_marker(anh={**_ANH_GIA, "frontend": "f" * 64}),
        ),
        (
            "image ID chỉ 12 hex (tiền tố rút gọn)",
            _noi_dung_marker(anh={**_ANH_GIA, "celery-beat": "sha256:" + "d" * 12}),
        ),
        (
            "image ID có ký tự không phải hex",
            _noi_dung_marker(anh={**_ANH_GIA, "backend": "sha256:" + "z" * 64}),
        ),
    ],
)
def test_ra_marker_sai_hinh_dang_thi_dung(
    tmp_path: Path, ten_ca: str, than_marker: str
) -> None:
    """Marker phải ĐÚNG HÌNH DẠNG, không chỉ "có dòng ta cần".

    `head -1` là cái bẫy: marker có hai dòng `deployed-sha` mâu thuẫn vẫn qua
    cổng và ta ghim theo dòng đầu mà không biết dòng sau nói khác.
    """
    goc = _dung_san_khau(tmp_path, marker=than_marker)
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode != 0, f"{ten_ca}: deploy phải dừng"
    assert _MOC_BUILD not in nhat_ky, f"{ten_ca}: đã build\n{nhat_ky}"
    assert not _manifest_da_xuat_ban(goc), f"{ten_ca}: đã xuất bản bản kê"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("lan_hong", [2, 3, 4])
def test_ra_tag_hong_GIUA_CHUNG_khong_xuat_ban_ban_ke(
    tmp_path: Path, lan_hong: int
) -> None:
    """Hỏng ở tag thứ 2/3/4 — tức ĐÃ tạo được 1–3 tag rồi mới gãy.

    `STUB_TAG_RC=1` làm hỏng ngay lệnh đầu, nên nó chưa từng thi hành nhánh
    "dở dang thật". Ca này mới là ca mà bản kê nửa vời có thể ra đời.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_TAG_FAIL_AT=str(lan_hong))

    assert ket.returncode != 0, f"gãy ở tag #{lan_hong} mà deploy vẫn thoát 0"
    assert nhat_ky.count("docker tag ") == lan_hong, (
        f"kịch bản chưa đúng: muốn gãy ở lần {lan_hong}, "
        f"thấy {nhat_ky.count('docker tag ')} lần gọi"
    )
    assert not _manifest_da_xuat_ban(goc), "đã xuất bản bản kê dù tag gãy giữa chừng"
    assert _MOC_PREFLIGHT_RA not in nhat_ky, "gọi preflight trên bộ tài sản dở dang"
    assert _MOC_BUILD not in nhat_ky


@_bo_qua_neu_khong_posix
def test_ra_preflight_do_thi_khong_co_ban_ke_chinh_thuc(tmp_path: Path) -> None:
    """Preflight đỏ ⇒ KHÔNG được để lại bản kê mang tên chính thức.

    Bản trước `mv` sang tên thật RỒI mới chạy preflight, nên khi đỏ vẫn còn một
    tệp trông hoàn chỉnh, không dấu hiệu nào nói nó chưa đạt — và lượt sau sẽ
    tin nó.
    """
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_ROLLBACK_PREFLIGHT_RC="1")

    assert ket.returncode != 0
    assert _MOC_PREFLIGHT_RA in nhat_ky, "preflight phải được gọi rồi mới đỏ"
    assert not _manifest_da_xuat_ban(goc), (
        "preflight ĐỎ mà bản kê chính thức vẫn nằm lại — lượt sau sẽ tin nó"
    )
    # Và cũng không để lại tệp tạm nào.
    con_lai = [p.name for p in (goc / "ops").rglob("*") if p.is_file()]
    assert not [n for n in con_lai if ".tmp" in n], f"còn tệp tạm: {con_lai}"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,kich_ban",
    [
        ("thiếu container ở 8c", {"STUB_PS_Q_THIEU_SAU_BUILD": "celery-beat"}),
        ("image ID rỗng ở 8c", {"STUB_IMG_RONG_SAU_BUILD": "frontend"}),
    ],
)
def test_ra_loi_o_step_8c_giu_marker_cu_nguyen_ven(
    tmp_path: Path, ten_ca: str, kich_ban: dict
) -> None:
    """Nhánh lỗi của Step 8c chưa từng được thi hành trước ca này.

    `STUB_PS_Q_THIEU`/`STUB_IMG_RONG` làm Step 3b đỏ NGAY, nên chúng không bao
    giờ chạm tới 8c. Hai kịch bản `_SAU_BUILD` chỉ hỏng sau khi build đã chạy.

    Bất biến: marker CŨ phải còn byte-identical, không tệp tạm nào nằm lại, và
    KHÔNG in dòng hoàn tất.
    """
    goc = _dung_san_khau(tmp_path)
    truoc = (goc / "ops" / "last-deploy.marker").read_bytes()

    ket, nhat_ky = _chay_deploy(goc, **kich_ban)

    assert _MOC_BUILD in nhat_ky, f"{ten_ca}: chưa tới build ⇒ chưa chạm được 8c"
    # Từ Step 4c (vá 12-10-2026) "đã build" KHÔNG còn đồng nghĩa "tới được 8c":
    # 4c cũng đọc `ps -q`. Đòi thấy lệnh dựng container của Step 8 để ca này
    # không xanh vì đỏ ở một bước khác.
    assert _MOC_STEP8 in nhat_ky, f"{ten_ca}: chưa tới Step 8 ⇒ chưa chạm được 8c:\n{nhat_ky}"
    assert ket.returncode != 0, f"{ten_ca}: lỗi ở 8c mà deploy vẫn thoát 0"

    sau = (goc / "ops" / "last-deploy.marker").read_bytes()
    assert sau == truoc, f"{ten_ca}: marker cũ đã bị sửa — lượt sau sẽ ghim nhầm"

    con_lai = [p.name for p in (goc / "ops").rglob("*") if p.is_file()]
    assert not [n for n in con_lai if ".tmp" in n], f"{ten_ca}: còn tệp tạm {con_lai}"
    assert "Deployment completed successfully" not in ket.stdout, (
        f"{ten_ca}: in dòng hoàn tất dù marker chưa ghi được"
    )


def _go_moi_lop_bao_ve_env(van: str) -> str:
    """Đột biến: gỡ TẤT CẢ các lớp chặn `.env.production`.

    Có BA lớp, không phải hai — lượt viết ca này đầu tiên đã sót lớp 3 và đột
    biến không tái hiện được lỗ:

    1. chụp giá trị TRƯỚC `source` rồi chỉ dùng bản chụp ⇒ giá trị từ tệp env
       không bao giờ được đọc;
    2. từ chối to tiếng nếu tệp env tái khai báo;
    3. `unset` sau `source` ⇒ dù có lọt qua (1) và (2), biến vẫn bị xoá trước
       khi tới Step 3b.

    Gỡ riêng lớp 2 thì lỗ KHÔNG mở lại, nên một ca đột biến chỉ gỡ lớp 2 sẽ
    chứng minh nhầm. Phải gỡ cả ba.
    """
    dau = van.index('if [ "${QLTS_SKIP_ROLLBACK_ASSET+co}" = "co" ] \\')
    # Cắt qua HẾT dòng `unset` (lớp 3), không dừng ngay trước nó.
    cuoi = van.index("\n", van.index("unset QLTS_SKIP_ROLLBACK_ASSET", dau)) + 1
    van = van[:dau] + van[cuoi:]
    van = van.replace('if [ "$_RA_SKIP_CO" = "1" ]; then', 'if true; then', 1)
    van = van.replace(
        'case "$_RA_SKIP_GIATRI" in', 'case "${QLTS_SKIP_ROLLBACK_ASSET:-0}" in', 1
    )
    van = van.replace('if [ "$_RA_REASON_CO" != "1" ]; then', "if false; then", 1)
    van = van.replace(
        'if [ -z "$_RA_REASON_GIATRI" ]; then', "if false; then", 1
    )
    return van


@_bo_qua_neu_khong_posix
def test_kiem_nguoc_go_moi_lop_thi_env_production_bat_duoc_vinh_vien(
    tmp_path: Path,
) -> None:
    """Gỡ đúng thứ đang canh và xác nhận lỗ MỞ LẠI — không thì "vẫn xanh" vô nghĩa.

    Sau đột biến, `.env.production` khai hai biến là đủ để deploy **âm thầm bỏ
    qua** tài sản rollback: thoát 0, tới build, không bản kê nào. Đó chính là
    hình dạng của lỗ "bật vĩnh viễn" mà bản vá đóng lại.
    """
    dot_bien = _go_moi_lop_bao_ve_env(_DEPLOY.read_text(encoding="utf-8"))
    assert "được khai báo trong .env.production" not in dot_bien

    goc = _dung_san_khau(
        tmp_path,
        deploy_sh=dot_bien,
        env_them="QLTS_SKIP_ROLLBACK_ASSET=1\nQLTS_SKIP_ROLLBACK_ASSET_REASON=x\n",
    )
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode == 0, (
        f"đột biến phải chạy trót lọt mới chứng minh được lỗ.\n"
        f"stdout:\n{ket.stdout[-2500:]}"
    )
    assert _MOC_BUILD in nhat_ky, "đột biến chưa tới build"
    assert not _manifest_da_xuat_ban(goc), (
        "đột biến vẫn tạo bản kê ⇒ chưa tái hiện được lỗ bỏ-qua"
    )


@_bo_qua_neu_khong_posix
def test_ra_lop_chup_truoc_source_tu_no_da_du_vo_hieu_env(tmp_path: Path) -> None:
    """Chỉ gỡ lớp 2: lỗ KHÔNG mở lại, vì lớp 1 vẫn bỏ qua giá trị từ tệp env.

    Ca này khoá lại đúng lý do vì sao ca đột biến ở trên phải gỡ CẢ BA lớp —
    nếu ai đó sau này rút gọn nó, ca này sẽ đỏ.
    """
    van = _DEPLOY.read_text(encoding="utf-8")
    dau = van.index('if [ "${QLTS_SKIP_ROLLBACK_ASSET+co}" = "co" ] \\')
    cuoi = van.index("unset QLTS_SKIP_ROLLBACK_ASSET", dau)
    chi_go_lop2 = van[:dau] + van[cuoi:]

    goc = _dung_san_khau(
        tmp_path,
        deploy_sh=chi_go_lop2,
        env_them="QLTS_SKIP_ROLLBACK_ASSET=1\nQLTS_SKIP_ROLLBACK_ASSET_REASON=x\n",
    )
    ket, nhat_ky = _chay_deploy(goc)

    assert ket.returncode == 0, f"stdout:\n{ket.stdout[-2500:]}"
    assert _manifest_da_xuat_ban(goc), (
        "giá trị từ .env.production KHÔNG được có hiệu lực — lớp chụp-trước-source "
        "phải khiến deploy vẫn tạo tài sản bình thường"
    )


# =============================================================================
# Vòng 7b (N10) — KHOÁ VPS `flock`: một lượt deploy tại một thời điểm, fail-closed
# =============================================================================
# Khoá được lấy NGAY ĐẦU deploy.sh, trước mọi thay đổi. Mỗi ca dưới đây vi phạm
# ĐÚNG MỘT bất biến; "trước mọi thay đổi" đo bằng nhật ký lệnh docker (rỗng) và
# việc chưa in tới Step 1.
_MSG_KHOA_BAN = "một lượt deploy KHÁC đang giữ khoá"


def _giu_khoa(duong: Path):
    """Giữ khoá `flock` LOCK_EX trên tệp ở tiến trình test (tiến trình khác deploy.sh)."""
    import fcntl

    f = open(duong, "a")
    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def _khoa_ranh(duong: Path) -> bool:
    import fcntl

    with open(duong, "a") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return True


def _chua_dung_gi(goc: Path, ket, nk: str) -> list[str]:
    ra = (ket.stdout or "") + (ket.stderr or "")
    xau = []
    if nk:
        xau.append("deploy.sh VẪN gọi docker:\n" + nk[:600])
    if (goc / "lenh.log.goi").read_text(encoding="utf-8"):
        xau.append("nhật ký hành vi docker KHÔNG rỗng")
    if "Step 1/8" in ra:
        xau.append("đã chạy tới Step 1")
    return xau


@_bo_qua_neu_khong_posix
def test_v7b_khoa_dang_bi_giu_thi_dung_truoc_moi_thay_doi(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    f = _giu_khoa(goc / "deploy.lock")
    try:
        ket, nk = _chay_deploy(goc)
    finally:
        f.close()
    ra = (ket.stdout or "") + (ket.stderr or "")
    assert ket.returncode != 0, f"khoá đang bị giữ mà deploy thoát 0:\n{ra[-1500:]}"
    assert _chua_dung_gi(goc, ket, nk) == [], _chua_dung_gi(goc, ket, nk)
    assert _MSG_KHOA_BAN in ra, ra[-1500:]


@_bo_qua_neu_khong_posix
def test_v7b_khoa_ke_thua_tu_workflow_thi_chap_nhan(tmp_path: Path) -> None:
    # Đúng cách deploy.yml làm: mở fd 9 trên tệp khoá, `flock -n 9`, export FD, rồi gọi deploy.sh.
    goc = _dung_san_khau(tmp_path)
    khoa = goc / "deploy.lock"
    ket, _ = _chay_deploy(goc, _boc=f'exec 9>>"{khoa}" && flock -n 9 && export QLTS_KHOA_DEPLOY_FD=9')
    ra = (ket.stdout or "") + (ket.stderr or "")
    assert ket.returncode == 0, f"khoá kế thừa hợp lệ mà deploy đỏ:\n{ra[-2000:]}"
    assert "Khoá deploy: kế thừa từ workflow (fd 9" in ra


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca,boc,giu_tu_ngoai,thong_diep",
    [
        ("fd 9 trỏ tệp KHÁC", 'exec 9>>"{khac}" && flock -n 9 && export QLTS_KHOA_DEPLOY_FD=9', False,
         "fd 9 KHÔNG trỏ tới"),
        ("khai FD mà fd 9 không mở", "export QLTS_KHOA_DEPLOY_FD=9", False, "fd 9 KHÔNG trỏ tới"),
        ("FD khác 9", 'exec 8>>"{khoa}" && flock -n 8 && export QLTS_KHOA_DEPLOY_FD=8', False, "chỉ nhận 9"),
        # Tinh vi nhất: fd 9 trỏ ĐÚNG tệp nhưng KHÔNG mang khoá — tiến trình KHÁC đang giữ.
        ("fd 9 đúng tệp nhưng khoá ở tiến trình khác", 'exec 9>>"{khoa}" && export QLTS_KHOA_DEPLOY_FD=9', True,
         "KHÔNG giữ được khoá"),
    ],
)
def test_v7b_khoa_ke_thua_sai_thi_dung_truoc_moi_thay_doi(
    tmp_path: Path, ten_ca: str, boc: str, giu_tu_ngoai: bool, thong_diep: str
) -> None:
    goc = _dung_san_khau(tmp_path)
    khoa, khac = goc / "deploy.lock", goc / "khac.lock"
    f = _giu_khoa(khoa) if giu_tu_ngoai else None
    try:
        ket, nk = _chay_deploy(goc, _boc=boc.format(khoa=khoa, khac=khac))
    finally:
        if f is not None:
            f.close()
    ra = (ket.stdout or "") + (ket.stderr or "")
    assert ket.returncode != 0, f"{ten_ca}: deploy thoát 0:\n{ra[-1500:]}"
    assert _chua_dung_gi(goc, ket, nk) == [], f"{ten_ca}: {_chua_dung_gi(goc, ket, nk)}"
    assert thong_diep in ra, f"{ten_ca}:\n{ra[-1500:]}"


@_bo_qua_neu_khong_posix
def test_v7b_khoa_duoc_giu_suot_luot_ke_ca_trap_va_nha_khi_thoat(tmp_path: Path) -> None:
    import threading
    import time

    goc = _dung_san_khau(tmp_path)
    khoa = goc / "deploy.lock"
    kq: dict = {}
    # pg_dump hỏng SAU khi cửa ghi đã đóng ⇒ trap mở lại container cũ; đầu dò SNI của TRAP treo 6 s.
    luong = threading.Thread(target=lambda: kq.update(r=_chay_deploy(
        goc, STUB_PGDUMP_RC="1", STUB_DO_TREO="1", STUB_TREO_GIAY="6", QLTS_HAN_DO_SNI="30")))
    luong.start()
    het = time.time() + 120
    while not (goc / "lenh.log.treo").exists() and time.time() < het and luong.is_alive():
        time.sleep(0.2)
    assert (goc / "lenh.log.treo").exists(), "trap không tới đầu dò treo — ca không đo được khoá TRONG trap"
    giua_trap = _khoa_ranh(khoa)
    luong.join(timeout=200)
    assert not luong.is_alive()
    ket, _ = kq["r"]
    assert "trần thời gian của trap" in (ket.stdout or ""), "ca không chạy vào trap"
    assert giua_trap is False, "đang trong TRAP (mở lại container cũ) mà khoá deploy đã RẢNH — lượt khác chen được"
    assert _khoa_ranh(khoa) is True, "deploy.sh đã thoát mà khoá VẪN bị giữ"


# --- kiểm ngược: mỗi guard của khoá một đột biến riêng -----------------------
_NEO_KHOA_TAY = """    flock -n 9 \\
        || error "một lượt deploy KHÁC đang giữ khoá"""
_NEO_KHOA_EF = """    { [ -e /proc/self/fd/9 ] && [ /proc/self/fd/9 -ef "$_KHOA_DEPLOY" ]; } \\
        || error"""
_NEO_KHOA_GIU = """    flock -n 9 \\
        || error "khoá kế thừa: fd 9 trỏ đúng tệp nhưng KHÔNG giữ được khoá"""


def _ban_dot_bien_khoa(cu: str, moi: str) -> str:
    than = _DEPLOY.read_text(encoding="utf-8")
    assert than.count(cu) == 1, f"neo đột biến không khớp DUY NHẤT: {cu[:70]!r}"
    return than.replace(cu, moi, 1)


def _ban_khoa_doi_xuong_truoc_build() -> str:
    """Đột biến THỨ TỰ: cùng khối khoá, nhưng lấy muộn — ngay trước Step 4 (build)."""
    than = _DEPLOY.read_text(encoding="utf-8")
    dau = than.index("_KHOA_DEPLOY=\"${QLTS_KHOA_DEPLOY:-")
    cuoi = than.index("\nfi\n", dau) + len("\nfi\n")
    khoi = than[dau:cuoi]
    moc = 'log "Step 4/8: Building Docker images..."\n'
    assert than.count(moc) == 1
    than = than[:dau] + than[cuoi:]
    return than.replace(moc, khoi + moc, 1)


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ten_ca",
    [
        "đường tay: bỏ `|| error` (khoá bận vẫn chạy)",
        "kế thừa: bỏ phép fd 9 trỏ ĐÚNG tệp",
        "kế thừa: bỏ phép fd 9 GIỮ khoá",
        "thứ tự: lấy khoá muộn (trước build)",
    ],
)
def test_kiem_nguoc_v7b_go_tung_guard_khoa(tmp_path: Path, ten_ca: str) -> None:
    if ten_ca.startswith("đường tay"):
        # Giữ nguyên chuỗi thông báo (dấu nháy cân) — chỉ `error` thành `:`.
        dot = _ban_dot_bien_khoa(_NEO_KHOA_TAY, '    flock -n 9 \\\n        || : "một lượt deploy KHÁC đang giữ khoá')
    elif "trỏ ĐÚNG" in ten_ca:
        dot = _ban_dot_bien_khoa(_NEO_KHOA_EF, "    : \\\n        || error")
    elif "GIỮ khoá" in ten_ca:
        dot = _ban_dot_bien_khoa(_NEO_KHOA_GIU, '    : \\\n        || error "khoá kế thừa: fd 9 trỏ đúng tệp nhưng KHÔNG giữ được khoá')
    else:
        dot = _ban_khoa_doi_xuong_truoc_build()
    goc = _dung_san_khau(tmp_path, deploy_sh=dot)
    khoa, khac = goc / "deploy.lock", goc / "khac.lock"
    if "trỏ ĐÚNG" in ten_ca:
        ket, nk = _chay_deploy(goc, _boc=f'exec 9>>"{khac}" && flock -n 9 && export QLTS_KHOA_DEPLOY_FD=9')
    elif "GIỮ khoá" in ten_ca:
        f = _giu_khoa(khoa)
        try:
            ket, nk = _chay_deploy(goc, _boc=f'exec 9>>"{khoa}" && export QLTS_KHOA_DEPLOY_FD=9')
        finally:
            f.close()
    else:
        f = _giu_khoa(khoa)
        try:
            ket, nk = _chay_deploy(goc)
        finally:
            f.close()
    assert _chua_dung_gi(goc, ket, nk) != [], (
        f"{ten_ca}: đột biến mà deploy.sh VẪN dừng trước mọi thay đổi ⇒ ca khoá không canh guard này")


# =============================================================================
# Lượt L1b — B21: G2 trong `deploy.sh` (kế hoạch bản 3 §4 B21, Codex SỬA 3, 6) + vị trí G3
# =============================================================================
# Chạy ĐÚNG đoạn trích giữa hai mốc `# ==== G2-BAT-DAU ====` / `# ==== G2-KET-THUC ====` của
# `scripts/deploy.sh` THẬT, với `docker` GIẢ trong PATH tạm và `scripts/nav_contract_gate.py` THẬT.
_MOC_G2 = ("# ==== G2-BAT-DAU ====", "# ==== G2-KET-THUC ====")
_MOC_G3 = ("# ==== G3-BAT-DAU ====", "# ==== G3-KET-THUC ====")

_DOCKER_GIA_G2 = r"""#!/usr/bin/env bash
echo "docker $*" >> "$G2_LOG"
case "$*" in
    *" ps -q backend"*) [ -n "${G2_PS:-}" ] && echo "$G2_PS"; exit 0 ;;
    *" exec -T backend python -m app.scripts.kiem_hop_dong_menu "*)
        if [ "${G2_EXEC_RC:-0}" != "0" ]; then
            echo "ModuleNotFoundError: No module named 'app.scripts.kiem_hop_dong_menu'" >&2
            exit "$G2_EXEC_RC"
        fi
        # Codex L1b lượt 1 K4: `exec` trả 0 mà KHÔNG in gì (công cụ bị thay / đầu ra bị nuốt).
        [ "${G2_EXEC_RONG:-}" = "1" ] && exit 0
        echo "KET_QUA=DAT"; exit 0 ;;
    *" run --rm --no-deps --entrypoint python backend -m app.scripts.kiem_hop_dong_menu "*)
        echo "KET_QUA=DAT"; exit 0 ;;
esac
echo "docker GIẢ: lệnh lạ: $*" >&2
exit 99
"""


def _doan_giua(moc: tuple[str, str]) -> tuple[str, int, int]:
    dong = _DEPLOY.read_text(encoding="utf-8").split("\n")
    dau = [i for i, d in enumerate(dong) if d == moc[0]]
    cuoi = [i for i, d in enumerate(dong) if d == moc[1]]
    assert len(dau) == 1 and len(cuoi) == 1 and dau[0] < cuoi[0], (moc, dau, cuoi)
    return "\n".join(dong[dau[0] + 1:cuoi[0]]) + "\n", dau[0], cuoi[0]


def _chay_g2(tmp_path: Path, hop_dong: str | None, **env_them: str):
    du_an = tmp_path / "du_an"
    (du_an / "frontend").mkdir(parents=True)
    if hop_dong is not None:
        (du_an / "frontend" / "nav-contract.json").write_text(hop_dong, encoding="utf-8", newline="\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(_DOCKER_GIA_G2, encoding="utf-8", newline="\n")
    (bin_ / "docker").chmod(0o755)
    nhat_ky = tmp_path / "docker.log"
    nhat_ky.write_text("", encoding="utf-8")
    kich_ban = tmp_path / "g2.sh"
    kich_ban.write_text(
        "set -euo pipefail\n"
        'log() { echo "[LOG] $*"; }\n'
        'warn() { echo "[WARN] $*" >&2; }\n'
        'error() { echo "[ERROR] $*" >&2; exit 1; }\n'
        + _doan_giua(_MOC_G2)[0]
        + 'echo "G2_XONG N=$_G2_N"\n',
        encoding="utf-8",
        newline="\n",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("G2_", "QLTS_G2_", "_G2_"))}
    env.update(
        PATH=f"{bin_}:{os.environ.get('PATH', '')}",
        G2_LOG=str(nhat_ky),
        SCRIPT_DIR=str(_DEPLOY.parent),
        PROJECT_DIR=str(du_an),
        _G2_CO_GIATRI=env_them.pop("_G2_CO_GIATRI", ""),
        **env_them,
    )
    p = subprocess.run(["bash", str(kich_ban)], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    return p, nhat_ky.read_text(encoding="utf-8")


def _exec_cong_cu(nk: str) -> list:
    return [d for d in nk.splitlines() if " exec " in d and "kiem_hop_dong_menu" in d]


@_bo_qua_neu_khong_posix
def test_b21_i_hop_dong_0_bo_qua_khong_exec(tmp_path: Path) -> None:
    p, nk = _chay_g2(tmp_path, '{"required_nav_contract": 0}\n', G2_PS="cid-be")
    assert p.returncode == 0, p.stderr
    assert "BỎ QUA" in p.stdout and "G2_XONG N=0" in p.stdout
    assert _exec_cong_cu(nk) == [] and nk == "", nk


@_bo_qua_neu_khong_posix
def test_b21_ii_hop_dong_2_cong_cu_dat_thi_di_tiep(tmp_path: Path) -> None:
    p, nk = _chay_g2(tmp_path, '{"required_nav_contract": 2}\n', G2_PS="cid-be")
    assert p.returncode == 0, p.stderr
    assert "G2_XONG N=2" in p.stdout
    assert len(_exec_cong_cu(nk)) == 1 and "--toi-thieu 2" in _exec_cong_cu(nk)[0], nk


@_bo_qua_neu_khong_posix
def test_b21_iii_cong_cu_thieu_hoac_do_thi_dung(tmp_path: Path) -> None:
    p, nk = _chay_g2(tmp_path, '{"required_nav_contract": 2}\n', G2_PS="cid-be", G2_EXEC_RC="1")
    assert p.returncode != 0 and "G2 ĐỎ" in p.stderr, (p.stdout, p.stderr)
    assert "G2_XONG" not in p.stdout
    assert len(_exec_cong_cu(nk)) == 1


@_bo_qua_neu_khong_posix
def test_b21_iii_b_exec_tra_0_ma_stdout_rong_thi_dung(tmp_path: Path) -> None:
    """Codex L1b lượt 1 K3/K4: `exec` trả 0 nhưng KHÔNG có dòng KET_QUA=DAT (stdout rỗng) ⇒ G2 ĐỎ — rc 0 chưa đủ."""
    p, nk = _chay_g2(tmp_path, '{"required_nav_contract": 2}\n', G2_PS="cid-be", G2_EXEC_RONG="1")
    assert len(_exec_cong_cu(nk)) == 1, nk  # công cụ CÓ được gọi (rc 0) — đỏ phải đến từ phép đọc đầu ra
    assert p.returncode != 0 and "thiếu dòng KET_QUA=DAT" in p.stderr, (p.stdout, p.stderr)
    assert "G2_XONG" not in p.stdout


# Codex L1b lượt 1 K3 (G2): các biến CHỤP trước `source .env.production` không được để tệp ấy ghi đè. Một ca / tên (sân
# khấu THẬT: tệp env khai lại tên biến chụp) — chặn bằng `readonly` ⇒ `source` dừng với "readonly variable".
_BIEN_CHUP = [
    ("_G2_CO_GIATRI", "_G2_CO_GIATRI=true"),
    ("_RA_SKIP_CO", "_RA_SKIP_CO=1"),
    ("_RA_SKIP_GIATRI", "_RA_SKIP_GIATRI=1"),
    ("_RA_REASON_CO", "_RA_REASON_CO=1"),
    ("_RA_REASON_GIATRI", "_RA_REASON_GIATRI=x"),
    ("_DT_CO", "_DT_CO=1"),
    ("_DT_CO_GIATRI", "_DT_CO_GIATRI=1"),
    ("_DT_TU", "_DT_TU=1"),
    ("_DT_TU_GIATRI", "_DT_TU_GIATRI=x"),
    ("_PH_DS", "_PH_DS="),
    ("_PH_CHUP", "_PH_CHUP[QLTS_PHIEN_GIAY]=99999"),
]


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("ten,dong", _BIEN_CHUP, ids=[b[0] for b in _BIEN_CHUP])
def test_g2_bien_chup_bi_env_production_ghi_de_thi_dung(tmp_path: Path, ten: str, dong: str) -> None:
    goc = _dung_san_khau(tmp_path, env_them=dong + "\n")
    ket, nk = _chay_deploy(goc)
    ra = (ket.stdout or "") + (ket.stderr or "")
    assert ket.returncode != 0, f"{ten}: .env.production ghi đè biến chụp mà deploy thoát 0:\n{ra[-1500:]}"
    assert f"{ten}: readonly variable" in ra, f"{ten}: dừng SAI lý do (không phải khoá chỉ-đọc):\n{ra[-1500:]}"
    # `source .env.production` nằm SAU Step 1 (Step 1 chỉ `command -v` + đọc tệp) ⇒ "chưa chạm gì" = không một lời gọi
    # docker nào, không tới Step 2.
    assert nk == "" and (goc / "lenh.log.goi").read_text(encoding="utf-8") == "", nk[:600]
    assert "Step 2/8" not in ra, ra[-1500:]


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("co,dat", [("", False), ("false", False), ("1", False), ("true", True)],
                         ids=["vang", "false", "so-1", "true"])
def test_b21_iv_khong_container_backend(tmp_path: Path, co: str, dat: bool) -> None:
    p, nk = _chay_g2(tmp_path, '{"required_nav_contract": 2}\n', _G2_CO_GIATRI=co)
    assert (p.returncode == 0) is dat, (p.stdout, p.stderr)
    assert _exec_cong_cu(nk) == []
    if dat:
        assert "QLTS_G2_TRIEN_KHAI_NGUOI_ENABLED=true" in p.stderr  # cảnh báo IN RA, không im lặng


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "hop_dong",
    [None, "", "khong phai json", '{"required_nav_contract": true}', '{"required_nav_contract": "2"}',
     '{"required_nav_contract": -1}', '{"required_nav_contract": 0, "x": 1}', "[0]"],
    ids=["vang", "rong", "hong", "true", "chuoi", "am", "hai-khoa", "mang"],
)
def test_b21_v_tep_vang_hoac_hong_thi_dung(tmp_path: Path, hop_dong) -> None:
    p, nk = _chay_g2(tmp_path, hop_dong, G2_PS="cid-be")
    assert p.returncode != 0 and "[G2]" in p.stderr, (p.stdout, p.stderr)
    assert nk == ""


def test_b21_vi_g2_sau_git_pull_truoc_step3_g3_sau_8b_truoc_8c() -> None:
    dong = _DEPLOY.read_text(encoding="utf-8").split("\n")
    _, g2_dau, g2_cuoi = _doan_giua(_MOC_G2)
    _, g3_dau, g3_cuoi = _doan_giua(_MOC_G3)
    pull = [i for i, d in enumerate(dong) if d.strip() == "git pull origin main"]
    step3 = [i for i, d in enumerate(dong) if d.startswith("# Step 3:")]
    step8c = [i for i, d in enumerate(dong) if d.startswith("# Step 8c:")]
    assert len(pull) == 1 and len(step3) == 1 and len(step8c) == 1, (pull, step3, step8c)
    assert pull[0] < g2_dau < g2_cuoi < step3[0], (pull, g2_dau, step3)
    # G3: SAU khối "đi tiếp" của Step 8b (hậu kiểm SNI) và TRƯỚC ghi marker Step 8c.
    hau_kiem_8b = max(i for i, d in enumerate(dong[:g3_dau]) if "Step 8b" in d)
    assert hau_kiem_8b < g3_dau < g3_cuoi < step8c[0], (hau_kiem_8b, g3_dau, step8c)
    than_g3 = "\n".join(dong[g3_dau:g3_cuoi])
    assert " exec " not in than_g3, "G3 KHÔNG được `exec` sau migration (luật R1) — dùng `run --rm`"
    assert "run --rm --no-deps --entrypoint python backend -m app.scripts.kiem_hop_dong_menu" in than_g3
    assert '--resolve "$DOMAIN:443:127.0.0.1"' in than_g3 and "Host:" not in than_g3


_CURL_GIA_G3 = r"""#!/usr/bin/env bash
echo "curl $*" >> "$G2_LOG"
printf '%s' "${G3_CURL_MA:-401}"
exit "${G3_CURL_RC:-0}"
"""


def _chay_g3(tmp_path: Path, **env_them: str):
    """Chạy ĐÚNG đoạn G3 của `deploy.sh` THẬT (docker + curl GIẢ). Hai hằng hạn G3 lấy từ chính `deploy.sh`."""
    import re

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for ten, noi_dung in (("docker", _DOCKER_GIA_G2), ("curl", _CURL_GIA_G3)):
        (bin_ / ten).write_text(noi_dung, encoding="utf-8", newline="\n")
        (bin_ / ten).chmod(0o755)
    nhat_ky = tmp_path / "docker.log"
    nhat_ky.write_text("", encoding="utf-8")
    han = [d for d in _DEPLOY.read_text(encoding="utf-8").split("\n") if re.match(r"^_G3_HAN_(CONG_CU|CURL)=\d+\b", d)]
    assert len(han) == 2, han
    kich_ban = tmp_path / "g3.sh"
    kich_ban.write_text(
        "set -euo pipefail\n"
        'log() { echo "[LOG] $*"; }\n'
        'warn() { echo "[WARN] $*" >&2; }\n'
        'error() { echo "[ERROR] $*" >&2; exit 1; }\n'
        + "\n".join(han) + "\n"
        + _doan_giua(_MOC_G3)[0]
        + 'echo "G3_XONG"\n',
        encoding="utf-8",
        newline="\n",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("G2_", "G3_", "QLTS_G2_", "_G2_", "_G3_"))}
    env.update(PATH=f"{bin_}:{os.environ.get('PATH', '')}", G2_LOG=str(nhat_ky), DOMAIN="qlts.vi-du.invalid",
               _G2_N="0", _RA_TAG="pre-thu", **env_them)
    p = subprocess.run(["bash", str(kich_ban)], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    return p, nhat_ky.read_text(encoding="utf-8")


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("curl_rc,dat", [("0", True), ("28", False), ("56", False)],
                         ids=["neo-rc0-401", "rc28-het-gio-sau-401", "rc56-dut-khi-doc-than"])
def test_b21_g3_nhan_401_ma_curl_loi_thi_dung(tmp_path: Path, curl_rc: str, dat: bool) -> None:
    """Codex L1b lượt 1 K3 CHẶN: G3 đạt ⇔ rc của curl = 0 VÀ mã HTTP = 401. Đã nhận header 401 rồi hết giờ / đứt kết nối
    khi đọc thân (rc 28 / 56) ⇒ ĐỎ, kể cả khi `%{http_code}` in đúng 401. Ô rc 0 là neo (đoạn trích chạy được tới cuối)."""
    p, nk = _chay_g3(tmp_path, G3_CURL_MA="401", G3_CURL_RC=curl_rc)
    assert [d for d in nk.splitlines() if d.startswith("curl ")], nk  # phép đo SNI có chạy
    assert (p.returncode == 0) is dat, (p.stdout, p.stderr)
    assert ("G3_XONG" in p.stdout) is dat
    if not dat:
        assert "rc=%s" % curl_rc in p.stderr and "G3 ĐỎ" in p.stderr, p.stderr


# =============================================================================
# Lượt L3a — K-L3a-8b / 8c / 8d / 8e: khối CẢNH BÁO menu từng vai sau `_dcg_pha xong`
# =============================================================================
# Kế hoạch L3 bản 5 (C11, B4-1, B4-2, B5-1, B5-2) + bản 6 (T1, T2). Khối KHÔNG phải cổng: không bao giờ làm deploy đỏ, luôn
# in đúng một dòng `CANH_BAO_MENU=…`. 8b khoá tĩnh; 8c / 8d chạy THẬT đoạn giữa hai mốc (docker giả + `_ph_con_lai` giả, hằng
# hạn lấy TỪ deploy.sh); 8e chạy cả deploy sân khấu.
_MOC_CBM = ("# ==== CANH-BAO-MENU-BAT-DAU ====", "# ==== CANH-BAO-MENU-KET-THUC ====")
_CONG_CU_CBM = _GOC / "Backend_FastAPI" / "app" / "scripts" / "canh_bao_menu_tung_vai.py"
_HANG_CBM = re.compile(r"^_CBM_HAN_(CONG_CU|DON)=(\d+)$")
#: Hai hằng hạn khai ở ĐẦU deploy.sh — tên DUY NHẤT được viết trần (không `${X:-}`) trong thân khối.
_TEN_HANG_CBM = {"_CBM_HAN_CONG_CU", "_CBM_HAN_DON"}

_DOCKER_GIA_CBM = r"""#!/usr/bin/env bash
echo "docker $*" >> "$CBM_LOG"
case "$*" in
    *" run --rm --no-deps --name dcg-canh-bao-menu-"*" --entrypoint python backend -m app.scripts.canh_bao_menu_tung_vai")
        case "${CBM_RA:-khong}" in
            khong) printf 'CANH_BAO_MENU=KHONG\n' ;;
            co)    printf 'VAI=officer THUA=/reopen-requests\nVAI=user BO_QUA=khong_co_nguoi\nCANH_BAO_MENU=CO\n' ;;
            kkd)   printf 'CANH_BAO_MENU=KHONG_KIEM_DUOC\n' ;;
            rong)  : ;;
        esac
        exit "${CBM_RC:-0}" ;;
    "rm -f dcg-canh-bao-menu-"*) exit 0 ;;
esac
echo "docker GIẢ: lệnh lạ: $*" >&2
exit 99
"""


def _hang_cbm() -> list[str]:
    han = [d for d in _DEPLOY.read_text(encoding="utf-8").split("\n") if _HANG_CBM.match(d)]
    assert sorted(_HANG_CBM.match(d).group(1) for d in han) == ["CONG_CU", "DON"], han
    return han


def _chay_cbm(tmp_path: Path, bo_hang: bool = False, **env_them: str):
    """Chạy ĐÚNG đoạn CANH-BAO-MENU của `deploy.sh` THẬT (docker GIẢ, `_ph_con_lai` GIẢ đọc `CBM_CON_LAI`). ``bo_hang``: KHÔNG
    khai hai hằng hạn (ca 8d-7 — biến chưa đặt trong thân)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(_DOCKER_GIA_CBM, encoding="utf-8", newline="\n")
    (bin_ / "docker").chmod(0o755)
    nhat_ky = tmp_path / "docker.log"
    nhat_ky.write_text("", encoding="utf-8")
    kich_ban = tmp_path / "cbm.sh"
    kich_ban.write_text(
        "set -euo pipefail\n"
        'log() { echo "[LOG] $*"; }\n'
        'warn() { echo "[WARN] $*"; }\n'
        'error() { echo "[ERROR] $*"; exit 1; }\n'
        "_ph_con_lai() { printf '%s\\n' \"${CBM_CON_LAI:-999999}\"; }\n"
        + ("" if bo_hang else "\n".join(_hang_cbm()) + "\n")
        + "TIMESTAMP=20261209_120000\n"
        + _doan_giua(_MOC_CBM)[0]
        + 'echo "CBM_XONG"\n',
        encoding="utf-8",
        newline="\n",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CBM_", "_CBM_", "STUB_CANH_BAO"))}
    env.update(PATH=f"{bin_}:{os.environ.get('PATH', '')}", CBM_LOG=str(nhat_ky), **env_them)
    p = subprocess.run(["bash", str(kich_ban)], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    return p, nhat_ky.read_text(encoding="utf-8")


def _ket_luan_cbm(stdout: str) -> list[str]:
    return [d for d in stdout.splitlines() if d.startswith("CANH_BAO_MENU=")]


def _goi_cong_cu_cbm(nk: str) -> list[str]:
    return [d for d in nk.splitlines() if "-m app.scripts.canh_bao_menu_tung_vai" in d]


def _logic_cbm() -> list[str]:
    """Thân khối thành LỆNH LOGIC: nối dòng kết thúc bằng ``\\`` (bẫy §3 — quét theo dòng mù lệnh gấp)."""
    than = _doan_giua(_MOC_CBM)[0].replace("\\\n", " ")
    return [d for d in than.split("\n") if d.strip() and not d.lstrip().startswith("#")]


# ── K-L3a-8b — khoá tĩnh (mỗi ca một điều) ─────────────────────────────────────────────────────────────────────────────
def test_k_l3a_8b_dung_mot_khoi_sau_pha_xong_truoc_done_ngoai_g2_g3() -> None:
    dong = _DEPLOY.read_text(encoding="utf-8").split("\n")
    _, dau, cuoi = _doan_giua(_MOC_CBM)
    xong = [i for i, d in enumerate(dong) if d == "_dcg_pha xong"]
    done = [i for i, d in enumerate(dong) if d == "# Done"]
    assert len(xong) == 1 and len(done) == 1, (xong, done)
    _, _, g3_cuoi = _doan_giua(_MOC_G3)
    assert g3_cuoi < xong[0] < dau < cuoi < done[0], (g3_cuoi, xong, dau, cuoi, done)


def test_k_l3a_8b_khong_error_exit_ngan_sach_phien_hay_don_oneoff_chung() -> None:
    cam = re.compile(r"(^|[\s;&|({])(error|exit|_ph_can|_ph_cong|_dcg_don_oneoff)(?=$|[\s;)])")
    sai = [d.strip() for d in _logic_cbm() if cam.search(d)]
    assert sai == [], sai


def test_k_l3a_8b_dung_mot_subshell_hoac_warn_in_khong_kiem_duoc() -> None:
    dong = _logic_cbm()
    mo = [d for d in dong if d.strip() == "("]
    dong_ = [d for d in dong if re.match(r"^\)\s*\|\|\s*warn\s", d)]
    assert len(mo) == 1 and len(dong_) == 1, (mo, dong_)
    assert "CANH_BAO_MENU=KHONG_KIEM_DUOC" in dong_[0], dong_[0]
    # Không câu nào khác ở mức đỉnh của khối ngoài `log` mở đầu + subshell (mọi thứ khác nằm TRONG subshell).
    dinh = [d for d in dong if not d.startswith((" ", "\t"))]
    assert [d.split()[0] for d in dinh] == ["log", "(", ")"], dinh


def test_k_l3a_8b_moi_phep_gan_lenh_con_deu_duoc_che() -> None:
    """Phép gán ``X=$(…)`` không che: dưới ``( … ) ||`` không làm khối chết (bản 6 T1) nhưng mất mã thoát — khoá tĩnh bắt."""
    gan = [d.strip() for d in _logic_cbm() if re.search(r"\b\w+=\$\((?!\()", d)]
    assert gan, "phép đo không hợp lệ: không thấy phép gán lệnh con nào"
    khong_che = [d for d in gan if not re.search(r"\)\s*\|\|\s*\S", d)]
    assert khong_che == [], khong_che


def test_k_l3a_8b_bien_chay_luc_do_viet_dang_mac_dinh() -> None:
    """Trong thân: biến viết ``${X:-…}``; chỉ ``$?``, ``$$`` và hai hằng hạn khai ở đầu tệp được viết trần."""
    than = "\n".join(_logic_cbm())
    tran = set(re.findall(r"\$([A-Za-z_]\w*)", than)) | set(re.findall(r"\$\{([A-Za-z_]\w*)\}", than))
    so_hoc = set()
    for m in re.finditer(r"\$\(\((.*?)\)\)", than):
        so_hoc |= set(re.findall(r"[A-Za-z_]\w*", m.group(1)))
    assert (tran | so_hoc) - _TEN_HANG_CBM == set(), sorted((tran | so_hoc) - _TEN_HANG_CBM)
    assert _TEN_HANG_CBM <= (tran | so_hoc), "phép đo không hợp lệ: thân không dùng hằng hạn nào"
    _hang_cbm()


def test_k_l3a_8b_cong_cu_run_rm_ten_rieng_khong_exec() -> None:
    dong = _logic_cbm()
    goi = [d for d in dong if "-m app.scripts.canh_bao_menu_tung_vai" in d]
    assert len(goi) == 1, goi
    assert "run --rm --no-deps --name \"${_cbm_ten:-}\" --entrypoint python backend -m app.scripts.canh_bao_menu_tung_vai" in goi[0]
    assert "-f docker-compose.yml" in goi[0] and "--env-file .env.production" in goi[0]
    assert re.search(r'timeout -k 5 "\$_CBM_HAN_CONG_CU" docker compose ', goi[0]), goi[0]
    assert not [d for d in dong if " exec " in d], "khối cảnh báo KHÔNG `exec` sau migration (luật R1)"
    ten = [d for d in dong if re.match(r'^\s*_cbm_ten="dcg-canh-bao-menu-\$\{TIMESTAMP:-0\}-\$\$"$', d)]
    assert len(ten) == 1, "tên one-off riêng dcg-canh-bao-menu-<TIMESTAMP>-<PID> trong biến RIÊNG"
    rm = [d for d in dong if "docker rm" in d]
    assert len(rm) == 1 and 'docker rm -f "${_cbm_ten:-}"' in rm[0] and "timeout -k 2 \"$_CBM_HAN_DON\"" in rm[0], rm


def test_k_l3a_8b_han_trong_cong_cu_ngan_hon_han_ngoai() -> None:
    """Bản 6 T2: công cụ tự hạn tổng (``signal.alarm``) + hạn CSDL, NGẮN hơn ``timeout`` ngoài của khối."""
    import ast

    han_ngoai = {_HANG_CBM.match(d).group(1): int(_HANG_CBM.match(d).group(2)) for d in _hang_cbm()}
    nguon = _CONG_CU_CBM.read_text(encoding="utf-8")
    hang = {
        n.targets[0].id: n.value.value
        for n in ast.parse(nguon).body
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
        and isinstance(n.value, ast.Constant) and isinstance(n.value.value, int)
    }
    assert hang["TOTAL_DEADLINE_SECONDS"] < han_ngoai["CONG_CU"], (hang, han_ngoai)
    assert max(hang["LOCK_TIMEOUT_MS"], hang["STATEMENT_TIMEOUT_MS"]) < hang["TOTAL_DEADLINE_SECONDS"] * 1000, hang
    assert "signal.alarm(TOTAL_DEADLINE_SECONDS)" in nguon
    for cau in ("SET LOCAL lock_timeout", "SET LOCAL statement_timeout", "SET LOCAL idle_in_transaction_session_timeout"):
        assert cau in nguon, cau


# ── K-L3a-8c / 8d — chạy THẬT đoạn khối ────────────────────────────────────────────────────────────────────────────────
@_bo_qua_neu_khong_posix
def test_k_l3a_8d_neo_cong_cu_sach_thi_khong_va_khong_canh_bao(tmp_path: Path) -> None:
    p, nk = _chay_cbm(tmp_path, CBM_RA="khong", CBM_RC="0")
    assert p.returncode == 0 and "CBM_XONG" in p.stdout, (p.stdout, p.stderr)
    assert _ket_luan_cbm(p.stdout) == ["CANH_BAO_MENU=KHONG"], p.stdout
    assert "[WARN]" not in p.stdout and len(_goi_cong_cu_cbm(nk)) == 1, (p.stdout, nk)


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize(
    "ra,rc,ket_luan",
    [("rong", "1", "KHONG_KIEM_DUOC"), ("rong", "124", "KHONG_KIEM_DUOC"), ("co", "0", "CO"),
     ("rong", "0", "KHONG_KIEM_DUOC"), ("kkd", "0", "KHONG_KIEM_DUOC")],
    ids=["tra-1", "tra-124", "in-co", "in-rong", "in-khong-kiem-duoc"],
)
def test_k_l3a_8d_moi_nhanh_cong_cu_khoi_thoat_0_va_dung_mot_ket_luan(tmp_path: Path, ra: str, rc: str, ket_luan: str) -> None:
    p, nk = _chay_cbm(tmp_path, CBM_RA=ra, CBM_RC=rc)
    assert p.returncode == 0 and "CBM_XONG" in p.stdout, (p.stdout, p.stderr)
    assert _ket_luan_cbm(p.stdout) == ["CANH_BAO_MENU=%s" % ket_luan], p.stdout
    assert len(_goi_cong_cu_cbm(nk)) == 1, nk


@_bo_qua_neu_khong_posix
def test_k_l3a_8c_nhanh_co_in_canh_bao_qua_warn_va_dong_vai(tmp_path: Path) -> None:
    p, _ = _chay_cbm(tmp_path, CBM_RA="co", CBM_RC="0")
    assert [d for d in p.stdout.splitlines() if d.startswith("[WARN] [CANH-BAO-MENU]")], p.stdout
    assert "VAI=officer THUA=/reopen-requests" in p.stdout.splitlines()
    assert "VAI=user BO_QUA=khong_co_nguoi" in p.stdout.splitlines()


@_bo_qua_neu_khong_posix
def test_k_l3a_8c_cong_cu_loi_khong_im_lang_nhu_sach(tmp_path: Path) -> None:
    p, _ = _chay_cbm(tmp_path, CBM_RA="rong", CBM_RC="1")
    assert "CANH_BAO_MENU=KHONG" not in p.stdout.splitlines(), p.stdout
    assert [d for d in p.stdout.splitlines() if d.startswith("[WARN] [CANH-BAO-MENU]")], p.stdout


@_bo_qua_neu_khong_posix
def test_k_l3a_8d_thieu_gio_phien_thi_khong_chay_cong_cu(tmp_path: Path) -> None:
    p, nk = _chay_cbm(tmp_path, CBM_RA="khong", CBM_RC="0", CBM_CON_LAI="30")
    assert p.returncode == 0 and "CBM_XONG" in p.stdout, (p.stdout, p.stderr)
    assert _ket_luan_cbm(p.stdout) == ["CANH_BAO_MENU=KHONG_KIEM_DUOC"], p.stdout
    assert _goi_cong_cu_cbm(nk) == [], "thiếu giờ phiên mà vẫn chạy công cụ"


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("rc", ["1", "124"], ids=["in-khong-roi-tra-1", "in-khong-roi-tra-124"])
def test_k_l3a_8d_6_in_khong_roi_tra_khac_0_thi_khong_kiem_duoc(tmp_path: Path, rc: str) -> None:
    """Bản 6 T1: công cụ in ``CANH_BAO_MENU=KHONG`` RỒI trả ≠ 0 ⇒ ``KHONG_KIEM_DUOC`` (thân tự kiểm mã thoát)."""
    p, nk = _chay_cbm(tmp_path, CBM_RA="khong", CBM_RC=rc)
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert _ket_luan_cbm(p.stdout) == ["CANH_BAO_MENU=KHONG_KIEM_DUOC"], p.stdout
    assert len(_goi_cong_cu_cbm(nk)) == 1, nk


@_bo_qua_neu_khong_posix
def test_k_l3a_8d_7_bien_chua_dat_trong_than_khoi_van_thoat_0(tmp_path: Path) -> None:
    """Bản 6 T1: hai hằng hạn CHƯA khai ⇒ ``set -u`` giết thân — chỉ SUBSHELL chết, nhánh ``warn`` in ``KHONG_KIEM_DUOC``,
    phần sau khối vẫn chạy (thay ``( … )`` bằng ``{ …; }`` ⇒ cả kịch bản chết ⇒ ca đỏ)."""
    p, nk = _chay_cbm(tmp_path, bo_hang=True, CBM_RA="khong", CBM_RC="0")
    assert p.returncode == 0 and "CBM_XONG" in p.stdout, (p.returncode, p.stdout, p.stderr)
    assert "CANH_BAO_MENU=KHONG_KIEM_DUOC" in p.stdout, p.stdout
    assert "CANH_BAO_MENU=KHONG" not in p.stdout.splitlines()
    assert _goi_cong_cu_cbm(nk) == [], nk


def _ten_run_cbm(nk: str) -> str:
    goi = _goi_cong_cu_cbm(nk)
    assert len(goi) == 1, nk
    m = re.search(r" --name (dcg-canh-bao-menu-\S+) ", goi[0])
    assert m, goi[0]
    return m.group(1)


@_bo_qua_neu_khong_posix
@pytest.mark.parametrize("rc", ["124", "137"], ids=["het-gio-124-term", "het-gio-137-kill"])
def test_k_l3a_8d_8_het_gio_thi_dung_mot_rm_f_dung_ten(tmp_path: Path, rc: str) -> None:
    """Hết giờ = ``timeout`` trả 124 (TERM) HOẶC 137 (SIGKILL sau ``-k``) — CẢ HAI phải dọn đúng một ``docker rm -f`` theo tên
    riêng (Codex rà L3a, K4 SỬA, 09-12): chỉ thử 124 thì bỏ nhánh ``|137`` khỏi ``deploy.sh`` vẫn xanh."""
    p, nk = _chay_cbm(tmp_path, CBM_RA="rong", CBM_RC=rc)
    assert p.returncode == 0, (p.stdout, p.stderr)
    ten = _ten_run_cbm(nk)
    assert ten.startswith("dcg-canh-bao-menu-20261209_120000-"), ten
    assert [d for d in nk.splitlines() if d.startswith("docker rm")] == ["docker rm -f %s" % ten], nk


@_bo_qua_neu_khong_posix
def test_k_l3a_8d_8_doi_chung_khong_het_gio_thi_khong_don(tmp_path: Path) -> None:
    p, nk = _chay_cbm(tmp_path, CBM_RA="rong", CBM_RC="1")
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert [d for d in nk.splitlines() if d.startswith("docker rm")] == [], nk


# ── K-L3a-8e — cả deploy sân khấu: công cụ lỗi ⇒ deploy VẪN thoát 0, marker đã ghi ───────────────────────────────────────
@_bo_qua_neu_khong_posix
def test_k_l3a_8e_cong_cu_canh_bao_loi_deploy_van_xanh_marker_da_ghi(tmp_path: Path) -> None:
    goc = _dung_san_khau(tmp_path)
    ket, nhat_ky = _chay_deploy(goc, STUB_CANH_BAO_MENU="loi")
    assert ket.returncode == 0, f"stdout:\n{ket.stdout[-3000:]}\nstderr:\n{ket.stderr[-3000:]}"
    assert [d for d in nhat_ky.splitlines() if "-m app.scripts.canh_bao_menu_tung_vai" in d], "không gọi công cụ cảnh báo"
    marker = (goc / "ops" / "last-deploy.marker").read_text(encoding="utf-8")
    assert f"# deployed-sha\t{_SHA_MOI}" in marker, marker
    assert "CANH_BAO_MENU=KHONG_KIEM_DUOC" in ket.stdout.splitlines(), ket.stdout[-3000:]
