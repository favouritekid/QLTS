"""LT1–LT6 (gói D, lượt D1 — kế hoạch bản 3.1 §4 D1.7) — công cụ L1 / L2 của runbook LÙI D1.

``scripts/reset-gen-lui-d1.lua`` đổi một khoá ``reset_gen:{uid}`` giữ thế hệ CHỮ thành dấu SỐ của R92, GIỮ hạn;
``scripts/reset-gen-lui-d1.sh`` chạy nó trên máy chủ (``docker exec`` vào container redis). Bước L2 GHI REDIS PRODUCTION
nên công cụ phải có ca kiểm (CLAUDE.md toàn cục §8):

- LT1–LT3 chạy ĐÚNG tệp ``.lua`` (một nguồn — script bash nạp chính tệp này) trên fakeredis + lupa (M7).
- LT4–LT6 chạy ĐÚNG tệp ``.sh`` bằng ``bash`` với ``docker`` và ``hostname`` GIẢ trên ``PATH`` (ghi lại đối số vào
  tệp tạm) — không chạm Docker thật, không chạm Redis thật.

Mỗi ca một bất biến. Thiếu ``bash`` ⇒ ĐỎ (không skip): "không đo được" không phải "đạt".
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import fakeredis
import pytest


def _goc_repo() -> Path:
    for goc in Path(__file__).resolve().parents:
        if (goc / ".github" / "workflows").is_dir():
            return goc
    pytest.fail("không tìm thấy gốc repo (thiếu .github/workflows)")


_GOC = _goc_repo()
_SH = _GOC / "scripts" / "reset-gen-lui-d1.sh"
_LUA = _GOC / "scripts" / "reset-gen-lui-d1.lua"
#: Ghim NGUYÊN VĂN dấu của R92 (không đọc hằng của mã ứng dụng: công cụ chạy khi ứng dụng đã là bản cũ).
DAU_SO = "1000000000000"
THE_HE_CHU = "AbCdEfGhIjKlMnOpQrSt_-"
MAY_THU = "may-thu-d1-lt"
CID_GIA = "c0ffeec0ffee"


# ---- LT1–LT3: tệp Lua trên fakeredis ---------------------------------------------------------------------------


@pytest.fixture
def redis_rieng():
    """FakeRedis trên một server RIÊNG (không đụng ``_fake_server`` dùng chung của bộ test)."""
    r = fakeredis.FakeStrictRedis(server=fakeredis.FakeServer(), decode_responses=True)
    try:
        yield r
    finally:
        r.close()


def _chay_lua(r, khoa: str):
    return r.eval(_LUA.read_text(encoding="utf-8"), 1, khoa, DAU_SO)


def test_lt1_text_generation_becomes_numeric_tombstone_keeping_ttl(redis_rieng):
    """LT1 — khoá giữ thế hệ CHỮ 22 ký tự, TTL 900 ⇒ trả ``1``; giá trị == dấu số; TTL vẫn trong (890, 900] (GIỮ hạn)."""
    redis_rieng.set("reset_gen:41", THE_HE_CHU, ex=900)

    kq = _chay_lua(redis_rieng, "reset_gen:41")

    ttl = redis_rieng.ttl("reset_gen:41")
    assert (kq, redis_rieng.get("reset_gen:41"), 890 < ttl <= 900) == (1, DAU_SO, True), ttl


@pytest.mark.parametrize("gia_tri", ["7", DAU_SO], ids=["bo_dem_ma_cu", "dau_so"])
def test_lt2_numeric_value_is_left_untouched(redis_rieng, gia_tri):
    """LT2 — khoá giữ SỐ (bộ đếm của mã cũ, hoặc chính dấu) ⇒ trả ``0``; giá trị và TTL không đổi."""
    redis_rieng.set("reset_gen:42", gia_tri, ex=900)

    kq = _chay_lua(redis_rieng, "reset_gen:42")

    ttl = redis_rieng.ttl("reset_gen:42")
    assert (kq, redis_rieng.get("reset_gen:42"), 890 < ttl <= 900) == (0, gia_tri, True), ttl


def test_lt3_absent_key_is_not_created(redis_rieng):
    """LT3 — khoá vắng ⇒ trả ``0`` và khoá VẪN vắng (không tạo khoá)."""
    kq = _chay_lua(redis_rieng, "reset_gen:43")

    assert (kq, redis_rieng.exists("reset_gen:43")) == (0, 0)


# ---- LT4–LT6: script bash với docker / hostname GIẢ ---------------------------------------------------------------

_DOCKER_GIA = r"""#!/usr/bin/env bash
# docker GIẢ: ghi lại đối số (một lời gọi một dòng, đối số cách nhau bằng ký tự 0x1f), trả lời theo kịch bản.
{ printf '%s\x1f' "$@"; printf '\n'; } >> "$STUB_LOG"
# Nhật ký THỨ HAI mang ĐỦ đối số của mọi lời gọi (đối số nhiều dòng như script Lua không làm vỡ ranh giới lời gọi):
# một lời gọi kết thúc bằng 0x1e, mỗi đối số kết thúc bằng 0x1f. Dùng để khẳng định ĐÍCH của mọi `docker exec`.
{ printf '%s\x1f' "$@"; printf '\x1e'; } >> "$STUB_LOG_DOI_SO"
case "$1" in
    compose) echo "__CID__"; exit 0 ;;
    exec)
        case "$6" in
            --scan) printf 'reset_gen:41\nreset_gen:42\n'; exit 0 ;;
            GET)
                case "$7" in
                    reset_gen:41) echo "__CHU__" ;;
                    reset_gen:42) echo "__SO__" ;;
                esac
                exit 0 ;;
            EVAL)
                if [ -n "${STUB_EVAL_LOI:-}" ] && [ "$9" = "$STUB_EVAL_LOI" ]; then
                    echo "ERR stub" >&2
                    exit 1
                fi
                case "$9" in
                    reset_gen:41) echo 1 ;;
                    *) echo 0 ;;
                esac
                exit 0 ;;
        esac ;;
esac
echo "docker giả: lời gọi ngoài kịch bản" >&2
exit 99
"""


@pytest.fixture
def moi_truong(tmp_path):
    """Thư mục triển khai giả (có ``docker-compose.yml`` + ``.env.production``), ``PATH`` có ``docker`` / ``hostname``
    giả, tệp ghi đối số. Trả ``(thư mục làm việc, env gốc, đường tệp ghi)``."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.fail("không có bash — không đo được công cụ lùi (không skip)")
    gia = tmp_path / "bin"
    gia.mkdir()
    docker = gia / "docker"
    docker.write_text(
        _DOCKER_GIA.replace("__CID__", CID_GIA).replace("__CHU__", THE_HE_CHU).replace("__SO__", DAU_SO),
        encoding="utf-8",
        newline="\n",
    )
    hostname = gia / "hostname"
    hostname.write_text(f"#!/usr/bin/env bash\necho {MAY_THU}\n", encoding="utf-8", newline="\n")
    for tep in (docker, hostname):
        tep.chmod(0o755)
    lam_viec = tmp_path / "trien-khai"
    lam_viec.mkdir()
    (lam_viec / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (lam_viec / ".env.production").write_text("X=1\n", encoding="utf-8")
    nhat_ky = tmp_path / "docker.log"
    env = {
        "PATH": f"{gia}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "STUB_LOG": str(nhat_ky),
        "STUB_LOG_DOI_SO": str(tmp_path / "docker-doi-so.log"),
        "LC_ALL": "C.UTF-8",
    }
    return lam_viec, env, nhat_ky


def _chay_sh(moi_truong, *doi_so, **them_env):
    lam_viec, env, nhat_ky = moi_truong
    env = {**env, **{k: v for k, v in them_env.items() if v is not None}}
    kq = subprocess.run(
        [shutil.which("bash"), str(_SH), *doi_so],
        cwd=lam_viec,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    goi = nhat_ky.read_text(encoding="utf-8").splitlines() if nhat_ky.exists() else []
    return kq, goi


_DU_CO = {"QLTS_RESET_GEN_LUI_D1_ENABLED": "1", "QLTS_RESET_GEN_LUI_D1_HOST": MAY_THU}


def _cac_loi_goi_docker(moi_truong) -> list[list[str]]:
    """TOÀN BỘ đối số của MỌI lời gọi ``docker`` giả đã nhận, theo thứ tự — mỗi lời gọi là một danh sách đối số (đọc từ
    nhật ký thứ hai của docker giả: đối số nhiều dòng như script Lua không làm vỡ ranh giới lời gọi)."""
    tep = Path(moi_truong[1]["STUB_LOG_DOI_SO"])
    if not tep.exists():
        return []
    return [ban_ghi.split("\x1f")[:-1] for ban_ghi in tep.read_text(encoding="utf-8").split("\x1e") if ban_ghi]


def _khang_dinh_moi_exec_dung_dich(moi_truong) -> None:
    """SỬA 2 (Codex K5, lượt D1b) — MỌI lời gọi ``docker exec`` của công cụ phải (a) vào ĐÚNG container do
    ``docker compose ps -q redis`` trả (``CID_GIA``), không phải tên cố định / container khác, và (b) chạy
    ``redis-cli -n 1`` (db 1 — ``REDIS_URL …/1`` ở ``docker-compose.yml``), không phải db 0.

    Docker giả cũ chỉ dò đối số thứ 6 (``--scan`` / ``GET`` / ``EVAL``) nên công cụ gõ ``-n 0`` hay ``exec`` sai
    container vẫn nhận câu trả lời đúng kịch bản ⇒ "TỔNG=0 LỖI=0", mã thoát 0, người chạy tưởng đã sạch. So ĐÚNG đối số
    2–5 của MỖI lời gọi (không phải "có chứa"): ``-n 0`` hay tên container cố định mà đâu đó trong lời gọi vẫn có chữ
    ``1`` / có CID thì vẫn bị bắt."""
    exec_goi = [g for g in _cac_loi_goi_docker(moi_truong) if g[:1] == ["exec"]]
    assert exec_goi, "tiền đề: công cụ phải có ít nhất một lời gọi `docker exec`"
    sai = [g[:5] for g in exec_goi if g[1:5] != [CID_GIA, "redis-cli", "-n", "1"]]
    assert sai == [], (
        f"có lời gọi `docker exec` không vào đúng container {CID_GIA!r} hoặc không chạy `redis-cli -n 1`: {sai}"
    )


@pytest.mark.parametrize(
    "co",
    [
        {"QLTS_RESET_GEN_LUI_D1_HOST": MAY_THU},
        {"QLTS_RESET_GEN_LUI_D1_ENABLED": "true", "QLTS_RESET_GEN_LUI_D1_HOST": MAY_THU},
        {"QLTS_RESET_GEN_LUI_D1_ENABLED": "1", "QLTS_RESET_GEN_LUI_D1_HOST": "may-khac"},
        {"QLTS_RESET_GEN_LUI_D1_ENABLED": "1"},
    ],
    ids=["thieu_co_cho_phep", "co_cho_phep_sai_gia_tri", "sai_ten_may", "thieu_ten_may"],
)
def test_lt4_guard_refuses_before_any_docker_call(moi_truong, co):
    """LT4 — thiếu / sai một trong hai tầng cờ ⇒ rc ≠ 0 và ``docker`` giả KHÔNG được gọi (kể cả ``--apply``)."""
    kq, goi = _chay_sh(moi_truong, "--apply", **co)

    assert (kq.returncode != 0, goi) == (True, []), (kq.returncode, kq.stdout, kq.stderr, goi)


def test_lt5_default_is_read_only_and_prints_counts_not_keys(moi_truong):
    """LT5 — đủ hai cờ, KHÔNG ``--apply`` ⇒ rc 0, KHÔNG lời gọi ``EVAL`` nào, đầu ra chỉ có số đếm (không chứa
    ``reset_gen:``), và số đếm đúng (một khoá chữ, một khoá số). Cùng chạy thử ấy: MỌI lời gọi ``docker exec`` vào đúng
    container tra được và ``redis-cli -n 1`` (SỬA 2 — ``_khang_dinh_moi_exec_dung_dich``)."""
    kq, goi = _chay_sh(moi_truong, **_DU_CO)

    co_eval = [g for g in goi if "\x1fEVAL\x1f" in g]
    dau_ra = kq.stdout + kq.stderr
    assert (kq.returncode, co_eval, "reset_gen:" in dau_ra) == (0, [], False), (kq.stdout, kq.stderr)
    assert "TỔNG=2 CHỮ=1 SỐ=1 VẮNG=0 LỖI=0" in kq.stdout, kq.stdout
    _khang_dinh_moi_exec_dung_dich(moi_truong)


def test_lt6_apply_with_one_failed_key_exits_nonzero(moi_truong):
    """LT6 — ``--apply`` + ``docker`` giả báo MỘT khoá lỗi ⇒ rc ≠ 0 (mã thoát phản ánh kết quả, §8)."""
    kq, goi = _chay_sh(moi_truong, "--apply", STUB_EVAL_LOI="reset_gen:42", **_DU_CO)

    assert [g for g in goi if "\x1fEVAL\x1f" in g], "tiền đề: phải chạy tới bước EVAL"
    assert kq.returncode != 0, (kq.stdout, kq.stderr)


def test_lt6_control_apply_all_ok_exits_zero(moi_truong):
    """Đối chứng LT6 — ``--apply`` mọi khoá trả lời ⇒ rc 0, mỗi khoá một ``EVAL``, đầu ra không chứa tên khoá. Cùng lượt
    ghi ấy: MỌI lời gọi ``docker exec`` (kể cả ``EVAL`` — lệnh GHI) vào đúng container tra được và ``redis-cli -n 1``
    (SỬA 2 — ``_khang_dinh_moi_exec_dung_dich``)."""
    kq, goi = _chay_sh(moi_truong, "--apply", **_DU_CO)

    so_eval = len([g for g in goi if "\x1fEVAL\x1f" in g])
    dau_ra = kq.stdout + kq.stderr
    assert (kq.returncode, so_eval, "reset_gen:" in dau_ra) == (0, 2, False), (kq.stdout, kq.stderr)
    assert "TỔNG=2 ĐÃ_ĐỔI=1 GIỮ_NGUYÊN=1 LỖI=0" in kq.stdout, kq.stdout
    _khang_dinh_moi_exec_dung_dich(moi_truong)
