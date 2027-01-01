"""Hợp đồng đóng gói + áp cấu hình Nginx — canh sự cố 12-08-2026 và vòng hai của nó.

Vòng một (12-08-2026): `docker-compose.yml` mount `./nginx/conf.d` vào
`/etc/nginx/conf.d`, và template nằm ngay trong đó. Nhưng entrypoint chính thức
của image `nginx` CHỈ quét `/etc/nginx/templates`
(``/docker-entrypoint.d/20-envsubst-on-templates.sh``: ``template_dir`` mặc định
là ``/etc/nginx/templates``, ``output_dir`` là ``/etc/nginx/conf.d``), còn
``nginx/nginx.conf`` thì chỉ ``include /etc/nginx/conf.d/*.conf``. Template
KHÔNG bao giờ được render ⇒ nginx chạy với **không một server block nào**.
Production sống sót nhiều tuần chỉ nhờ một `nginx/conf.d/default.conf` đã render
nằm ngoài git — nên **một clean checkout thì site chết**.

Vòng hai (bản vá đầu của chính sự cố trên): template chuyển sang
`nginx/templates/` rồi bind-mount thư mục ấy vào container bằng CÚ PHÁP NGẮN.
Bind-mount một thư mục KHÔNG tồn tại theo cú pháp ấy (hàm ý
`create_host_path: true`) thì thư mục bị TẠO RỖNG và `up` vẫn
exit 0 — nên clean checkout vẫn cho ra đúng trạng thái vòng một, cộng thêm vhost
mặc định của image lộ ra (cổng 80 trả 200 "Welcome to nginx!" trong khi site
chết). Nay cấu hình được COPY VÀO IMAGE — xem docstring của
`test_cau_hinh_di_theo_image_chu_khong_theo_thu_muc_host` để biết chính xác
ca nào làm `docker build` đỏ và ca nào do `scripts/deploy.sh` chặn.

Điều khiến cả hai vòng khó thấy: `nginx -t` vẫn báo *syntax is ok* (config rỗng
vẫn hợp lệ), container vẫn `Up`, Docker vẫn publish 80/443.

Các khẳng định dưới đây canh **hợp đồng đóng gói và hợp đồng áp cấu hình**,
không canh cách viết config — một phép kiểm dựa vào cách đánh máy template sẽ
làm prod đỏ oan vì một lần đảo thứ tự vô hại (đã tái hiện). Bằng chứng "có phục
vụ thật" thuộc về `scripts/nginx-verify.sh` (TLS + SNI thật), chạy mỗi lần
deploy và trong bộ E2E `tests-e2e/nginx-packaging/`.

Chúng chạy không cần Docker nên nằm được trong lát unit của CI.
"""

from __future__ import annotations

import ast
import contextlib
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="cần PyYAML để đọc docker-compose.yml")


# MỘT nguồn (Codex rà mã L1b lượt 2, K5): `_chay_deploy` của test_deploy_startup_gates.py dùng CHUNG hàm này;
# lý do chọn / cấm (Git Bash trước, cấm bash của WSL trên Windows) ghi ở chính hàm.
from tests._bash_that import tim_bash as _tim_bash  # noqa: E402


_BASH = _tim_bash()


def _tim_goc() -> Path:
    """Đi ngược lên tìm gốc repo bằng MỐC, không đếm số tầng thư mục.

    `parents[3]` chỉ đúng trên runner CI. Dưới lệnh mà CLAUDE.md ghi là cách
    chạy test tại máy — `docker compose exec backend python -m pytest tests/` —
    `docker-compose.override.yml` mount `./Backend_FastAPI` vào `/app`, nên tệp
    này là `/app/tests/unit/...` và `parents[3]` ra thẳng `/`. Hậu quả không
    phải là "bỏ qua": một test HỎNG CỨNG vì không thấy template (tệp rõ ràng
    đang có), fixture compose skip mất chín khẳng định, và guard "không script
    nào đọc đường cũ" XANH VÔ NGHĨA vì `/scripts` không tồn tại.
    """
    import os

    ung_vien = list(Path(__file__).resolve().parents)
    # Lối thoát cho ca chạy trong container backend: ở đó `/app` CHỈ là
    # `Backend_FastAPI/`, cây repo không hề có mặt, nên không mốc nào tìm được.
    # Mount cây repo vào rồi trỏ biến này là chạy được đúng lệnh mà CLAUDE.md
    # ghi, thay vì để cả tệp bị bỏ qua.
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
_THU_MUC_NGINX = _GOC / "nginx"
_TEMPLATE = _THU_MUC_NGINX / "templates" / "default.conf.template"
_DOCKERFILE = _THU_MUC_NGINX / "Dockerfile"

_DUONG_TEMPLATE_TRONG_CONTAINER = "/etc/nginx/templates"
_DUONG_OUTPUT_TRONG_CONTAINER = "/etc/nginx/conf.d"

# Hằng mà `location = /nginx-alive` trả về và healthcheck so khớp CHÍNH XÁC.
# Ba nơi phải cùng biết nó: template, healthcheck trong compose, và test này.
_THAN_ALIVE = "qlts-nginx-alive"


@pytest.fixture(scope="module")
def compose() -> dict:
    if not _COMPOSE.is_file():
        pytest.skip(f"không thấy {_COMPOSE}")
    return yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dv_nginx(compose: dict) -> dict:
    dich_vu = compose.get("services", {}).get("nginx")
    assert dich_vu, "docker-compose.yml không có service `nginx`"
    return dich_vu


@pytest.fixture(scope="module")
def dv_candidate(compose: dict) -> dict:
    dich_vu = compose.get("services", {}).get("nginx-candidate")
    assert dich_vu, (
        "docker-compose.yml không có service `nginx-candidate` — không có nó thì "
        "không có cách nào thử cấu hình mới trước khi thay container đang phục vụ"
    )
    return dich_vu


def _cac_mount(dv: dict) -> list[str]:
    """Danh sách mount ở dạng chuỗi, chấp nhận cả cú pháp dài."""
    ra = []
    for m in dv.get("volumes", []):
        if isinstance(m, str):
            ra.append(m)
        elif isinstance(m, dict):
            ra.append(f"{m.get('source', '')}:{m.get('target', '')}")
    return ra


def _dich_cua_mount(mount: str) -> str:
    """`./nguon:/dich:ro` -> `/dich`."""
    phan = mount.split(":")
    return phan[1] if len(phan) >= 2 else ""


def _doc(duong: Path) -> str:
    return duong.read_text(encoding="utf-8")


class _LoaderCompose(yaml.SafeLoader):
    """SafeLoader hiểu hai thẻ riêng của Compose.

    `!reset` và `!override` không phải YAML chuẩn; `yaml.safe_load` đổ với
    `could not determine a constructor`. Chúng lại chính là hai thứ mà các tệp
    override ở đây bắt buộc phải dùng (Compose GỘP danh sách, không thay), nên
    bài kiểm phải đọc được chúng thay vì né.
    """


_LoaderCompose.add_constructor(
    "!reset", lambda loader, node: None
)
_LoaderCompose.add_constructor(
    "!override",
    lambda loader, node: (
        loader.construct_sequence(node, deep=True)
        if isinstance(node, yaml.SequenceNode)
        else loader.construct_object(node, deep=True)
    ),
)


def _tai_compose(duong: Path) -> dict:
    return yaml.load(_doc(duong), Loader=_LoaderCompose)


def _ma_lenh(duong: Path) -> str:
    r"""Nội dung tệp: bỏ dòng chú thích, rồi NỐI LẠI các dòng nối tiếp `\`.

    Bỏ chú thích để guard không khớp nhầm vào một câu văn nhắc lại lệnh cũ.
    Nối dòng vì nếu không thì mọi guard dưới đây đều né được bằng cách xuống
    dòng: `up -d --force-recreate \` + `    nginx` là cùng MỘT lệnh, nhưng một
    biểu thức `[^\n]*` sẽ không thấy. Chính bài kiểm này đã bắt được lỗ đó ở
    bản nháp đầu — nó báo đỏ cho một lệnh viết đúng chỉ vì lệnh ấy trải hai
    dòng, và cùng lúc lộ ra rằng chiều ngược lại cũng lọt.
    """
    khong_chu_thich = "\n".join(
        d for d in _doc(duong).splitlines() if not d.lstrip().startswith("#")
    )
    return re.sub(r"\\\n\s*", " ", khong_chu_thich)


# ---------------------------------------------------------------------------
# Đóng gói: cấu hình phải đi theo IMAGE
# ---------------------------------------------------------------------------


def test_template_nam_dung_thu_muc_entrypoint_quet():
    """Template phải ở `nginx/templates/`, không phải `nginx/conf.d/`."""
    assert _TEMPLATE.is_file(), (
        f"thiếu {_TEMPLATE.relative_to(_GOC)} — entrypoint nginx chỉ render "
        f"template nằm ở {_DUONG_TEMPLATE_TRONG_CONTAINER}"
    )


def test_khong_con_template_trong_conf_d():
    """Chống tái phạm: đặt lại template vào `conf.d` là dựng lại sự cố."""
    conf_d = _THU_MUC_NGINX / "conf.d"
    if not conf_d.exists():
        return
    con_lai = sorted(p.name for p in conf_d.glob("*.template"))
    assert not con_lai, (
        f"còn template trong nginx/conf.d: {con_lai}. Entrypoint KHÔNG render "
        "chúng; nginx sẽ chạy mà không có server block nào."
    )


def test_cau_hinh_di_theo_image_chu_khong_theo_thu_muc_host():
    """Cấu hình phải ĐI THEO IMAGE, không theo một thư mục trên host.

    Bind-mount bằng CÚ PHÁP NGẮN vào một source không tồn tại thì thư mục bị
    tạo rỗng và `up` vẫn exit 0 — nên cú pháp ấy KHÔNG thể là cơ chế fail-closed
    cho ca "clean checkout thiếu tệp".

    Chính xác hai ca, đừng nói tắt thành "thiếu template ⇒ build đỏ":
      - thiếu CẢ THƯ MỤC `templates/` ⇒ `COPY templates/` làm build ĐỎ;
      - thiếu RIÊNG `default.conf.template` ⇒ `COPY` một THƯ MỤC vẫn qua; ca
        đó do `scripts/deploy.sh` chặn TRƯỚC build, không phải do Dockerfile.

    ⚠️ Đính chính 21-09-2026: bản trước quy điều đó cho `create_host_path: false`
    ("chỉ ngăn Compose, daemon vẫn tạo"). SAI trên đường dẫn Linux đã đo — cho
    rc≠0 và Docker trả lỗi `bind source path does not exist`. Các khẳng định của
    ca kiểm này KHÔNG dựa vào mệnh đề ấy: nó chỉ đòi `COPY` có mặt trong
    Dockerfile.
    """
    assert _DOCKERFILE.is_file(), "thiếu nginx/Dockerfile"
    df = _doc(_DOCKERFILE)
    assert re.search(r"^COPY\s+templates/\s+/etc/nginx/templates/", df, re.M), (
        "nginx/Dockerfile phải COPY templates/ vào image — đó là thứ biến "
        "\"thiếu CẢ THƯ MỤC templates/\" thành một lần build đỏ thay vì một site "
        "chết im lặng"
    )
    assert re.search(r"^COPY\s+nginx\.conf\s+/etc/nginx/nginx\.conf", df, re.M), (
        "nginx/Dockerfile phải COPY nginx.conf vào image"
    )
    assert re.search(r"rm\s+-f\s+/etc/nginx/conf\.d/\*\.conf", df), (
        "nginx/Dockerfile phải xoá vhost mặc định của image: chính nó biến ca "
        "'không có config' từ ECONNREFUSED ầm ĩ thành 200 OK 'Welcome to nginx!'"
    )
    assert re.search(r"chmod\s+\+x\s+/docker-entrypoint\.d/", df), (
        "phải `chmod +x` guard: entrypoint chính thức BỎ QUA (chỉ log 'Ignoring') "
        "mọi tệp .sh không có bit thực thi — guard sẽ im lặng không chạy"
    )


def test_compose_dung_build_khong_dung_image_tran(dv_nginx: dict):
    build = dv_nginx.get("build")
    assert build, "service nginx phải `build:` từ nginx/Dockerfile, không `image:` trần"
    context = build.get("context") if isinstance(build, dict) else build
    assert str(context).rstrip("/").endswith("nginx"), f"build.context lạ: {context!r}"


def test_compose_KHONG_mount_de_len_conf_d(dv_nginx: dict):
    """`conf.d` là thư mục ĐẦU RA của entrypoint — mount đè là chặn render."""
    dich = [_dich_cua_mount(m) for m in _cac_mount(dv_nginx)]
    assert _DUONG_OUTPUT_TRONG_CONTAINER not in dich, (
        f"service nginx đang mount đè {_DUONG_OUTPUT_TRONG_CONTAINER} — "
        "entrypoint cần GHI bản render vào đó."
    )


@pytest.mark.parametrize("bien", ["DOMAIN", "NGINX_ADMISSION_FROZEN", "SOCKET_PROXY_KEY"])
def test_bien_render_duoc_truyen_vao_container(dv_nginx: dict, bien: str):
    """`--env-file` chỉ nội suy tệp compose; envsubst chạy TRONG container."""
    moi_truong = dv_nginx.get("environment") or {}
    if isinstance(moi_truong, list):
        ten = {m.split("=", 1)[0] for m in moi_truong}
    else:
        ten = set(moi_truong)
    assert bien in ten, (
        f"service nginx chưa truyền `{bien}` vào container; envsubst sẽ render "
        "nó thành chuỗi rỗng."
    )


def test_nginx_KHONG_duoc_thay_bi_mat_cua_app(dv_nginx: dict):
    """nginx là container quay ra Internet — không cho nó `env_file` của app.

    `env_file: .env.production` sẽ chữa được cú trượt tay quên `--env-file`,
    nhưng giá phải trả là SECRET_KEY / JWT_SECRET_KEY / POSTGRES_PASSWORD nằm
    trong biến môi trường của tiến trình đứng ngay mặt Internet. Fail-closed
    thuộc về guard entrypoint, không đổi bằng một bậc leo thang đặc quyền.
    """
    assert not dv_nginx.get("env_file"), (
        "service nginx khai `env_file` — nó sẽ thấy toàn bộ bí mật của backend"
    )


def test_domain_KHONG_duoc_lam_gay_parse_cua_dev(dv_nginx: dict):
    """`${DOMAIN:?}` là hồi quy: nó làm gãy cả `docker compose up -d` của dev.

    Compose nội suy TOÀN BỘ tệp trước khi lọc profile, nên một biến bắt buộc
    trong service `nginx` (profile `production`) vẫn chặn lệnh dev vốn không hề
    chạy nginx. Fail-closed thuộc về guard entrypoint + healthcheck +
    `scripts/deploy.sh`, không thuộc tầng nội suy.
    """
    moi_truong = dv_nginx.get("environment") or {}
    gia_tri = (
        dict(m.split("=", 1) for m in moi_truong if "=" in m)
        if isinstance(moi_truong, list)
        else moi_truong
    )
    khai_bao = str(gia_tri.get("DOMAIN", ""))
    assert ":?" not in khai_bao, (
        "khai báo DOMAIN dùng `:?` — nó làm `docker compose config` của dev đổ "
        f"dù không bật profile production. Hiện: {khai_bao!r}"
    )


# ---------------------------------------------------------------------------
# Guard entrypoint: fail-closed NGAY TRONG container
# ---------------------------------------------------------------------------

_GUARD_BIEN = _THU_MUC_NGINX / "docker-entrypoint.d" / "10-qlts-kiem-bien.sh"
_GUARD_RENDER = _THU_MUC_NGINX / "docker-entrypoint.d" / "25-qlts-kiem-ban-render.sh"


def test_guard_chay_dung_thu_tu_quanh_envsubst():
    """Entrypoint duyệt `/docker-entrypoint.d/*.sh` theo `sort -V`.

    Guard biến phải chạy TRƯỚC `20-envsubst-on-templates.sh`, guard bản render
    phải chạy SAU. Sai thứ tự là guard kiểm một thứ chưa tồn tại.
    """
    assert _GUARD_BIEN.is_file(), "thiếu guard kiểm biến"
    assert _GUARD_RENDER.is_file(), "thiếu guard kiểm bản render"
    assert _GUARD_BIEN.name < "20-envsubst-on-templates.sh" < _GUARD_RENDER.name


def test_guard_chan_domain_rong_va_co_gat_go_nham():
    ma = _doc(_GUARD_BIEN)
    assert "DOMAIN" in ma and "exit 1" in ma
    assert "NGINX_ADMISSION_FROZEN" in ma, (
        "guard phải cưỡng chế NGINX_ADMISSION_FROZEN thuộc {true,false}: mặc "
        "định của cần gạt này fail-OPEN — template chỉ chặn khi khớp CHÍNH XÁC "
        "'true', nên một cú gõ nhầm (TRUE, 1) làm người trực tin đã đóng băng "
        "tuyển sinh trong khi traffic vẫn đi qua"
    )


def test_guard_bat_bien_chua_duoc_thay_trong_ban_render():
    """envsubst giữ NGUYÊN `${TEN}` cho biến thiếu — nginx nuốt im lặng."""
    assert "${" in _doc(_GUARD_RENDER)


# ---------------------------------------------------------------------------
# Healthcheck: phải đo HÀNH VI, trên HTTPS, với SNI thật
# ---------------------------------------------------------------------------


class TestHealthcheck:
    @staticmethod
    def _lenh(dv: dict) -> str:
        hc = dv.get("healthcheck") or {}
        test = hc.get("test")
        assert test, "service nginx không có healthcheck"
        return " ".join(test) if isinstance(test, list) else str(test)

    def test_khong_dung_nginx_t_lam_bang_chung(self, dv_nginx: dict):
        """`nginx -t` xanh cả khi KHÔNG có server block — vô dụng ở đây."""
        assert "nginx -t" not in self._lenh(dv_nginx), (
            "healthcheck dựa vào `nginx -t`: một config RỖNG vẫn `syntax is ok`, "
            "nên nó không phân biệt được 'đang phục vụ' với 'không có server "
            "block nào'."
        )

    def test_do_tren_HTTPS_chu_khong_phai_cong_80(self, dv_nginx: dict):
        """Cả ba lớp cũ đều đáp xuống cổng 80 — khối HTTPS mất mà vẫn healthy.

        Đã tái hiện bằng thực thi (hai lần, hai chiều): xoá trọn khối
        `HTTPS: Main server` rồi chạy chuỗi CMD-SHELL cũ cho rc=0 trong khi
        client thật nhận `Connection reset`; chạy chuỗi MỚI trên cùng bản đột
        biến thì container `unhealthy` và cổng deploy chặn lại.
        """
        lenh = self._lenh(dv_nginx)
        assert "https://" in lenh, (
            "healthcheck phải gọi HTTPS — khối 443 mới là nơi phục vụ production"
        )
        assert not re.search(r"http://127\.0\.0\.1/|http://localhost/", lenh), (
            "healthcheck còn đáp xuống cổng 80"
        )

    def test_dung_resolve_chu_khong_dung_header_Host(self, dv_nginx: dict):
        """`--header "Host:"` + nối tới 127.0.0.1 thì SNI vẫn là 127.0.0.1.

        Server block 443 có tên sẽ không được chọn; catch-all
        `ssl_reject_handshake` trả lời. Đó đúng là phép đo sai đã làm cả kíp
        trực tin site còn sống hôm 12-08-2026. `--resolve TÊN:CỔNG:IP` giữ tên
        trong URL (nên SNI và Host đều đúng) mà ép IP đích.
        """
        lenh = self._lenh(dv_nginx)
        assert "--resolve" in lenh, "healthcheck phải dùng `curl --resolve` để SNI đúng"
        assert "Host:" not in lenh, (
            "healthcheck đặt header Host thủ công — dấu hiệu đang nối tới "
            "127.0.0.1 với SNI sai"
        )

    def test_KHONG_grep_server_name(self, dv_nginx: dict):
        """Hồi quy: phép grep ấy buộc sống chết của prod vào cách đánh máy.

        Đã tái hiện: chỉ đảo thành `server_name www.${DOMAIN} ${DOMAIN};` là
        phép grep cũ ĐỎ trong khi nginx phục vụ hoàn hảo — và vì cổng deploy nay
        chí mạng, MỌI lần deploy sau đó sẽ hard-fail. Pattern còn là BRE không
        neo nên dấu chấm của tên miền là wildcard.
        """
        assert "server_name" not in self._lenh(dv_nginx), (
            "healthcheck đang grep `server_name` trong bản render — nó nói về "
            "CHỮ, không nói về hành vi. Bằng chứng phục vụ thật là một request "
            "TLS có SNI đúng."
        )

    def test_so_THAN_phan_hoi_chu_khong_chi_ma_200(self, dv_nginx: dict):
        """Chỉ nhìn mã 200 là chưa canh được gì — đã tái hiện.

        Gỡ `location = /nginx-alive` thì request rơi xuống catch-all
        `location /` → `proxy_pass http://frontend` → frontend trả 200 cho mọi
        đường dẫn, và một healthcheck chỉ nhìn mã vẫn XANH dù thứ nó tưởng đang
        canh đã biến mất (ca W1-E). So khớp chính xác thân phản hồi thì ca ấy đỏ.
        """
        lenh = self._lenh(dv_nginx)
        assert _THAN_ALIVE in lenh, (
            f"healthcheck phải so khớp chính xác thân phản hồi {_THAN_ALIVE!r}"
        )
        assert "--output /dev/null" not in lenh, (
            "vứt thân phản hồi đi thì chỉ còn mã trạng thái — mà catch-all "
            "proxy tới frontend trả 200 cho mọi đường dẫn"
        )

    def test_domain_rong_van_lam_healthcheck_do(self, dv_nginx: dict):
        assert "test -n" in self._lenh(dv_nginx), (
            "giữ lớp phòng xa cho DOMAIN rỗng (guard entrypoint đã chặn trước, "
            "nhưng healthcheck không được phụ thuộc vào việc đó)"
        )


def test_template_co_dau_moc_song_cua_khoi_HTTPS():
    """Healthcheck gọi `/nginx-alive`; nó phải nằm TRONG khối 443.

    Đặt nhầm sang khối 80 là dựng lại đúng ca xanh giả mà bản vá này đóng.
    """
    noi_dung = _doc(_TEMPLATE)
    i = noi_dung.index("# --- HTTPS: Main server ---")
    assert "location = /nginx-alive" in noi_dung[i:], (
        "`/nginx-alive` không nằm trong khối HTTPS — healthcheck sẽ lại chứng "
        "minh một thứ khác với thứ nó tuyên bố"
    )
    assert "location = /nginx-alive" not in noi_dung[:i], (
        "`/nginx-alive` xuất hiện TRƯỚC khối HTTPS"
    )
    assert f"return 200 '{_THAN_ALIVE}'" in noi_dung, (
        f"thân phản hồi phải đúng hằng {_THAN_ALIVE!r} mà healthcheck so khớp"
    )


def test_nginx_alive_khong_lo_ra_ngoai():
    """Nó là đầu dò nội bộ; healthcheck chạy TRONG container nên là 127.0.0.1."""
    noi_dung = _doc(_TEMPLATE)
    i = noi_dung.index("location = /nginx-alive")
    khoi = noi_dung[i : noi_dung.index("\n    }\n", i)]
    assert "allow 127.0.0.1" in khoi and "deny all" in khoi, (
        "`/nginx-alive` phải chỉ cho loopback — không có lý do gì để lộ một "
        "đầu dò hạ tầng ra Internet"
    )


def test_template_chi_dung_bien_da_duoc_truyen(dv_nginx: dict):
    """Mọi `${BIEN}` trong template phải nằm trong environment của container."""
    if not _TEMPLATE.is_file():
        pytest.skip("chưa có template")
    trong_template = set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", _doc(_TEMPLATE)))
    moi_truong = dv_nginx.get("environment") or {}
    ten = (
        {m.split("=", 1)[0] for m in moi_truong}
        if isinstance(moi_truong, list)
        else set(moi_truong)
    )
    thieu = sorted(trong_template - ten)
    assert not thieu, (
        f"template dùng {thieu} nhưng service nginx không truyền vào container; "
        "envsubst sẽ để nguyên chuỗi `${...}` trong config."
    )


# ---------------------------------------------------------------------------
# Áp cấu hình: THỬ TRƯỚC, THAY SAU
# ---------------------------------------------------------------------------

_APPLY = _GOC / "scripts" / "nginx-apply.sh"
_VERIFY = _GOC / "scripts" / "nginx-verify.sh"
_DEPLOY = _GOC / "scripts" / "deploy.sh"


def test_candidate_khong_publish_cong_nao(dv_candidate: dict):
    """Candidate mà bind 80/443 thì nó tranh cổng với bản đang phục vụ."""
    assert not dv_candidate.get("ports"), (
        "nginx-candidate KHÔNG được publish cổng — nó phải dựng được CẠNH "
        "container đang phục vụ, đo qua IP nội bộ của mạng project"
    )
    assert dv_candidate.get("profiles") == ["candidate"], (
        "nginx-candidate phải nằm riêng profile `candidate`, nếu không nó sẽ "
        "được kéo lên trong mọi lệnh production"
    )
    assert str(dv_candidate.get("restart", "")).strip('"') == "no", (
        "candidate phải `restart: no` — hỏng thì nó cần NẰM YÊN ở exited để đọc "
        "được log, không được quay vòng"
    )


def test_candidate_va_nginx_dung_CHUNG_mot_than(compose: dict):
    """Hai bên lệch nhau thì phép thử không chứng minh gì cho cái thật."""
    tho = _doc(_COMPOSE)
    assert "&nginx-base" in tho and tho.count("<<: *nginx-base") >= 2, (
        "nginx và nginx-candidate phải cùng dùng anchor `*nginx-base`; chép tay "
        "hai bản là mở đường cho chúng trôi lệch nhau"
    )
    n = compose["services"]["nginx"]
    c = compose["services"]["nginx-candidate"]
    for khoa in ("image", "environment", "healthcheck", "volumes"):
        assert n.get(khoa) == c.get(khoa), (
            f"nginx và nginx-candidate lệch nhau ở `{khoa}` — phép thử trên "
            "candidate sẽ không nói được gì về container thật"
        )


def test_deploy_uy_thac_cho_nginx_apply():
    assert _APPLY.is_file(), "thiếu scripts/nginx-apply.sh"
    assert "nginx-apply.sh" in _ma_lenh(_DEPLOY), "deploy.sh phải gọi scripts/nginx-apply.sh"


def test_deploy_KHONG_con_khoi_dong_nginx_o_step8():
    """Step 8 khởi động nginx rồi Step 8b thay lại = hai vòng đời mỗi deploy."""
    ma = _ma_lenh(_DEPLOY)
    assert not re.search(r"up -d[^\n]*\bnginx\b", ma), (
        "deploy.sh còn `up -d ... nginx` trực tiếp; việc khởi động nginx thuộc "
        "về nginx-apply.sh (thử trước, thay sau)"
    )
    assert re.search(r"up -d[^\n]*--no-deps[^\n]*certbot", ma), (
        "`certbot` khai `depends_on: nginx` — thiếu `--no-deps` là Compose vẫn "
        "kéo nginx lên bất kể ta đã bỏ tên nginx khỏi dòng lệnh"
    )


def test_khong_force_recreate_container_dang_phuc_vu_khi_chua_kiem():
    """`--force-recreate nginx` phá last-good; chỉ được chạy SAU khi candidate đã đạt.

    Cờ nằm trong một mảng rồi mới ghép vào lệnh `up`, nên neo vào MỌI chỗ cờ ấy
    xuất hiện mà không phải của `nginx-candidate`. Điều kiện "chỉ khi ảnh khác"
    đo bằng lượt chạy thật: ca13, ca14.
    """
    ma = _ma_lenh(_APPLY)
    assert re.search(r"--force-recreate\s+nginx-candidate\b", ma), (
        "candidate PHẢI được dựng lại mỗi lần — nó là bản nháp"
    )
    chung_minh = ma.index("_ANH_DA_CHUNG_MINH=$(")
    cho_that = list(re.finditer(r"--force-recreate\b(?!\s+nginx-candidate\b)", ma))
    assert cho_that, "không thấy cờ ép dựng lại nginx đang phục vụ — guard đang xanh vô nghĩa"
    for m in cho_that:
        assert m.start() > chung_minh, (
            "`--force-recreate nginx` đứng TRƯỚC chỗ candidate được chứng minh: container "
            "đang phục vụ bị stop+remove khi cấu hình mới chưa được kiểm, không có đường lùi"
        )


def test_candidate_duoc_do_TRUOC_khi_dung_toi_container_that():
    """Thứ tự là toàn bộ giá trị của bản vá; đảo lại là mất sạch."""
    ma = _ma_lenh(_APPLY)
    vt_do_candidate = ma.index("nginx-verify.sh")
    # Neo vào ĐÚNG lệnh khởi động container ĐANG PHỤC VỤ, không phải bất kỳ
    # `--profile production up -d` nào: nhịp 0 cũng `up -d` nhưng chỉ để dựng
    # backend/frontend, và neo vào nó thì test đỏ oan.
    khoi_dong_that = re.search(r"up -d[^\n]*[^-]nginx;", ma)
    assert khoi_dong_that, "không thấy lệnh khởi động container nginx đang phục vụ"
    assert vt_do_candidate < khoi_dong_that.start(), (
        "container đang phục vụ bị đụng tới TRƯỚC khi candidate được đo"
    )


def test_apply_do_lai_tren_chinh_container_dang_phuc_vu():
    """Candidate đạt không chứng minh container THẬT đã nhận cấu hình ấy."""
    assert _ma_lenh(_APPLY).count("nginx-verify.sh") >= 2, (
        "phải đo hai lần: trên candidate, rồi trên chính container đang phục vụ"
    )


def test_verify_do_bang_SNI_that_va_cham_ca_hai_upstream():
    ma = _ma_lenh(_VERIFY)
    assert "--resolve" in ma, "phải dùng `curl --resolve` (SNI đúng)"
    assert "Host:" not in ma, (
        "đặt Host thủ công tới 127.0.0.1 là tái tạo đúng phép đo sai của cutover"
    )
    assert "/login" in ma, "phải chạm một route đi FRONTEND"
    assert "/api/" in ma, "phải chạm một route đi BACKEND"
    assert "khong-thuoc-ve.invalid" in ma, "phải chứng minh SNI lạ bị từ chối"
    assert "acme-challenge" in ma, (
        "phải chứng minh đường ACME còn sống — mất nó thì certbot gia hạn hỏng "
        "ÂM THẦM và chứng thư chỉ chết vào ngày hết hạn"
    )


def test_vong_cho_nhan_ra_container_da_chet():
    """Vòng chờ cũ chỉ thoát sớm ở đúng chữ `unhealthy`.

    nginx chết lúc nạp config thì container `exited`/`restarting` và
    `docker inspect` trả rỗng hoặc `starting` — nên nó chờ đủ ~120 giây với
    site đã chết rồi báo một câu vô nghĩa là `khong-doc-duoc`. Đo lại sau bản
    vá: ca DOMAIN rỗng báo hỏng sau 4 giây.
    """
    ma = _ma_lenh(_APPLY)
    assert "exited" in ma and "restarting" in ma, (
        "vòng chờ không nhận ra container đã dừng / đang quay vòng"
    )


# ---------------------------------------------------------------------------
# Cổng NỘI DUNG + cổng ĐỒNG NHẤT — `nginx-apply.sh` KHÔNG BUILD GÌ CẢ
# ---------------------------------------------------------------------------
# Khoảng trống được đóng ở đây:
#
#   `--profile candidate up -d --no-deps --force-recreate nginx-candidate` thay
#   CONTAINER chứ không thay IMAGE, và `nginx` với `nginx-candidate` dùng chung
#   đúng một tag (`qlts-nginx:local`, anchor `x-nginx-base`). Nên chuỗi
#       sửa nginx/templates/*  →  bash scripts/nginx-apply.sh <domain>
#   cho ra một candidate dựng từ ảnh CŨ: healthcheck xanh, cả sáu phép kiểm của
#   `nginx-verify.sh` xanh (ảnh cũ phục vụ tốt — ĐÓ CHÍNH LÀ VẤN ĐỀ), rồi script
#   in "cấu hình mới đã được áp". Đường deploy chính build ở `scripts/deploy.sh`
#   Step 7 nên không dính; `scripts/setup-ssl.sh` và mọi lần gõ tay theo runbook
#   thì có.
#
# Phép đo HÀNH VI không thể thấy ca này — nên cổng phải so NỘI DUNG, và phải so
# ở tầng mà `COPY` đặt tệp xuống (trước render). `envsubst` của entrypoint biến
# `/etc/nginx/templates/*.template` thành `/etc/nginx/conf.d/*`, nên so byte ở
# tầng `conf.d` là không thể; ở tầng `/etc/nginx/templates/` thì `COPY` là phép
# chép NGUYÊN BYTE.


def test_cong_noi_dung_chay_TRUOC_phep_do_hanh_vi():
    ma = _ma_lenh(_APPLY)
    assert "_cong_noi_dung" in ma, (
        "scripts/nginx-apply.sh không có cổng đối chiếu nội dung — sửa template "
        "mà quên build thì script vẫn in 'cấu hình mới đã được áp'"
    )
    vt_cong = ma.index('_cong_noi_dung "$_CID_CANDIDATE"')
    vt_do = ma.index("nginx-verify.sh")
    assert vt_cong < vt_do, (
        "cổng nội dung phải chạy TRƯỚC nginx-verify.sh: ca 'chưa build' là ca mà "
        "phép đo hành vi luôn xanh, nên để sau là đốt phép đo rồi mới báo sai chỗ"
    )


def test_cong_dong_nhat_ghim_image_id_bat_bien():
    """`{{.Config.Image}}` là TÊN:TAG — hai service dùng chung một tag."""
    ma = _ma_lenh(_APPLY)
    assert "{{.Image}}" in ma, (
        "cổng đồng nhất phải đọc `docker inspect -f '{{.Image}}'` (sha256 bất biến)"
    )
    assert "{{.Config.Image}}" not in ma, (
        "`{{.Config.Image}}` trả về `qlts-nginx:local` cho CẢ HAI service, nên "
        "phép so luôn khớp kể cả khi `up -d` không recreate gì"
    )
    assert re.search(r"_ANH_DANG_PHUC_VU.*!=.*_ANH_DA_CHUNG_MINH|"
                     r"_ANH_DA_CHUNG_MINH.*!=.*_ANH_DANG_PHUC_VU", ma), (
        "không thấy phép so image id của nginx sau cutover với image id của "
        "candidate đã được chứng minh"
    )


def test_bang_doi_chieu_suy_tu_dockerfile_chu_khong_chep_tay():
    """Chép tay một bảng thứ hai là mở đường cho nó trôi (CLAUDE.md §6)."""
    ma = _ma_lenh(_APPLY)
    assert "nginx/Dockerfile" in ma, (
        "cổng nội dung phải suy danh sách tệp TỪ `nginx/Dockerfile`; một bảng "
        "chép tay sẽ canh hụt đúng tệp mà `COPY` mới thêm"
    )


def test_tap_anh_nen_suy_tu_FROM_chu_khong_chep_tay():
    """Danh sách script của ảnh nền KHÔNG được đóng cứng trong script.

    Bốn script ấy đổi theo mỗi lần nâng `nginx:<ver>`-alpine; một danh sách chép
    tay sẽ im lặng sai ngay lần nâng đầu tiên. Cách duy nhất còn đúng về sau là
    hỏi CHÍNH ảnh nền, và suy tên ảnh nền từ dòng `FROM` của cùng Dockerfile.
    """
    ma = _ma_lenh(_APPLY)
    assert "_anh_nen" in ma and "FROM" in ma, (
        "cổng chiều ngược phải suy ảnh nền từ dòng `FROM` của nginx/Dockerfile"
    )
    assert "docker image inspect" in ma, (
        "phải hỏi `docker image inspect` trước khi `docker run` ảnh nền — nếu "
        "không, một tag vắng mặt sẽ khiến cổng đi KÉO TỪ MẠNG giữa lúc deploy"
    )
    for ten in ("10-listen-on-ipv6", "15-local-resolvers", "20-envsubst", "30-tune-worker"):
        assert ten not in ma, (
            f"script đóng cứng tên tệp của ảnh nền ('{ten}') — danh sách ấy sẽ "
            "trôi ngay lần nâng nginx kế tiếp"
        )


def test_cong_noi_dung_di_CA_HAI_CHIEU():
    """Chiều xuôi chỉ duyệt tệp CÒN tồn tại ở nguồn ⇒ mù với tệp đã bị xoá."""
    ma = _ma_lenh(_APPLY)
    assert "MỒ CÔI" in ma, (
        "không thấy nhánh chiều ngược (ảnh → nguồn): một template bị xoá khỏi "
        "cây mà còn trong ảnh vẫn được envsubst render và nginx include"
    )
    assert "_MOC_LIET_KE" in ma, (
        "phép liệt kê phải kết bằng một mốc — đầu ra cụt mà rc=0 trông y hệt "
        "một danh sách sạch"
    )


def test_tap_thu_muc_soi_KHONG_CO_LAI_khi_mot_COPY_bien_mat():
    """Suy tập thư mục CHỈ từ Dockerfile hiện tại là một điểm mù.

    Xoá hẳn một dòng `COPY` thì thư mục đích của nó rơi khỏi tập soi, và tệp cũ
    trong ảnh (chưa dựng lại) vẫn được entrypoint render/thi hành. Tập phải là
    HỢP với thư mục đọc từ lịch sử build của chính ảnh đang chạy.
    """
    ma = _ma_lenh(_APPLY)
    assert "docker history" in ma, (
        "cổng không đọc lịch sử build của ảnh ⇒ không lấy lại được tập thư mục "
        "của một `COPY` vừa bị xoá khỏi Dockerfile"
    )
    assert "_dich_copy_trong_lich_su" in ma
    for duong in ("/etc/nginx/templates", "/docker-entrypoint.d"):
        assert f'"{duong}"' not in ma and f"'{duong}'" not in ma, (
            f"đóng cứng thư mục runtime '{duong}' trong script — tập thư mục "
            "phải suy ra, không chép tay"
        )


def test_ADD_bi_tu_choi_vi_cong_khong_mo_hinh_hoa_duoc():
    """`ADD` ghi vào ảnh y như `COPY`; bỏ qua im lặng là một đường vòng."""
    ma = _ma_lenh(_APPLY)
    assert re.search(r"ADD\[\[:space:\]\]|ADD\[\[:space:", ma) or "lệnh ADD" in ma, (
        "cổng không từ chối `ADD` — một `ADD templates/ …` sẽ đi vòng qua toàn "
        "bộ phép đối chiếu mà không ai thấy"
    )


# --- Ba ca kiểm chạy thật, với `docker` GIẢ --------------------------------
# Không đụng nginx thật, không build gì: stub chỉ hiểu đúng những lệnh mà
# `nginx-apply.sh` + `nginx-verify.sh` gọi, và mọi hành vi được lái bằng biến
# môi trường — nên MỖI CA VI PHẠM ĐÚNG MỘT BẤT BIẾN (CLAUDE.md §3).

# Mốc kết của phép liệt kê. ĐỌC TỪ chính `scripts/nginx-apply.sh`: chép tay một
# bản thứ hai ở đây thì ngày script đổi mốc, stub sẽ lặng lẽ trả một danh sách
# mà script coi là CỤT — và mọi ca full-run đỏ vì một lý do không ai đoán ra.
_m_moc = re.search(r"^_MOC_LIET_KE='([^']+)'", _ma_lenh(_APPLY), re.M)
assert _m_moc, "không đọc được `_MOC_LIET_KE` từ scripts/nginx-apply.sh"
_MOC_LIET_KE_STUB = _m_moc.group(1)


# --- LÕI dùng chung của hai `docker` GIẢ -----------------------------------
# Đoạn bash dưới đây mô hình hoá ĐÚNG những lệnh mà cổng NỘI DUNG (G1) và cổng
# ĐỒNG NHẤT (G2) của `scripts/nginx-apply.sh` gọi: `inspect -f {{.Image}}`,
# `image inspect`, `history`, `exec … sha256sum`, `exec … sh -c 'find …'`, và
# `run … __QLTS_HET__` trên ảnh nền.
#
# Vì sao MỘT bản: `nginx-apply.sh` nay có HAI người gọi được kiểm ở tệp này —
# các ca chạy thẳng script (`_chay_apply`) và các ca chạy trọn `setup-ssl.sh`
# (`_chay_setup_ssl`, Step 5 gọi thật sang nginx-apply). Hai bản mô phỏng sẽ
# trôi khỏi nhau, và bản KHÔNG có ca đối chứng sẽ trôi trước (CLAUDE.md §7).
#
# Hàm chỉ `exit` khi nó thật sự mô hình hoá được lệnh; mọi thứ khác rơi xuống
# phần THÂN riêng của từng sân khấu (ngữ nghĩa `compose ps`, các cần gạt
# build/pull/certbot) — những thứ vốn khác nhau và phải khác nhau.
_LOI_STUB_ANH = r"""
_qlts_mo_hinh_anh() {
  local _cid_ngx="${STUB_CID_NGINX:-ngx22222}"
  local _fmt _cid _a _last _p _f _d _t
  case "${1:-}" in
  inspect)
    shift
    _fmt=""; _cid=""
    while [ $# -gt 0 ]; do
      case "$1" in
        -f|--format) _fmt="$2"; shift 2 ;;
        *) _cid="$1"; shift ;;
      esac
    done
    case "$_fmt" in
      *index*IPAddress*)  echo "172.30.0.9" ;;
      *Networks*)         echo "qltsstub_default" ;;
      *State.Status*)     echo "${STUB_STATUS:-running}" ;;
      *State.Health*)     echo "${STUB_HEALTH:-healthy}" ;;
      *State.Running*)    echo "${STUB_RUNNING:-true}" ;;
      *State.ExitCode*)   echo "0" ;;
      *Config.Image*)     echo "qlts-nginx:local" ;;
      *Config.Env*)
        # `STUB_BIEN_CANDIDATE` / `STUB_BIEN_NGINX`: env của container, mỗi dòng MỘT biến dạng JSON; RỖNG = đọc
        # không ra gì. Khuôn không gọi `json` thì in thô như Docker: giá trị nhiều dòng thành nhiều dòng.
        # Mặc định hai bên CÙNG biến nhưng KHÁC thứ tự: Compose không giữ thứ tự env.
        _d='@BIEN@'; _t='@BIEN_NGUOC@'
        if [ "$_cid" = "$_cid_ngx" ]; then _d="${STUB_BIEN_NGINX-$_t}"; else _d="${STUB_BIEN_CANDIDATE-$_d}"; fi
        case "$_fmt" in
          *json*) printf '%s\n' "$_d" ;;
          *) printf '%b\n' "$(printf '%s\n' "$_d" | sed 's/^"//; s/"$//')" ;;
        esac
        ;;
      *.Image*)
        if [ "$_cid" = "$_cid_ngx" ]; then
          # `STUB_ANH_NGINX_SAU_DUNG_LAI`: ảnh của nginx SAU `up --force-recreate nginx`.
          if [ -n "${STUB_ANH_NGINX_SAU_DUNG_LAI:-}" ] && [ -e "${QLTS_STUB_LOG:-/khong-co}.nginx-dung-lai" ]; then
            printf '%s\n' "$STUB_ANH_NGINX_SAU_DUNG_LAI"
            exit 0
          fi
          [ -n "${STUB_ANH_NGINX+x}" ] || exit "${STUB_INSPECT_ANH_RC:-0}"
          printf '%s\n' "$STUB_ANH_NGINX"
        else
          [ -n "${STUB_ANH_CANDIDATE+x}" ] || exit "${STUB_INSPECT_ANH_RC:-0}"
          printf '%s\n' "$STUB_ANH_CANDIDATE"
        fi
        ;;
    esac
    exit 0 ;;
  image)
    for _a in "$@"; do _last="$_a"; done
    case "$_last" in
      qlts-nginx:local|qlts-nginx:truoc-ghim-*)
        # Tag mà `up` phân giải. `STUB_ANH_LOCAL`: mặc định = ảnh của candidate (chưa ai đổi tag);
        # `STUB_ANH_LOCAL_LOI`: thông điệp lỗi của docker, rc 1.
        [ -z "${STUB_ANH_LOCAL_LOI:-}" ] || { printf '%s\n' "$STUB_ANH_LOCAL_LOI" >&2; exit 1; }
        printf '%s\n' "${STUB_ANH_LOCAL:-${STUB_ANH_CANDIDATE:-}}"
        exit 0 ;;
      qlts-nginx:*)   # ảnh ghim của bản lùi
        printf '%s\n' "${STUB_ANH_GHIM:-}"
        exit 0 ;;
    esac
    # `STUB_NEN_CO_RA` / `STUB_NEN_CO_LOI`: thứ `image inspect` ảnh nền in ra
    # stdout / stderr TRƯỚC mã thoát `STUB_NEN_CO_RC` — dựng ca "No such image"
    # (vắng) tách khỏi lỗi Docker khác, kể cả lỗi mà VẪN in một ID trông hợp lệ.
    [ -z "${STUB_NEN_CO_RA:-}" ] || printf '%s\n' "$STUB_NEN_CO_RA"
    [ -z "${STUB_NEN_CO_LOI:-}" ] || printf '%s\n' "$STUB_NEN_CO_LOI" >&2
    exit "${STUB_NEN_CO_RC:-0}" ;;
  history)
    # history --no-trunc --format '{{.CreatedBy}}' <ảnh>
    for _a in "$@"; do _last="$_a"; done
    if [ "$_last" = "${STUB_NEN_REF:?stub thiếu STUB_NEN_REF}" ]; then
      [ "${STUB_LS_NEN_RC:-0}" = "0" ] || exit "${STUB_LS_NEN_RC}"
      cat "${STUB_LS_NEN:?}"
    else
      [ "${STUB_LS_ANH_RC:-0}" = "0" ] || exit "${STUB_LS_ANH_RC}"
      cat "${STUB_LS_ANH:?}"
    fi
    exit 0 ;;
  exec)
    shift
    _cid="$1"; shift
    case "${1:-}" in
      sha256sum)
        _p="$2"
        [ "${STUB_EXEC_RC:-0}" = "0" ] || exit "${STUB_EXEC_RC}"
        _f="${STUB_ANH_TREE:?stub thiếu STUB_ANH_TREE}$_p"
        [ -f "$_f" ] || exit 1
        printf '%s  %s\n' "$(sha256sum "$_f" | cut -d' ' -f1)" "$_p"
        exit 0 ;;
      sh)
        [ "${STUB_LIET_KE_RC:-0}" = "0" ] || exit "${STUB_LIET_KE_RC}"
        # Câu hỏi "ảnh có tệp này không": chạy chính câu ấy trên cây ảnh.
        case "$3" in *thieu*) sh -c "$3" sh "${STUB_ANH_TREE:?}$5"; exit ;; esac
        shift 3
        shift
        for _d in "$@"; do
          find "${STUB_ANH_TREE:?}$_d" -type f 2>/dev/null | sed "s#^${STUB_ANH_TREE}##"
        done
        [ "${STUB_LIET_KE_KHONG_MOC:-0}" = "1" ] || echo "@MOC@"
        exit 0 ;;
      *) exit 1 ;;
    esac
    ;;
  run)
    if printf '%s' "$*" | grep -q '@MOC@'; then
      [ "${STUB_NEN_RC:-0}" = "0" ] || exit "${STUB_NEN_RC}"
      for _t in ${STUB_NEN_TEP:-}; do echo "$_t"; done
      # `STUB_NEN_DEM_BYTE`: đệm thêm N byte tên tệp của ảnh nền SAU các tệp thật
      # (F36 vòng 5 — danh sách ảnh nền dài: `printf … | grep -q` nhận SIGPIPE).
      if [ -n "${STUB_NEN_DEM_BYTE:-}" ]; then
        yes /usr/share/nginx/dem/tep-dem | head -c "$STUB_NEN_DEM_BYTE"
        echo
      fi
      [ "${STUB_NEN_KHONG_MOC:-0}" = "1" ] || echo "@MOC@"
      exit 0
    fi
    # Container chỉ để đọc một ảnh (`--so-anh`). `STUB_SO_RC`: không tạo được nó.
    case " $* " in
      *" --entrypoint sleep "*) [ "${STUB_SO_RC:-0}" = "0" ] || exit "$STUB_SO_RC"; echo so333333; exit 0 ;;
    esac
    # Ba đầu dò token của `nginx-verify.sh` (V6) truyền `-e UA_P=… -e GIA_P=…`
    # (P = đường dẫn, Q = query, R = Referer) và đầu dò query thường N17.04
    # truyền `-e UA_N=… -e GIA_S=… -e GIA_T=…` (S = query của request, T = query
    # của Referer): ghi lại để `docker logs` giả bên dưới trả đúng dòng access
    # log của từng request.
    if [ -n "${QLTS_STUB_LOG:-}" ]; then
      for _a in "$@"; do
        case "$_a" in
          UA_[PQRN]=*|GIA_[PQRST]=*) printf '%s\n' "${_a#*=}" > "$QLTS_STUB_LOG.${_a%%=*}" ;;
          # Referer của đầu dò N17.04 mang `https://$DOMAIN/…` và verify kiểm dấu che
          # theo ĐÚNG domain ấy ⇒ stub dựng dòng log bằng domain mà verify truyền vào,
          # không chép cứng (sân khấu setup-ssl dùng `vi-du.test`, không phải `nginx-test.local`).
          DOMAIN=*) printf '%s\n' "${_a#*=}" > "$QLTS_STUB_LOG.DOMAIN" ;;
          # Giao thức MỘT đầu dò của bản verify trước (6c607c41: `-e UA=… -e GIA=…`) —
          # giữ để lượt đỏ-trước chạy bản cũ trên CÙNG stub: đỏ đúng ở vế F36, không đỏ
          # dây chuyền vì stub đổi giao thức. Bản mới không bao giờ truyền `UA=`.
          UA=*|GIA=*) printf '%s\n' "${_a#*=}" > "$QLTS_STUB_LOG.${_a%%=*}" ;;
        esac
      done
    fi
    exit "${STUB_RUN_RC:-0}" ;;
  logs)
    # Access log giả của container được đo. `STUB_LOG_TOKEN`:
    #   che (mặc định) — mỗi đầu dò một dòng, token đã che;
    #   rong           — không dòng nào (như `access_log off`);
    #   lo             — mọi dòng mang token giả THÔ (khuôn log ghi `$request` thô);
    #   lo_query       — chỉ đầu dò query lộ, hai đầu dò kia che đúng;
    #   thieu_referer  — thiếu đúng dòng của đầu dò Referer;
    #   lo_som_dem_4mib — dòng đầu dò đường dẫn VỪA mang <redacted> VỪA còn token
    #                    THÔ, phía sau ĐỆM 4 MiB (F36 vòng 5: `printf … | grep -q`
    #                    dưới pipefail nhận SIGPIPE ⇒ báo nhầm "không lộ").
    # `STUB_LOG_RC`: mã thoát của `docker logs` SAU KHI đã in (nguồn lỗi có đầu ra).
    _d="${QLTS_STUB_LOG:-/khong-co}"
    _m="${STUB_LOG_TOKEN:-che}"
    for _k in P Q R ""; do   # "" = giao thức một đầu dò của bản cũ (tệp .UA / .GIA)
      _ua=$(cat "$_d.UA${_k:+_$_k}" 2>/dev/null || true)
      _gia=$(cat "$_d.GIA${_k:+_$_k}" 2>/dev/null || true)
      [ -n "$_ua" ] || continue
      [ "$_m" = "rong" ] && continue
      [ "$_m" = "thieu_referer" ] && [ "$_k" = "R" ] && continue
      if [ "$_m" = "lo_som_dem_4mib" ] && [ "$_k" = "P" ]; then
        printf '172.30.0.10 - - [01/Jan/2026:00:00:00 +0000] "GET /confirm/<redacted>?token=%s HTTP/1.1" 200 0 "-" "%s" "-"\n' "$_gia" "$_ua"
        yes '172.30.0.11 - - [01/Jan/2026:00:00:00 +0000] "GET /static/dem HTTP/1.1" 200 0 "-" "dem" "-"' | head -c 4194304
        echo
        continue
      fi
      if [ "$_m" = "lo" ] || { [ "$_m" = "lo_query" ] && [ "$_k" = "Q" ]; }; then
        printf '172.30.0.10 - - [01/Jan/2026:00:00:00 +0000] "GET /x?token=%s HTTP/1.1" 200 0 "-" "%s" "-"\n' "$_gia" "$_ua"
      else
        printf '172.30.0.10 - - [01/Jan/2026:00:00:00 +0000] "GET /confirm/<redacted> HTTP/1.1" 200 0 "https://nginx-test.local/magic-link/withdraw/<redacted>" "%s" "-"\n' "$_ua"
      fi
    done
    # Đầu dò query thường N17.04 (MỘT request, HAI vị trí). `STUB_LOG_TOKEN`:
    #   che (mặc định) / lo_query / thieu_referer / lo_som_dem_4mib — hai vị trí
    #                    đã che: `/api/leads?<redacted>` + Referer `…/leads?<redacted>`;
    #   rong, thieu_n17 — không dòng;
    #   lo, lo_n17      — cả hai vị trí THÔ (lo_n17 = cấu hình CHỈ che token, trước N17.04);
    #   lo_n17_referer  — chỉ Referer thô;
    #   n17_referer_khong_dau — Referer bị bỏ query (không lộ, KHÔNG có `?<redacted>`
    #                    của Referer) trong khi request vẫn mang `?<redacted>`.
    _ua=$(cat "$_d.UA_N" 2>/dev/null || true)
    if [ -n "$_ua" ] && [ "$_m" != "rong" ] && [ "$_m" != "thieu_n17" ]; then
      _s=$(cat "$_d.GIA_S" 2>/dev/null || true)
      _t=$(cat "$_d.GIA_T" 2>/dev/null || true)
      _dm=$(cat "$_d.DOMAIN" 2>/dev/null || true)   # rỗng ⇒ dòng sai domain ⇒ verify ĐỎ (không đoán)
      case "$_m" in
        lo|lo_n17)       _rq="/api/leads?search=$_s";  _rf="https://$_dm/leads?q=$_t" ;;
        lo_n17_referer)  _rq="/api/leads?<redacted>";  _rf="https://$_dm/leads?q=$_t" ;;
        n17_referer_khong_dau) _rq="/api/leads?<redacted>"; _rf="https://$_dm/leads" ;;
        *)               _rq="/api/leads?<redacted>";  _rf="https://$_dm/leads?<redacted>" ;;
      esac
      printf '172.30.0.10 - - [01/Jan/2026:00:00:00 +0000] "GET %s HTTP/1.1" 401 0 "%s" "%s" "-"\n' "$_rq" "$_rf" "$_ua"
    fi
    exit "${STUB_LOG_RC:-0}" ;;
  esac
}
"""

# Đầu tệp chung: MỘT dòng nhật ký, tiền tố cấu hình được.
#
# Hai sân khấu đọc nhật ký theo hai định dạng đã có sẵn assertion bám vào —
# `_chay_apply` đọc các dòng `docker …`, còn `_lat_lenh_compose`/`_vt_lenh` của
# nhóm setup-ssl đọc các dòng KHÔNG tiền tố (`compose …`). Nên tiền tố là tham
# số, chứ không phải cái cớ để đi sửa hàng loạt assertion cho khớp stub.
#
# Xuống dòng trong argv bị ÉP thành khoảng trắng: `nginx-verify.sh` truyền cả
# một script `sh -c '...'` nhiều dòng làm tham số, và nếu ghi nguyên văn thì
# MỘT lệnh hoá ra ba chục dòng nhật ký — mọi phép so VỊ TRÍ sẽ lệch theo.
_DAU_STUB_DOCKER = r"""#!/usr/bin/env bash
_L="${QLTS_STUB_LOG:-/dev/null}"
printf '%s\n' "@TIEN_TO@${*//$'\n'/ }" >> "$_L"
"""


_BIEN_NGINX_GIA = [
    "DOMAIN=nginx-test.local",
    "NGINX_ADMISSION_FROZEN=false",
    "SOCKET_PROXY_KEY=khoa-gia-cua-stub",
]


def _bien_dang_json(bien) -> str:
    """Như `docker inspect -f '{{range .Config.Env}}{{json .}}{{println}}{{end}}'` in ra."""
    return "\n".join(json.dumps(b, ensure_ascii=False) for b in bien)


def _bien_nginx_gia(**doi: str | None) -> str:
    """`_BIEN_NGINX_GIA` với vài biến đổi giá trị; `None` = bỏ hẳn biến ấy."""
    bien = {**dict(d.split("=", 1) for d in _BIEN_NGINX_GIA), **doi}
    return _bien_dang_json(f"{t}={v}" for t, v in bien.items() if v is not None)


def _ma_stub_docker(tien_to: str, than: str) -> str:
    """Ghép một `docker` giả: nhật ký + LÕI G1/G2 dùng chung + thân riêng."""
    return (
        _DAU_STUB_DOCKER.replace("@TIEN_TO@", tien_to)
        + _LOI_STUB_ANH.replace("@MOC@", _MOC_LIET_KE_STUB)
        .replace("@BIEN@", _bien_dang_json(_BIEN_NGINX_GIA))
        .replace("@BIEN_NGUOC@", _bien_dang_json(reversed(_BIEN_NGINX_GIA)))
        + '_qlts_mo_hinh_anh "$@"\n'
        + than
    )


# Thân RIÊNG của sân khấu `nginx-apply.sh` chạy thẳng: ngữ nghĩa `compose ps`
# đơn giản (candidate và nginx luôn tồn tại), mọi lệnh compose khác lái bằng
# `STUB_COMPOSE_RC`.
_THAN_STUB_NGX = r"""
_cid_cand="${STUB_CID_CANDIDATE:-cand1111}"
_cid_ngx="${STUB_CID_NGINX:-ngx22222}"
case "${1:-}" in
  compose)
    shift
    _sub=""; _args=()
    while [ $# -gt 0 ]; do
      case "$1" in
        -f|--env-file|-p|--profile) shift 2; continue ;;
        -*) shift; continue ;;
        *) _sub="$1"; shift; _args=("$@"); break ;;
      esac
    done
    case "$_sub" in
      ps)
        _svc=""
        for _a in "${_args[@]}"; do case "$_a" in -*) ;; *) _svc="$_a" ;; esac; done
        case "$_svc" in
          nginx-candidate) echo "$_cid_cand" ;;
          nginx)
            [ "${STUB_PS_NGINX_RC:-0}" = "0" ] || exit "$STUB_PS_NGINX_RC"
            # `STUB_NGINX_TRUOC_UP`: container nginx TRƯỚC lần `up` đầu — `chua-co` (VPS mới) hoặc
            # `da-dung` (setup-ssl.sh dừng nó để nhường cổng 80; chỉ `ps -a` mới thấy).
            if [ ! -e "${QLTS_STUB_LOG:?}.nginx-da-up" ]; then
              case "${STUB_NGINX_TRUOC_UP:-dang-chay}: ${_args[*]} " in
                chua-co:*) exit 0 ;;
                *" -aq "*) ;;
                da-dung:*) exit 0 ;;
              esac
            fi
            echo "$_cid_ngx" ;;
        esac
        exit 0 ;;
      up)
        case " ${_args[*]} " in
          *" nginx "*)
            : > "${QLTS_STUB_LOG:?}.nginx-da-up"
            case " ${_args[*]} " in *" --force-recreate "*) : > "$QLTS_STUB_LOG.nginx-dung-lai" ;; esac ;;
        esac
        exit "${STUB_COMPOSE_RC:-0}" ;;
      *) exit "${STUB_COMPOSE_RC:-0}" ;;
    esac
    ;;
esac
exit 0
"""

_STUB_DOCKER_NGX = _ma_stub_docker("docker ", _THAN_STUB_NGX)

# Ảnh sha256 giả — chỉ cần ĐÚNG DẠNG, vì đó chính là thứ cổng đồng nhất thẩm định.
_ANH_A = "sha256:" + "1" * 64
_ANH_B = "sha256:" + "2" * 64

# Bảng COPY KỲ VỌNG, khai tường minh ở đây để đối chiếu với bảng mà
# `nginx-apply.sh` TỰ SUY từ `nginx/Dockerfile`. Hai bản này CỐ Ý độc lập: bản
# trong script là thứ chạy thật, bản ở đây là thứ ta khẳng định nó phải ra.
_DUONG_TRONG_ANH = {
    "nginx.conf": "/etc/nginx/nginx.conf",
    "templates/default.conf.template": "/etc/nginx/templates/default.conf.template",
    "bootstrap/nginx.conf": "/etc/nginx/nginx-bootstrap.conf",
    "bootstrap/default.conf.template":
        "/etc/nginx/templates-bootstrap/default.conf.template",
    "docker-entrypoint.d/10-qlts-kiem-bien.sh":
        "/docker-entrypoint.d/10-qlts-kiem-bien.sh",
    "docker-entrypoint.d/25-qlts-kiem-ban-render.sh":
        "/docker-entrypoint.d/25-qlts-kiem-ban-render.sh",
}

# Tệp của ẢNH NỀN `nginx:1.27-alpine` trong các thư mục đích — ĐO THẬT
# (`docker run --rm --entrypoint sh nginx:1.27-alpine -c 'find …'`, 22-09-2026),
# không đoán theo tên: hai trong bốn cái tên không phải thứ người ta hay đoán
# (`15-local-resolvers.envsh` chứ không phải `.sh`; `10-listen-on-ipv6-by-default.sh`
# chứ không phải `10-listen-on-ipv6-on-ipv4.sh`). `/etc/nginx/templates` và
# `/etc/nginx/templates-bootstrap` KHÔNG tồn tại trong ảnh nền — cũng đã đo.
_TEP_ANH_NEN = [
    "/docker-entrypoint.d/10-listen-on-ipv6-by-default.sh",
    "/docker-entrypoint.d/15-local-resolvers.envsh",
    "/docker-entrypoint.d/20-envsubst-on-templates.sh",
    "/docker-entrypoint.d/30-tune-worker-processes.sh",
]

# Đuôi lịch sử của ảnh nền. Không cần giống `nginx:1.27-alpine` từng dòng — thứ
# ca kiểm đo là HỢP ĐỒNG: đuôi phải trùng khít, phần đầu là của QLTS. Cố ý có một
# `COPY … /` để chứng minh cổng không đi quét cả gốc hệ tệp.
_LICH_SU_NEN = [
    'CMD ["nginx" "-g" "daemon off;"]',
    'ENTRYPOINT ["/docker-entrypoint.sh"]',
    "COPY 20-envsubst-on-templates.sh /docker-entrypoint.d # buildkit",
    "COPY docker-entrypoint.sh / # buildkit",
    "ADD alpine-minirootfs.tar.gz / # buildkit",
]

_bo_qua_neu_khong_chay_duoc_bash = pytest.mark.skipif(
    _BASH is None or shutil.which("sha256sum") is None,
    reason="cần bash chạy được và `sha256sum` để thi hành thật scripts/nginx-apply.sh",
)


def _from_cua(dockerfile: Path) -> str:
    dong = [
        d.strip() for d in _doc(dockerfile).splitlines()
        if d.strip().upper().startswith("FROM ")
    ]
    assert len(dong) == 1, f"{dockerfile} phải có đúng MỘT dòng FROM; thấy {len(dong)}"
    return dong[0].split()[1]


def _dung_cay_anh(
    goc_nginx: Path, san: Path, them: dict[str, str] | None = None
) -> Path:
    """Cây "ảnh" phản chiếu đường dẫn TUYỆT ĐỐI trong container, dựng từ
    `goc_nginx` theo đúng bảng `_DUONG_TRONG_ANH`.

    ``them``: các tệp PHỤ được tạo ở NGUỒN rồi chụp vào ảnh — để ca "xoá khỏi
    nguồn, giữ trong ảnh" có thứ để xoá mà không phải đụng template thật. Chỉ
    sân khấu sao chép cây nguồn mới được truyền tham số này.

    Cây ảnh CỐ Ý mang cả bốn tệp của ảnh nền: thiếu chúng thì phép trừ tập nền
    không bao giờ được thi hành, và ca đối chứng sẽ xanh vì một lý do sai.
    """
    anh = san / "anh"
    ban_do = dict(_DUONG_TRONG_ANH)
    for rel, dich in (them or {}).items():
        (goc_nginx / rel).parent.mkdir(parents=True, exist_ok=True)
        (goc_nginx / rel).write_text(
            f"# tệp phụ của ca kiểm: {rel}\n", encoding="utf-8", newline="\n"
        )
        ban_do[rel] = dich
    for nguon, dich in ban_do.items():
        d = anh / dich.lstrip("/")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(goc_nginx / nguon, d)
    for dich in _TEP_ANH_NEN:
        d = anh / dich.lstrip("/")
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text("# script cua anh nen\n", encoding="utf-8", newline="\n")
    return anh


def _ghi_lich_su_anh(goc_nginx: Path, san: Path) -> None:
    """Lịch sử build giả, đúng hình dạng `docker history --format '{{.CreatedBy}}'`
    (mới nhất TRƯỚC, phần của ảnh nền nằm ở ĐUÔI).

    Sinh từ chính Dockerfile của sân khấu, nên nó phản ánh "ảnh đã được dựng từ
    Dockerfile lúc này" — ca kiểm nào sửa Dockerfile SAU khi dựng sân khấu sẽ
    tạo đúng độ lệch cần đo.
    """
    (san / "lichsu-nen.txt").write_text(
        "\n".join(_LICH_SU_NEN) + "\n", encoding="utf-8", newline="\n"
    )
    dong_copy = [
        d.strip()
        for d in (goc_nginx / "Dockerfile").read_text(encoding="utf-8").splitlines()
        if d.strip().startswith("COPY ")
    ]
    rieng = (
        ["RUN /bin/sh -c chmod +x /docker-entrypoint.d/*.sh # buildkit"]
        + [f"{d} # buildkit" for d in reversed(dong_copy)]
        + ["RUN /bin/sh -c rm -f /etc/nginx/conf.d/*.conf # buildkit"]
    )
    (san / "lichsu-anh.txt").write_text(
        "\n".join(rieng + _LICH_SU_NEN) + "\n", encoding="utf-8", newline="\n"
    )


def _bien_mo_hinh_anh(goc_nginx: Path, san: Path) -> dict[str, str]:
    """Biến môi trường mà LÕI stub cần để mô hình hoá G1/G2.

    `STUB_NEN_REF` suy từ chính Dockerfile của sân khấu: đóng cứng
    `nginx:1.27-alpine` ở đây thì lần nâng nginx kế tiếp sẽ làm stub trả nhầm
    lịch sử mà không ai thấy.
    """
    return {
        "STUB_ANH_TREE": str(san / "anh").replace("\\", "/"),
        "STUB_NEN_TEP": " ".join(_TEP_ANH_NEN),
        "STUB_NEN_REF": _from_cua(goc_nginx / "Dockerfile"),
        "STUB_LS_NEN": str(san / "lichsu-nen.txt").replace("\\", "/"),
        "STUB_LS_ANH": str(san / "lichsu-anh.txt").replace("\\", "/"),
    }


def _san_khau_ngx(
    tmp_path: Path, them: dict[str, str] | None = None
) -> tuple[Path, Path]:
    """Sân khấu cô lập: bản sao `scripts/` + `nginx/`, `docker` giả, và một
    cây "ảnh" phản chiếu đường dẫn tuyệt đối trong container.
    """
    san = tmp_path / "san"
    repo = san / "repo"
    (san / "bin").mkdir(parents=True)
    shutil.copytree(_GOC / "scripts", repo / "scripts")
    shutil.copytree(_THU_MUC_NGINX, repo / "nginx")

    stub = san / "bin" / "docker"
    stub.write_text(_STUB_DOCKER_NGX, encoding="utf-8", newline="\n")
    stub.chmod(0o755)

    anh = _dung_cay_anh(repo / "nginx", san, them)
    _ghi_lich_su_anh(repo / "nginx", san)
    return repo, anh


def _chay_apply(repo: Path, anh: Path, *doi_so: str, **bien: str) -> subprocess.CompletedProcess:
    nhat_ky = repo.parent / "lenh.log"
    nhat_ky.write_text("", encoding="utf-8")
    moi_truong = {
        **os.environ,
        "MSYS_NO_PATHCONV": "1",
        "PATH": str(repo.parent / "bin") + os.pathsep + os.environ.get("PATH", ""),
        **_bien_mo_hinh_anh(repo / "nginx", anh.parent),
        "QLTS_STUB_LOG": str(nhat_ky).replace("\\", "/"),
        "QLTS_COMPOSE_ENV_FILE": "khong-ton-tai.env",
        **bien,
    }
    return subprocess.run(
        [_BASH, str(repo / "scripts" / "nginx-apply.sh"), *(doi_so or ("nginx-test.local",))],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=moi_truong, cwd=str(repo),
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_cong_noi_dung_ds_nen_dai_khong_bao_mo_coi_nham(tmp_path):
    """F36 vòng 5 (§6 ``nginx-apply.sh``): danh sách tệp ẢNH NỀN dài (đệm 4 MiB SAU các
    tệp thật) — tệp của ảnh nền nằm SỚM. ``printf … | grep -qxF`` dưới ``pipefail``:
    grep thoát ở dòng khớp, printf nhận SIGPIPE ⇒ "không khớp" ⇒ tệp ảnh nền bị báo
    nhầm là MỒ CÔI và cổng ĐỎ giả. Phép tìm đọc hết ⇒ cổng phải XANH như ca đối chứng."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
                     STUB_NEN_DEM_BYTE=str(4 * 1024 * 1024))
    assert kq.returncode == 0 and "MỒ CÔI" not in kq.stdout, (
        f"danh sách ảnh nền dài không được làm tệp ảnh nền thành MỒ CÔI:\n"
        f"{kq.stdout[-3000:]}\n{kq.stderr[-2000:]}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca2_anh_da_chua_template_moi_thi_XANH(tmp_path):
    """Ca ĐỐI CHỨNG. Thiếu nó thì mọi ca đỏ dưới đây có thể đỏ vì lý do khác.

    Khẳng định thêm: cổng đã soi ĐÚNG SÁU tệp mà `nginx/Dockerfile` COPY, ở
    đúng đường dẫn trong container — tức bảng script tự suy khớp bảng kỳ vọng.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    assert kq.returncode == 0, f"ca đối chứng phải XANH:\n{kq.stdout}\n{kq.stderr}"

    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    da_soi = {
        d.split("sha256sum ", 1)[1].strip()
        for d in nhat_ky.splitlines()
        if " exec " in d and "sha256sum " in d
    }
    assert da_soi == set(_DUONG_TRONG_ANH.values()), (
        "bảng mà nginx-apply.sh suy từ nginx/Dockerfile KHÔNG khớp bảng kỳ vọng.\n"
        f"  script soi : {sorted(da_soi)}\n"
        f"  kỳ vọng    : {sorted(_DUONG_TRONG_ANH.values())}"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca1_template_sua_ma_chua_build_thi_DO(tmp_path):
    """Bất biến: bản trong container PHẢI khớp nguồn sẽ được áp.

    Ảnh được chụp TRƯỚC, rồi nguồn trôi đi — đúng chuỗi "sửa template rồi chạy
    thẳng nginx-apply.sh". Mọi phép đo hành vi ở đây đều xanh (stub `docker run`
    trả 0), nên ca này CHỈ có thể đỏ vì cổng nội dung.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    t = repo / "nginx" / "templates" / "default.conf.template"
    t.write_text(_doc(t) + "\n# dòng mới chưa vào ảnh\n", encoding="utf-8", newline="")

    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"template đã trôi mà cổng vẫn XANH:\n{ra}"
    assert "LỆCH" in ra, f"không nói ra tệp nào lệch:\n{ra}"
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca3_khong_doc_duoc_checksum_thi_DO_chu_khong_phai_DAT(tmp_path):
    """Bất biến: lỗi ĐỌC không bao giờ được tính là "đạt" (fail-closed).

    `docker exec sha256sum` hỏng ⇒ phía container không có giá trị. Bản fail-open
    tự nhiên ("không đọc được thì không có gì để so") làm ca này xanh trong khi
    KHÔNG một tệp nào được đối chiếu.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_EXEC_RC="1",
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"không đọc được checksum mà cổng vẫn XANH:\n{ra}"
    assert "không đọc được checksum" in ra, f"thông điệp không nói đúng ca:\n{ra}"
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca6_template_xoa_khoi_nguon_ma_con_trong_anh_thi_DO(tmp_path):
    """Bất biến CHIỀU NGƯỢC: ảnh không được giữ tệp cấu hình QLTS đã bị xoá.

    Đây là ca mà chiều xuôi KHÔNG THỂ thấy: vòng duyệt đi qua các tệp còn tồn
    tại ở nguồn, nên một tệp đã xoá thì đơn giản là không được hỏi tới. Trong
    khi đó entrypoint vẫn envsubst nó thành `/etc/nginx/conf.d/*` và nginx vẫn
    `include`. Mọi phép đo hành vi vẫn xanh.
    """
    them = {"templates/mo-coi.conf.template": "/etc/nginx/templates/mo-coi.conf.template"}
    repo, anh = _san_khau_ngx(tmp_path, them=them)
    # Chụp ảnh xong mới xoá khỏi nguồn — đúng chuỗi "gỡ template rồi chạy thẳng".
    (repo / "nginx" / "templates" / "mo-coi.conf.template").unlink()

    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"tệp mồ côi trong ảnh mà cổng vẫn XANH:\n{ra}"
    assert "MỒ CÔI" in ra and "mo-coi.conf.template" in ra, (
        f"không nói ra tệp mồ côi nào:\n{ra}"
    )
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca9_xoa_HAN_mot_lenh_COPY_khoi_Dockerfile_thi_DO(tmp_path):
    """Bất biến: tập thư mục cần soi KHÔNG ĐƯỢC CO LẠI khi một `COPY` biến mất.

    Khác hẳn ca6. Ca6 xoá TỆP NGUỒN trong khi dòng `COPY templates/ …` vẫn còn,
    nên thư mục đích vẫn nằm trong tập soi. Ở đây xoá HẲN dòng `COPY` — thư mục
    đích rơi khỏi tập suy từ Dockerfile, và một cổng chỉ nhìn Dockerfile hiện
    tại sẽ KHÔNG BAO GIỜ nhìn vào đó nữa, trong khi ảnh (chưa dựng lại) vẫn giữ
    template cũ và entrypoint vẫn render nó.

    Tập thư mục cũ được lấy lại từ lịch sử build của chính ảnh đang chạy.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    df = repo / "nginx" / "Dockerfile"
    than = _doc(df)
    moc = "COPY templates/ /etc/nginx/templates/"
    assert than.count(moc) == 1, "Dockerfile đã đổi — ca kiểm đang neo vào dòng không còn"
    # Ảnh KHÔNG dựng lại: `lichsu-anh.txt` giữ nguyên dòng COPY này.
    df.write_text(than.replace(moc + "\n", ""), encoding="utf-8", newline="")

    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"xoá hẳn một lệnh COPY mà cổng vẫn XANH:\n{ra}"
    assert "MỒ CÔI" in ra and "/etc/nginx/templates/default.conf.template" in ra, (
        f"không nhìn vào thư mục của lệnh COPY vừa bị xoá:\n{ra}"
    )
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca11_xoa_HAN_mot_COPY_dich_TEP_khoi_Dockerfile_thi_DO(tmp_path):
    """Nhánh ANH EM của ca9: đích dạng TỆP, không phải thư mục (CLAUDE.md §6).

    `COPY nginx.conf /etc/nginx/nginx.conf` không kết thúc bằng `/`, nên bản
    chỉ thu thập đích dạng thư mục bỏ nó lại — không thư mục nào để `find`, và
    không ai canh. Xoá HẲN dòng ấy mà dùng ảnh CŨ thì `nginx.conf` của ta vẫn
    nằm trong ảnh và vẫn là cấu hình nginx đang chạy.

    Lưu ý vì sao chiều xuôi KHÔNG bắt được: chiều xuôi chỉ duyệt các dòng COPY
    CÒN TRONG Dockerfile. Xoá dòng thì không còn gì để nó nhắc tới.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    df = repo / "nginx" / "Dockerfile"
    than = _doc(df)
    moc = "COPY nginx.conf /etc/nginx/nginx.conf"
    assert than.count(moc) == 1, "Dockerfile đã đổi — ca kiểm đang neo vào dòng không còn"
    # Ảnh KHÔNG dựng lại: `lichsu-anh.txt` giữ nguyên dòng COPY này.
    df.write_text(than.replace(moc + "\n", ""), encoding="utf-8", newline="")

    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"xoá hẳn một COPY đích-tệp mà cổng vẫn XANH:\n{ra}"
    assert "MỒ CÔI" in ra and "/etc/nginx/nginx.conf" in ra, (
        f"không nhận ra tệp do lệnh COPY vừa bị xoá sinh ra:\n{ra}"
    )
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca12_mot_dong_COPY_hong_XEN_GIUA_lich_su_thi_DO(tmp_path):
    """Bất biến: MỘT dòng COPY không đọc được cũng phải ĐỎ.

    Cố ý KHÔNG dựng ca "mọi dòng đều hỏng" — ca ấy đã bị phép kiểm
    `grep -q '^COPY '` bắt và không chứng minh gì mới. Ở đây các dòng khác vẫn
    hợp lệ, nên phép kiểm tổng thể vẫn qua; chỉ phép từ chối TỪNG DÒNG mới thấy.
    Bỏ qua dòng hỏng = đích của nó không bao giờ vào tập soi.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    ls = repo.parent / "lichsu-anh.txt"
    dong = _doc(ls).splitlines()
    vt = next(i for i, d in enumerate(dong) if d.startswith("COPY templates/"))
    # Dòng COPY CỤT: đúng tiền tố `COPY ` nên qua được grep, nhưng thiếu đích.
    dong.insert(vt, "COPY # buildkit")
    ls.write_text("\n".join(dong) + "\n", encoding="utf-8", newline="\n")

    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"một dòng COPY hỏng mà cổng vẫn XANH:\n{ra}"
    assert "không phân tích được" in ra, f"thông điệp không nói đúng ca:\n{ra}"
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "profile production up -d" not in nhat_ky, (
        "đã đụng tới container ĐANG PHỤC VỤ dù cổng nội dung đã đỏ"
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca10_khong_doc_duoc_lich_su_build_thi_DO(tmp_path):
    """Bất biến: KHÔNG xác định được tập thư mục cũ ⇒ ĐỎ, không đoán là rỗng.

    Trả về tập rỗng khi không đọc được lịch sử trông y hệt "ảnh này không COPY
    vào thư mục nào" — và ca sau chính là điểm mù ca9 mô tả.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_LS_ANH_RC="1",
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"không đọc được lịch sử build mà cổng vẫn XANH:\n{ra}"
    assert "lịch sử build" in ra, f"thông điệp không nói đúng ca:\n{ra}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca7_danh_sach_tep_CUT_thi_DO_chu_khong_phai_DAT(tmp_path):
    """Bất biến: đầu ra CỤT không được coi là "không có tệp thừa nào".

    `docker run`/`docker exec` có thể trả 0 với đầu ra bị cắt. Một danh sách cụt
    trông y hệt một danh sách sạch — nên phép liệt kê phải kết bằng MỘT MỐC, và
    thiếu mốc là ĐỎ.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_NEN_KHONG_MOC="1",
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"danh sách cụt mà cổng vẫn XANH:\n{ra}"
    assert "CỤT" in ra, f"thông điệp không nói đúng ca:\n{ra}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca8_anh_nen_vang_mat_cuc_bo_thi_DO_va_KHONG_keo_mang(tmp_path):
    """Bất biến: không đo được tập nền ⇒ ĐỎ, và không đi kéo ảnh từ mạng.

    `docker run` trên một tag vắng mặt sẽ tự pull — biến cổng thành phụ thuộc
    mạng giữa lúc deploy. Nên phải hỏi `docker image inspect` TRƯỚC và từ chối.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_NEN_CO_RC="1",
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"ảnh nền vắng mặt mà cổng vẫn XANH:\n{ra}"
    assert "ảnh nền" in ra, f"thông điệp không nói đúng ca:\n{ra}"
    nhat_ky = (repo.parent / "lenh.log").read_text(encoding="utf-8")
    assert "image inspect" in nhat_ky, (
        "cổng không hỏi `docker image inspect` trước — `docker run` sẽ tự pull"
    )
    assert not re.search(r"^docker run .*__QLTS_HET__", nhat_ky, re.M), (
        "đã gọi `docker run` trên ảnh nền dù nó vắng mặt cục bộ (⇒ pull từ mạng)"
    )


# Ca 8b–8e: chiều ngược KHÔNG đọc được ảnh nền có ba nguyên nhân khác nhau, và
# người trực phải được nói ĐÚNG nguyên nhân. Run 40184923904 (25-10-2026) gộp
# chúng làm một thông điệp "candidate KHÔNG mang cấu hình" trong khi chiều xuôi
# đã khớp và thứ thiếu chỉ là ảnh nền trong image store ⇒ chỉ sai hướng xử lý.
# Mỗi ca vi phạm đúng MỘT điều; ca 8 ở trên giữ hợp đồng chung (đỏ + không kéo).
_NO_SUCH_IMAGE = "Error response from daemon: No such image: nginx:x@sha256:" + "0" * 64
_THONG_DIEP_LECH_CAU_HINH = "KHÔNG mang cấu hình"


def _nhat_ky_apply(repo: Path) -> str:
    return (repo.parent / "lenh.log").read_text(encoding="utf-8")


def _da_chay_anh_nen(nhat_ky: str) -> bool:
    return bool(re.search(r"^docker run .*__QLTS_HET__", nhat_ky, re.M))


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca8b_anh_nen_CHUA_CO_thi_DO_va_noi_DUNG_nguyen_nhan(tmp_path):
    """Daemon nói đúng "No such image" ⇒ báo THIẾU ẢNH NỀN + lệnh chuẩn bị, không báo lệch."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_NEN_CO_RC="1", STUB_NEN_CO_LOI=_NO_SUCH_IMAGE,
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"ảnh nền vắng mà cổng vẫn XANH:\n{ra}"
    assert "CHƯA CÓ trong image store" in ra, f"không nói ra nguyên nhân thiếu ảnh nền:\n{ra}"
    assert "bash scripts/nginx-anh-nen.sh chuan-bi" in ra, f"không chỉ lệnh chuẩn bị ảnh nền:\n{ra}"
    assert _THONG_DIEP_LECH_CAU_HINH not in ra, f"thiếu ảnh nền bị báo thành lệch cấu hình:\n{ra}"
    nhat_ky = _nhat_ky_apply(repo)
    assert not _da_chay_anh_nen(nhat_ky), "đã `docker run` ảnh nền vắng mặt (⇒ kéo mạng)"
    assert "profile production up -d" not in nhat_ky, "đã đụng container đang phục vụ"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize(
    "bien",
    [
        pytest.param({"STUB_NEN_CO_LOI": "Cannot connect to the Docker daemon at unix:///var/run/docker.sock"},
                     id="loi-docker-khac"),
        pytest.param({"STUB_NEN_CO_RA": _ANH_B}, id="loi-ma-van-in-ID-hop-le"),
    ],
)
def test_ca8c_loi_doc_anh_nen_KHONG_thanh_thieu_anh_cung_KHONG_thanh_co(tmp_path, bien):
    """Rc ≠ 0 mà không có đúng chữ "No such image" là LỖI ĐỌC — kể cả khi stdout là một ID hợp lệ."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh, STUB_NEN_CO_RC="1", **bien,
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"không đọc được ảnh nền mà cổng vẫn XANH:\n{ra}"
    assert "KHÔNG đọc được ảnh nền" in ra, f"lỗi đọc không được báo là lỗi đọc:\n{ra}"
    assert "CHƯA CÓ trong image store" not in ra, f"lỗi Docker bị hiểu thành thiếu ảnh:\n{ra}"
    assert _THONG_DIEP_LECH_CAU_HINH not in ra, f"lỗi Docker bị báo thành lệch cấu hình:\n{ra}"
    assert not _da_chay_anh_nen(_nhat_ky_apply(repo)), "lỗi đọc bị coi là 'có ảnh nền' ⇒ đã `docker run`"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca8e_chieu_xuoi_LECH_va_anh_nen_vang_thi_van_bao_LECH(tmp_path):
    """Chiều xuôi đã thấy lệch thì kết luận là LỆCH — "chưa đo được chiều ngược" yếu hơn, không được che nó."""
    repo, anh = _san_khau_ngx(tmp_path)
    t = repo / "nginx" / "templates" / "default.conf.template"
    t.write_text(_doc(t) + "\n# dòng mới chưa vào ảnh\n", encoding="utf-8", newline="")
    kq = _chay_apply(
        repo, anh, STUB_NEN_CO_RC="1", STUB_NEN_CO_LOI=_NO_SUCH_IMAGE,
        STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"template trôi + ảnh nền vắng mà cổng vẫn XANH:\n{ra}"
    assert "LỆCH" in ra and _THONG_DIEP_LECH_CAU_HINH in ra, f"lệch nội dung không được báo:\n{ra}"
    assert "CHƯA CÓ trong image store" not in ra, f"lệch nội dung bị che bằng 'thiếu ảnh nền':\n{ra}"


# `--so-anh <ảnh> <thư mục nginx/>`: cùng cổng ấy, cho một ảnh chưa chạy và một cây nguồn bất kỳ. Mã thoát 10 là LỆCH, 0 là khớp, mã khác là
# KHÔNG SO ĐƯỢC: `rollback-keep-data.sh` làm ba việc khác nhau với ba lời ấy.
_THIEU_ANH_NEN = {"STUB_NEN_CO_RC": "1", "STUB_NEN_CO_LOI": _NO_SUCH_IMAGE}


def _them_dong(tep: Path) -> None:
    tep.write_text(_doc(tep) + "\n# phần sửa tay\n", encoding="utf-8", newline="")


def _xoa_dong_copy_nginx_conf(dockerfile: Path) -> None:
    moc = "COPY nginx.conf /etc/nginx/nginx.conf\n"
    assert _doc(dockerfile).count(moc) == 1, "Dockerfile đã đổi, ca kiểm đang neo vào dòng không còn"
    dockerfile.write_text(_doc(dockerfile).replace(moc, ""), encoding="utf-8", newline="")


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("sua, bien, ma, loi", [
    pytest.param(None, {}, 0, "tệp khớp nguồn", id="khop"),
    pytest.param(lambda nguon, anh: _them_dong(nguon / "nginx.conf"), {}, 10, "LỆCH", id="khac-noi-dung"),
    pytest.param(lambda nguon, anh: _them_dong(nguon / "nginx.conf"), _THIEU_ANH_NEN, 10, "LỆCH", id="khac-noi-dung-ma-vang-anh-nen"),
    pytest.param(lambda nguon, anh: (anh / "etc/nginx/nginx.conf").unlink(), {}, 10, "ảnh THIẾU /etc/nginx/nginx.conf", id="anh-thieu-tep"),
    pytest.param(lambda nguon, anh: (nguon / "templates" / "default.conf.template").rename(nguon / "de-ngoai"), {}, 10, "MỒ CÔI", id="anh-thua-tep"),
    pytest.param(lambda nguon, anh: _xoa_dong_copy_nginx_conf(nguon / "Dockerfile"), {}, 10, "MỒ CÔI (đích tệp)", id="anh-thua-dich-tep"),
    pytest.param(None, _THIEU_ANH_NEN, None, "CHƯA CÓ trong image store", id="vang-anh-nen"),
    pytest.param(None, {"STUB_EXEC_RC": "1"}, None, "không đọc được checksum TRONG container", id="khong-doc-duoc-checksum"),
    # Mọi lệnh trong container đều hỏng, kể cả câu hỏi "có tệp này không": đó không phải là ảnh thiếu tệp.
    pytest.param(None, {"STUB_EXEC_RC": "1", "STUB_LIET_KE_RC": "1"}, None, "không đọc được checksum TRONG container", id="container-hong"),
    pytest.param(None, {"STUB_LS_ANH_RC": "1"}, None, "lịch sử build", id="khong-doc-duoc-lich-su"),
    pytest.param(None, {"STUB_SO_RC": "125"}, None, "không tạo được container", id="anh-khong-co-tren-may"),
])
def test_so_anh_chua_chay_voi_mot_cay_nguon_bat_ky(tmp_path, sua, bien, ma, loi):
    repo, anh = _san_khau_ngx(tmp_path)
    nguon = tmp_path / "cay-khac" / "nginx"
    shutil.copytree(repo / "nginx", nguon)
    _them_dong(repo / "nginx" / "nginx.conf")  # cây cạnh script là của một bản khác: so nhầm với nó thì ca nào cũng ra LỆCH
    if sua is not None:
        sua(nguon, anh)
    kq = _chay_apply(repo, anh, "--so-anh", _ANH_A, nguon.as_posix(), STUB_ANH_CANDIDATE=_ANH_A, **bien)
    ra, lenh = kq.stdout + kq.stderr, _nhat_ky_apply(repo).splitlines()
    assert kq.returncode == ma if ma is not None else kq.returncode not in (0, 10), f"rc={kq.returncode}\n{ra}"
    assert loi in ra, ra
    assert lenh[0] == f"docker run -d --rm --pull never --network none --entrypoint sleep {_ANH_A} 300", lenh
    assert len(lenh) == 1 if "STUB_SO_RC" in bien else lenh[-1] == "docker rm -f so333333", "để lại container"
    assert not [d for d in lenh if re.match(r"docker (compose|tag|restart|pull|build)\b", d)], f"chỉ so thì không được đổi gì: {lenh}"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("doi_so, loi", [(["--so-anh"], "cách dùng"), (["--so-anh", _ANH_A], "cách dùng"),
                                         (["--so-anh", _ANH_A, "khong-co"], "không vào được thư mục")],
                         ids=["thieu-ca-hai", "thieu-thu-muc", "thu-muc-khong-co"])
def test_so_anh_goi_sai_thi_dung_truoc_khi_goi_docker(tmp_path, doi_so, loi):
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, *doi_so)
    assert kq.returncode not in (0, 10) and loi in kq.stderr and _nhat_ky_apply(repo) == "", f"rc={kq.returncode}\n{kq.stdout}{kq.stderr}"


# =============================================================================
# scripts/nginx-anh-nen.sh — chuẩn bị ảnh nền TRƯỚC build (deploy Step 4, sau 3b)
# =============================================================================
# Sân khấu riêng, docker giả tối giản: script chỉ dùng `image inspect` và
# `pull`. Mỗi ca vi phạm đúng MỘT điều; ca "da-co" là ĐỐI CHỨNG. `treo` của
# `image inspect` ngủ 30 s không in gì — dài hơn mọi ngân sách ca test đặt, ngắn
# hơn `--timeout=60` của bộ đột biến (bản phá đỏ bằng phép đo thời gian của
# chính ca, không bằng pytest-timeout).
_DG_NEN_GIA = "sha256:" + "4" * 64
_STUB_DOCKER_NEN = r"""#!/usr/bin/env bash
printf '%s\n' "docker $*" >> "$QLTS_STUB_LOG"
_D=@DG@
case "$1 $2" in
  "image inspect")
    if [ -e "$QLTS_STUB_LOG.da_keo" ]; then _m="${STUB_SAU_KEO:-co}"; else _m="${STUB_TRUOC:-thieu}"; fi
    case "$_m" in
      co)         echo "$_D nginx@$_D" ;;
      co-co-dien) echo "sha256:9999999999999999999999999999999999999999999999999999999999999999 nginx@$_D" ;;
      thieu)      echo "Error response from daemon: No such image: ${*: -1}" >&2; exit 1 ;;
      loi)        echo "Cannot connect to the Docker daemon (CANARY)" >&2; exit 1 ;;
      loi-in-id)  echo "$_D nginx@$_D"; exit 1 ;;
      sai-digest) echo "sha256:8888888888888888888888888888888888888888888888888888888888888888 nginx@sha256:8888888888888888888888888888888888888888888888888888888888888888" ;;
      treo)       exec sleep 30 ;;
    esac ;;
  "pull "*)
    case "${STUB_KEO:-ok}" in
      ok)     : > "$QLTS_STUB_LOG.da_keo"; echo "Status: Downloaded newer image for $2" ;;
      loi-in) echo "Digest: $_D"; echo "Status: Downloaded newer image for $2"; exit 1 ;;
      treo)   exec sleep 60 ;;
    esac ;;
  *) echo "docker gia: lenh la: $*" >&2; exit 98 ;;
esac
exit 0
"""
_FROM_NEN_GIA = f"FROM nginx:1.30.6-alpine@{_DG_NEN_GIA}\nCOPY nginx.conf /etc/nginx/nginx.conf\n"


def _san_khau_nen(tmp_path: Path, dockerfile: str = _FROM_NEN_GIA) -> Path:
    san = tmp_path / "nen"
    repo = san / "repo"
    (san / "bin").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "nginx").mkdir()
    shutil.copy2(_GOC / "scripts" / "nginx-anh-nen.sh", repo / "scripts" / "nginx-anh-nen.sh")
    (repo / "nginx" / "Dockerfile").write_text(dockerfile, encoding="utf-8", newline="")
    stub = san / "bin" / "docker"
    stub.write_text(_STUB_DOCKER_NEN.replace("@DG@", _DG_NEN_GIA), encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    return repo


def _chay_nen(repo: Path, lenh: str, **bien: str) -> tuple[subprocess.CompletedProcess, str]:
    nhat_ky = repo.parent / "lenh.log"
    nhat_ky.write_text("", encoding="utf-8")
    moi_truong = {
        **os.environ,
        "MSYS_NO_PATHCONV": "1",
        "PATH": str(repo.parent / "bin") + os.pathsep + os.environ.get("PATH", ""),
        "QLTS_STUB_LOG": str(nhat_ky).replace("\\", "/"),
        **bien,
    }
    kq = subprocess.run(
        [_BASH, str(repo / "scripts" / "nginx-anh-nen.sh"), lenh],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=moi_truong, cwd=str(repo), timeout=120,
    )
    return kq, nhat_ky.read_text(encoding="utf-8")


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize(
    "bien,rc_mong,so_keo,so_doc,chuoi",
    [
        pytest.param({"STUB_TRUOC": "co"}, 0, 0, 1, "ĐÃ CÓ", id="da-co-doi-chung"),
        pytest.param({"STUB_TRUOC": "co-co-dien"}, 0, 0, 1, "ĐÃ CÓ", id="da-co-store-co-dien-qua-RepoDigest"),
        pytest.param({}, 0, 1, 2, "✓ ảnh nền", id="vang-thi-keo-roi-kiem-lai"),
        pytest.param({"STUB_KEO": "loi-in"}, 3, 1, 1, "docker pull rc=1", id="keo-loi-ma-van-in-Downloaded"),
        pytest.param({"STUB_KEO": "treo", "QLTS_NGINX_NEN_HAN_PULL": "2"}, 3, 1, 1, "rc=124",
                     id="keo-treo-thi-het-han"),
        pytest.param({"STUB_SAU_KEO": "thieu"}, 4, 1, 2, "sau khi kéo", id="keo-xong-van-vang"),
        pytest.param({"STUB_SAU_KEO": "sai-digest"}, 4, 1, 2, "sau khi kéo", id="keo-xong-sai-digest"),
        pytest.param({"STUB_TRUOC": "loi"}, 2, 0, 1, "KHÔNG đọc được", id="loi-docker-thi-KHONG-keo"),
        pytest.param({"STUB_TRUOC": "loi-in-id"}, 2, 0, 1, "KHÔNG đọc được", id="loi-ma-van-in-ID-thi-KHONG-keo"),
        pytest.param({"STUB_TRUOC": "sai-digest"}, 4, 0, 1, "KHÔNG mang digest", id="co-ten-sai-digest-thi-KHONG-keo-de"),
        pytest.param({"QLTS_NGINX_NEN_HAN_PULL": "5m"}, 1, 0, 0, "không phải số giây", id="han-keo-khong-phai-so"),
        pytest.param({"QLTS_NGINX_NEN_NGAN_SACH": "5m"}, 1, 0, 0, "không phải số giây", id="ngan-sach-khong-phai-so"),
        # F101: ngân sách 5 s không chứa nổi một lần kéo (hạn ≥ 1 s + ân hạn -k 10 s) ⇒ KHÔNG bắt đầu kéo.
        # Docker giả kéo tức thì: bản nào vẫn kéo (vd. đưa `timeout 0` = TẮT hạn) đỏ ở rc + số lần kéo.
        pytest.param({"QLTS_NGINX_NEN_NGAN_SACH": "5"}, 5, 0, 1, "HẾT NGÂN SÁCH", id="ngan-sach-khong-du-thi-KHONG-keo"),
    ],
)
def test_nginx_anh_nen_chuan_bi(tmp_path, bien, rc_mong, so_keo, so_doc, chuoi):
    repo = _san_khau_nen(tmp_path)
    kq, nhat_ky = _chay_nen(repo, "chuan-bi", **bien)
    ra = kq.stdout + kq.stderr
    assert kq.returncode == rc_mong, f"mã {kq.returncode}, mong {rc_mong}:\n{ra}\n{nhat_ky}"
    assert chuoi in ra, f"thiếu '{chuoi}':\n{ra}"
    keo = [d for d in nhat_ky.splitlines() if d.startswith("docker pull ")]
    doc = [d for d in nhat_ky.splitlines() if d.startswith("docker image inspect ")]
    assert len(keo) == so_keo, f"{len(keo)} lần kéo, mong {so_keo}:\n{nhat_ky}"
    assert len(doc) == so_doc, f"{len(doc)} lần đọc, mong {so_doc}:\n{nhat_ky}"
    for d in keo:
        assert d == f"docker pull nginx:1.30.6-alpine@{_DG_NEN_GIA}", f"không kéo ĐÚNG tham chiếu ghim digest: {d}"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize(
    "bien,so_keo,so_doc,cum",
    [
        # Ngân sách 4 s: lần đọc ĐẦU treo; chưa kéo gì.
        pytest.param({"STUB_TRUOC": "treo", "QLTS_NGINX_NEN_NGAN_SACH": "4"}, 0, 1, "TRƯỚC khi kéo",
                     id="doc-treo-TRUOC-keo"),
        # Ngân sách 14 s: đọc đầu "No such image", kéo tức thì (cần còn ≥ 11 s mới được BẮT ĐẦU kéo), lần
        # đọc LẠI treo — hạn của nó là phần còn lại của CÙNG ngân sách, không phải một hạn mới.
        pytest.param({"STUB_SAU_KEO": "treo", "QLTS_NGINX_NEN_NGAN_SACH": "14"}, 1, 2, "SAU khi kéo",
                     id="doc-treo-SAU-keo"),
    ],
)
def test_nginx_anh_nen_doc_treo_thi_HET_HAN_trong_ngan_sach(tmp_path, bien, so_keo, so_doc, cum):
    """F101: MỌI lời gọi Docker của `chuan-bi` nằm trong ngân sách của bước, không riêng `docker pull`.

    Bất biến: một `docker image inspect` treo bị cắt TRONG `QLTS_NGINX_NEN_NGAN_SACH` (deploy.sh truyền
    hạn động của phiên) ⇒ mã 5 và thông điệp HẾT HẠN — trạng thái CHƯA BIẾT, không bị đọc thành "không có
    ảnh" (mã 3 sẽ đi kéo, mã 4 nói "vẫn không có"). Mỗi ca treo đúng MỘT lần đọc; phần còn lại là đường
    thuận lợi. Phép đo thời gian đứng ĐẦU: bản gỡ hạn đỏ vì bước chạy quá ngân sách, đúng lý do.
    """
    import time

    repo = _san_khau_nen(tmp_path)
    bd = time.monotonic()
    kq, nhat_ky = _chay_nen(repo, "chuan-bi", **bien)
    tg = time.monotonic() - bd
    ra = kq.stdout + kq.stderr
    ngan_sach = int(bien["QLTS_NGINX_NEN_NGAN_SACH"])
    assert tg <= ngan_sach + 3, (
        f"bước chạy {tg:.1f}s > ngân sách {ngan_sach}s (+3 s dung sai): đọc Docker treo KHÔNG bị cắt\n{ra}\n{nhat_ky}"
    )
    assert kq.returncode == 5, f"mã {kq.returncode}, mong 5 (HẾT HẠN):\n{ra}\n{nhat_ky}"
    assert "HẾT HẠN" in ra and cum in ra, f"thông điệp không nói HẾT HẠN {cum}:\n{ra}"
    assert "vẫn không đạt" not in ra and "KHÔNG đọc được ảnh nền" not in ra, (
        f"hết hạn bị báo thành vắng ảnh / lỗi đọc khác:\n{ra}"
    )
    keo = [d for d in nhat_ky.splitlines() if d.startswith("docker pull ")]
    doc = [d for d in nhat_ky.splitlines() if d.startswith("docker image inspect ")]
    assert len(keo) == so_keo, f"{len(keo)} lần kéo, mong {so_keo}:\n{nhat_ky}"
    assert len(doc) == so_doc, f"{len(doc)} lần đọc, mong {so_doc}:\n{nhat_ky}"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize(
    "dockerfile",
    [
        pytest.param("FROM nginx:1.27-alpine\n", id="tag-troi-khong-digest"),
        pytest.param("FROM nginx@sha256:abc\n", id="digest-cut"),
        pytest.param(f"FROM a@{_DG_NEN_GIA}\nFROM b@{_DG_NEN_GIA}\n", id="hai-FROM"),
        pytest.param(f"FROM --platform=linux/amd64 a@{_DG_NEN_GIA}\n", id="co-platform"),
        pytest.param(f"FROM a@{_DG_NEN_GIA} AS x\n", id="co-AS"),
    ],
)
def test_nginx_anh_nen_tu_choi_FROM_khong_ghim_digest_va_KHONG_goi_docker(tmp_path, dockerfile):
    repo = _san_khau_nen(tmp_path, dockerfile)
    for lenh in ("in", "chuan-bi"):
        kq, nhat_ky = _chay_nen(repo, lenh)
        assert kq.returncode == 1, f"`{lenh}` nhận FROM không hợp lệ:\n{kq.stdout}{kq.stderr}"
        assert nhat_ky == "", f"`{lenh}` vẫn gọi docker khi FROM không hợp lệ:\n{nhat_ky}"


def _ham_anh_nen_cua_apply() -> str:
    ma = _doc(_GOC / "scripts" / "nginx-apply.sh")
    m = re.search(r"^_anh_nen\(\) \{\n.*?^\}\n", ma, re.M | re.S)
    assert m, "không tìm thấy hàm `_anh_nen` trong nginx-apply.sh"
    return m.group(0)


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize(
    "dockerfile",
    [
        pytest.param(f"FROM nginx:1.30.6-alpine@{_DG_NEN_GIA}\n", id="tag-va-digest"),
        pytest.param(f"  FROM   nginx@{_DG_NEN_GIA}   \n", id="khoang-trang"),
        pytest.param(f"FROM nginx:1.30.6-alpine@{_DG_NEN_GIA}\r\nCOPY a /b\r\n", id="CRLF"),
        pytest.param("FROM nginx:1.27-alpine\n", id="tag-troi"),
        pytest.param(f"FROM a@{_DG_NEN_GIA}\nFROM b@{_DG_NEN_GIA}\n", id="hai-FROM"),
        pytest.param(f"FROM --platform=linux/amd64 a@{_DG_NEN_GIA}\n", id="co-platform"),
        pytest.param(f"FROM a@{_DG_NEN_GIA} AS x\n", id="co-AS"),
        pytest.param(None, id="nginx-Dockerfile-that"),
    ],
)
def test_hai_bo_phan_tich_FROM_cho_CUNG_tham_chieu(tmp_path, dockerfile):
    """CLAUDE.md §7: `_anh_nen` (G1) và `nginx-anh-nen.sh in` (chuẩn bị) là HAI bản phân tích FROM.

    Khoá: bản chuẩn bị nhận ⇒ G1 nhận và ra CÙNG chuỗi (ảnh được kéo đúng là ảnh
    G1 sẽ hỏi). Bản chuẩn bị chỉ được khắt khe HƠN ở đúng một chỗ: bắt buộc digest.
    """
    df = tmp_path / "Dockerfile"
    if dockerfile is None:
        df.write_bytes((_THU_MUC_NGINX / "Dockerfile").read_bytes())
    else:
        df.write_bytes(dockerfile.encode("utf-8"))
    duong = str(df).replace("\\", "/")
    g1 = subprocess.run(
        [_BASH, "-c", _ham_anh_nen_cua_apply() + "\n_anh_nen"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "_DOCKERFILE_NGINX": duong},
    )
    moi = subprocess.run(
        [_BASH, str(_GOC / "scripts" / "nginx-anh-nen.sh"), "in"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "QLTS_NGINX_DOCKERFILE": duong},
    )
    if moi.returncode == 0:
        assert g1.returncode == 0 and g1.stdout == moi.stdout, (
            f"hai bộ phân tích ra KHÁC nhau: G1 rc={g1.returncode} '{g1.stdout.strip()}' "
            f"≠ chuẩn bị '{moi.stdout.strip()}'"
        )
    else:
        assert g1.returncode != 0 or not re.search(
            r"@sha256:[0-9a-f]{64}$", g1.stdout.strip()
        ), f"bản chuẩn bị từ chối một FROM ghim digest mà G1 nhận: '{g1.stdout.strip()}'\n{moi.stderr}"
    if dockerfile is None:
        assert moi.returncode == 0, f"nginx/Dockerfile THẬT không ghim digest:\n{moi.stderr}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca4_nginx_sau_cutover_chay_anh_KHAC_candidate_thi_DO(tmp_path):
    """Bất biến: container đang phục vụ phải chạy ĐÚNG bản ảnh đã chứng minh.

    Đây là ca mà `{{.Config.Image}}` không thể thấy: hai service dùng chung tag
    `qlts-nginx:local`, nên so theo tên:tag là so một hằng số với chính nó.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_B)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"nginx chạy ảnh khác mà script vẫn tuyên bố đạt:\n{ra}"
    assert _ANH_A in ra and _ANH_B in ra, (
        f"thông điệp không nêu cả hai image id để đối chiếu:\n{ra}"
    )


def _cac_lenh_up_nginx(repo: Path) -> list[set[str]]:
    """Tập cờ của từng lệnh `up … nginx` (container ĐANG PHỤC VỤ), theo thứ tự chạy."""
    return [co for co, dv in _lenh_up_trong_nhat_ky(_nhat_ky_apply(repo)) if dv == ["nginx"]]


_GHIM = {"QLTS_NGINX_ANH_GHIM": "qlts-nginx:pre-ghim"}


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("bien, ep_dung_lai", [
    pytest.param({"STUB_ANH_NGINX": _ANH_A}, False, id="cung-anh"),
    pytest.param({"STUB_ANH_NGINX": _ANH_A,
                  **dict.fromkeys(("STUB_BIEN_CANDIDATE", "STUB_BIEN_NGINX"), _bien_nginx_gia(DOMAIN="mot\nhai"))},
                 False, id="cung-anh-co-bien-nhieu-dong"),
    pytest.param({"STUB_ANH_NGINX": _ANH_B, "STUB_ANH_NGINX_SAU_DUNG_LAI": _ANH_A}, True, id="khac-anh"),
    pytest.param({"STUB_ANH_NGINX": _ANH_A, "STUB_NGINX_TRUOC_UP": "chua-co"}, False, id="chua-co-container"),
    pytest.param({"STUB_ANH_NGINX": _ANH_B, "STUB_ANH_NGINX_SAU_DUNG_LAI": _ANH_A,
                  "STUB_NGINX_TRUOC_UP": "da-dung"}, True, id="khac-anh-container-da-dung"),
    pytest.param({**_GHIM, "STUB_ANH_GHIM": _ANH_A, "STUB_ANH_NGINX": _ANH_B,
                  "STUB_ANH_NGINX_SAU_DUNG_LAI": _ANH_A}, True, id="lui-ve-anh-ghim"),
])
def test_ca13_dung_MOT_lan_up_va_chi_ep_dung_lai_khi_khac_anh(tmp_path, bien, ep_dung_lai):
    """Compose mới so nội dung ảnh ⇒ `up -d` trần trả 0 mà container vẫn giữ ảnh cũ: phải ép.

    Ép ngay trong lần `up` duy nhất. `up` lần hai để sửa là thêm một khe cho tag hoặc `.env` đổi giữa hai lần.
    Cùng ảnh mà vẫn ép là khởi động lại nginx vô ích.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, **bien)
    assert kq.returncode == 0, f"phải tới đích:\n{kq.stdout}\n{kq.stderr}"
    up = _cac_lenh_up_nginx(repo)
    assert len(up) == 1 and "--no-deps" in up[0], f"phải ĐÚNG MỘT lệnh `up --no-deps … nginx`: {up}"
    assert ("--force-recreate" in up[0]) is ep_dung_lai, f"ép dựng lại sai chỗ (mong {ep_dung_lai}): {up}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca14_khong_doc_duoc_anh_dang_phuc_vu_thi_DO_va_KHONG_ep_dung_lai(tmp_path):
    """Không biết nginx đang chạy ảnh nào thì không được ép dựng lại nó."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX="qlts-nginx:local")
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0 and "image id bất biến của nginx đang phục vụ" in ra, (
        f"phải dừng đúng lý do 'không đọc được image id':\n{ra}")
    up = _cac_lenh_up_nginx(repo)
    assert len(up) == 1 and "--force-recreate" not in up[0], f"đã ép dựng lại nginx khi chưa biết ảnh: {up}"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("bien, ly_do", [
    pytest.param({"STUB_ANH_LOCAL": _ANH_B}, "đã ĐỔI sau khi candidate đạt", id="tag-tro-anh-khac"),
    pytest.param({"STUB_ANH_LOCAL_LOI": "Error response from daemon: No such image: qlts-nginx:local"},
                 "không đọc được qlts-nginx:local", id="tag-bi-xoa"),
    pytest.param({"STUB_PS_NGINX_RC": "1"}, "không hỏi được container nginx đang có", id="compose-ps-loi"),
    pytest.param({"STUB_BIEN_CANDIDATE": ""}, "không đọc được biến môi trường của candidate",
                 id="khong-doc-duoc-bien"),
    # Tag local = ảnh candidate, nên chỉ phép so với ảnh ghim thấy được ca này.
    pytest.param({**_GHIM, "STUB_ANH_GHIM": _ANH_B}, "KHÔNG phải ảnh ghim", id="khong-phai-anh-ghim"),
])
def test_ca15_chua_chac_se_ap_dung_thu_da_chung_minh_thi_KHONG_dung_toi_nginx(tmp_path, bien, ly_do):
    """`up` lấy ảnh theo TAG và biến theo `.env`: chưa chắc hai thứ ấy còn đúng thì dừng TRƯỚC `up`."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A, **bien)
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0 and ly_do in ra, f"phải dừng vì '{ly_do}':\n{ra}"
    assert _cac_lenh_up_nginx(repo) == [], f"đã đụng tới container đang phục vụ:\n{_nhat_ky_apply(repo)}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca15b_bien_anh_ghim_co_mat_ma_rong_thi_dung_truoc_khi_goi_docker(tmp_path):
    """Nơi gọi đánh mất ảnh nó đã đọc (`unset`, gõ sai tên biến) thì tiền tố vẫn đúng cú pháp mà giá trị rỗng. Chạy tiếp như lượt không
    ghim là áp `qlts-nginx:local`; ở đây mọi thứ khác đều ổn nên lượt ấy sẽ báo đạt."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A, QLTS_NGINX_ANH_GHIM="")
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0 and "QLTS_NGINX_ANH_GHIM có mặt mà rỗng" in ra, f"ảnh ghim rỗng mà vẫn áp một ảnh nào đó:\n{ra}"
    assert _nhat_ky_apply(repo) == "", f"phải dừng trước mọi lệnh Docker:\n{_nhat_ky_apply(repo)}"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("bien_candidate, bien_nginx, ten", [
    pytest.param({}, {"NGINX_ADMISSION_FROZEN": "true"}, "NGINX_ADMISSION_FROZEN", id="can-gat-dong-bang"),
    pytest.param({}, {"SOCKET_PROXY_KEY": "bi-mat-moi"}, "SOCKET_PROXY_KEY", id="khoa-bi-mat"),
    pytest.param({}, {"SOCKET_PROXY_KEY": "bi-mat-moi\nbi-mat-hai"}, "SOCKET_PROXY_KEY", id="gia-tri-nhieu-dong"),
    # Cùng tập dòng ⇒ so theo DÒNG đã sắp xếp thì giống hệt nhau.
    pytest.param({"SOCKET_PROXY_KEY": "bi-mat-moi\nbi-mat-hai\nbi-mat-ba"},
                 {"SOCKET_PROXY_KEY": "bi-mat-moi\nbi-mat-ba\nbi-mat-hai"}, "SOCKET_PROXY_KEY",
                 id="nhieu-dong-chi-doi-thu-tu"),
    pytest.param({}, {"DOMAIN": None}, "DOMAIN", id="thieu-mot-bien"),
])
def test_ca16_cung_anh_ma_khac_bien_moi_truong_thi_DO_va_chi_in_TEN(tmp_path, bien_candidate, bien_nginx, ten):
    """`.env` đổi sau khi candidate đạt ⇒ container thật mang cấu hình chưa ai đo, dù đúng ảnh.

    `nginx-verify.sh` không thử luồng ghi tuyển sinh nên không thấy cần gạt đóng băng bị đổi.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A,
                     STUB_BIEN_CANDIDATE=_bien_nginx_gia(**bien_candidate), STUB_BIEN_NGINX=_bien_nginx_gia(**bien_nginx))
    ra = kq.stdout + kq.stderr
    dong = [d for d in ra.splitlines() if "BIẾN MÔI TRƯỜNG khác" in d]
    assert kq.returncode != 0 and len(dong) == 1, f"biến lệch mà không đỏ đúng lý do:\n{ra}"
    assert dong[0].rsplit(":", 1)[1].split() == [ten], f"phải nêu ĐÚNG tên biến lệch: {dong[0]}"
    for bi_mat in ("khoa-gia-cua-stub", "bi-mat-moi", "bi-mat-hai", "bi-mat-ba"):
        assert bi_mat not in ra, "GIÁ TRỊ của biến bị in ra log"


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca17_khong_doc_duoc_bien_cua_nginx_dang_phuc_vu_thi_DO(tmp_path):
    """Không so được thì không được coi là khớp."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A, STUB_BIEN_NGINX="")
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0 and "không đọc được biến môi trường của nginx đang phục vụ" in ra, (
        f"phải dừng đúng lý do:\n{ra}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_ca5_image_id_khong_phai_ID_bat_bien_thi_DO(tmp_path):
    """Bất biến: giá trị đọc được phải ĐÚNG DẠNG image id, không chỉ khác rỗng.

    `docker inspect` trả `qlts-nginx:local` (dạng của `{{.Config.Image}}`) cho
    CẢ HAI container. Bản không thẩm định dạng sẽ thấy hai giá trị BẰNG NHAU và
    tuyên bố đạt — một giá trị gộp hai ca ngược nhau.
    """
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(
        repo, anh,
        STUB_ANH_CANDIDATE="qlts-nginx:local", STUB_ANH_NGINX="qlts-nginx:local",
    )
    ra = kq.stdout + kq.stderr
    assert kq.returncode != 0, f"image id không phải ID bất biến mà vẫn XANH:\n{ra}"
    assert "image id bất biến" in ra, f"thông điệp không nói đúng ca:\n{ra}"


# ---------------------------------------------------------------------------
# Chế độ cài SSL (`QLTS_NGINX_NO_DEPS=0`) KHÔNG thay container ứng dụng đang chạy
# ---------------------------------------------------------------------------
# Gói dọn nhỏ 09-12-2026 (Codex nợ `--no-deps`, mục 9). `setup-ssl.sh` chạy được
# LẠI trên máy đang phục vụ, và Step 0 của nó build backend/frontend từ cây làm
# việc ⇒ tag ảnh có thể đã dời. Bản trước: Nhịp 0 `up -d --wait postgres redis
# backend frontend` và Nhịp 3 `up -d nginx` (không `--no-deps` khi =0) — cả hai
# để Compose RECREATE container ứng dụng lên ảnh mới, không migration.
#
# Đo trên NHẬT KÝ ARGV của một lượt chạy THẬT `nginx-apply.sh` với docker giả
# (CLAUDE.md §10: lệnh mà script thật sự phát ra, không phải văn bản script).
# Mỗi ca hỏi ĐÚNG MỘT cờ ⇒ bỏ một cờ thì đỏ đúng một ca.


def _lenh_up_trong_nhat_ky(nhat_ky: str) -> list[tuple[set[str], list[str]]]:
    """Mỗi lệnh `docker compose … up …` trong nhật ký argv: `(tập cờ SAU `up`, tên service)`."""
    ra: list[tuple[set[str], list[str]]] = []
    for d in nhat_ky.splitlines():
        if not d.startswith("docker compose "):
            continue
        tok = d.split()[1:]
        lat = _lat_lenh_compose(" ".join(tok))
        if lat is None or lat[0] != "up":
            continue
        sau_up = tok[tok.index("up") + 1 :]
        ra.append(({t for t in sau_up if t.startswith("-")}, lat[2]))
    return ra


def _chay_apply_dat(tmp_path: Path, **bien: str) -> list[tuple[set[str], list[str]]]:
    """Lượt `nginx-apply.sh` ĐẠT trên sân khấu đối chứng (ca2) + biến của ca; trả các lệnh `up`.

    rc = 0 là tiền đề: ca đỏ vì lượt chạy gãy ở chỗ khác thì không nói gì về cờ đang hỏi."""
    repo, anh = _san_khau_ngx(tmp_path)
    kq = _chay_apply(repo, anh, STUB_ANH_CANDIDATE=_ANH_A, STUB_ANH_NGINX=_ANH_A, **bien)
    assert kq.returncode == 0, (
        f"HẠ TẦNG: lượt nginx-apply.sh ({bien}) không tới đích — ca này không đo được cờ:\n"
        f"{kq.stdout[-3000:]}\n{kq.stderr[-2000:]}")
    return _lenh_up_trong_nhat_ky(_nhat_ky_apply(repo))


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("co", ["--no-recreate", "--no-build"])
def test_nhip0_che_do_cai_ssl_mang_co(tmp_path, co):
    """Nhịp 0 (chỉ chạy khi `QLTS_NGINX_NO_DEPS=0`) dựng upstream CÒN THIẾU mà KHÔNG thay container đang có.

    * `--no-recreate` — container backend/frontend/postgres/redis đang chạy giữ NGUYÊN dù tag ảnh đã dời
      (setup-ssl.sh Step 0 vừa build từ cây làm việc);
    * `--no-build`    — ảnh thiếu thì ĐỎ, không build ngầm giữa lúc cổng 80 đã nhường.
    """
    up = _chay_apply_dat(tmp_path, QLTS_NGINX_NO_DEPS="0")
    nhip0 = [(c, dv) for c, dv in up if "backend" in dv]
    assert len(nhip0) == 1 and set(nhip0[0][1]) == {"postgres", "redis", "backend", "frontend"}, (
        f"không thấy ĐÚNG MỘT lệnh `up` của Nhịp 0 (postgres redis backend frontend) — mốc đo biến mất: {up}")
    assert co in nhip0[0][0], (
        f"Nhịp 0 của chế độ cài SSL thiếu `{co}` ⇒ chạy lại setup-ssl.sh trên máy đang phục vụ có thể thay "
        f"container ứng dụng lên ảnh vừa build (không migration). Cờ thấy: {sorted(nhip0[0][0])}")


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("gia_tri", ["0", "1"], ids=["cai-ssl", "deploy"])
def test_nhip3_luon_no_deps(tmp_path, gia_tri):
    """Bước áp nginx (Nhịp 3) LUÔN `up -d --no-deps nginx`, ở CẢ chế độ cài SSL lẫn đường deploy.

    Thiếu `--no-deps` Compose đi theo `depends_on: backend, frontend` của nginx và recreate chúng khi ảnh / cấu hình
    lệch. Ở chế độ cài SSL, upstream đã do Nhịp 0 dựng và chờ healthy — lý do cũ để bỏ cờ (`host not found`) không
    còn."""
    up = _chay_apply_dat(tmp_path, QLTS_NGINX_NO_DEPS=gia_tri)
    nhip3 = [(c, dv) for c, dv in up if dv == ["nginx"]]
    assert len(nhip3) == 1, (
        f"ảnh trùng thì ĐÚNG MỘT lệnh `up … nginx` (không có = mốc đo biến mất; hai = khởi động lại nginx vô ích): {up}")
    assert "--no-deps" in nhip3[0][0], (
        f"QLTS_NGINX_NO_DEPS={gia_tri}: `up nginx` thiếu `--no-deps` ⇒ Compose có thể thay backend/frontend đang "
        f"chạy chỉ để bật nginx. Cờ thấy: {sorted(nhip3[0][0])}")


# ---------------------------------------------------------------------------
# Consumer: không đường/lệnh cũ nào còn sót
# ---------------------------------------------------------------------------

_DUONG_CU = "nginx/conf.d/default.conf.template"


def _cac_script() -> list[Path]:
    thu_muc = _GOC / "scripts"
    return sorted(thu_muc.glob("*.sh")) if thu_muc.is_dir() else []


def test_khong_script_nao_doc_duong_template_cu():
    """Rename template mà quên consumer thì deploy kế tiếp dừng giữa chừng."""
    assert _cac_script(), "không thấy scripts/*.sh — guard này đang xanh vô nghĩa"
    pham = []
    for sh in _cac_script():
        for so, dong in enumerate(_doc(sh).splitlines(), 1):
            if _DUONG_CU in dong and not dong.lstrip().startswith("#"):
                pham.append(f"{sh.relative_to(_GOC)}:{so}")
    assert not pham, f"còn script đọc `{_DUONG_CU}` (đường đã bị rename): {pham}"


def test_deploy_khong_con_render_template_tren_host():
    """Render trên host chính là thứ đẻ ra `default.conf` nằm ngoài git."""
    dong_pham = [
        f"{so}: {d.strip()}"
        for so, d in enumerate(_doc(_DEPLOY).splitlines(), 1)
        if "envsubst" in d and not d.lstrip().startswith("#")
    ]
    assert not dong_pham, (
        "deploy.sh còn `envsubst` render template trên host; entrypoint nginx "
        f"phải là nơi duy nhất render. Dòng: {dong_pham}"
    )


def test_khong_con_nginx_s_reload_o_bat_ky_dau():
    """`nginx -s reload` nạp lại đúng bản render CŨ của chính tiến trình đó."""
    pham = []
    for sh in _cac_script():
        for so, d in enumerate(_doc(sh).splitlines(), 1):
            if "nginx -s reload" in d and not d.lstrip().startswith("#"):
                pham.append(f"{sh.relative_to(_GOC)}:{so}")
    assert not pham, f"còn `nginx -s reload`: {pham}"


# ---------------------------------------------------------------------------
# Lệnh vận hành ĐÃ CHẾT — cấm quay lại, kể cả trong TÀI LIỆU
# ---------------------------------------------------------------------------
#
# Guard cũ chỉ quét `scripts/*.sh`. Nhưng ba cần gạt hỏng nặng nhất của sự cố
# 12-08 không nằm trong script nào cả — chúng nằm trong RUNBOOK, dưới dạng lệnh
# mà người trực gõ tay lúc 2 giờ sáng. Thêm runbook vào `paths:` chỉ khiến CI
# CHẠY; nó không khiến CI BẮT được một lệnh đã chết quay lại.
#
# Quy ước để guard đọc được tài liệu mà không tự bắn vào chân: chỉ soi các dòng
# NẰM TRONG khối ``` và KHÔNG bắt đầu bằng `#`. Muốn nhắc "đừng dùng X" thì viết
# nó thành dòng chú thích hoặc để ngoài khối lệnh.
#
# Van thoát DUY NHẤT: dán `CO-Y-LENH-CHET` ngay trên dòng đó. Nó dành cho các ca
# ĐỐI CHỨNG — bài kiểm cố tình chạy lệnh đã chết để chứng minh nó không làm gì
# (E2E chạy `nginx -s reload` rồi cho thấy `POST /api/admissions/` vẫn 200).
# Van hẹp và ồn ào là có chủ đích: gõ được nó nghĩa là đã phải dừng lại và nghĩ.
_VAN_THOAT = "CO-Y-LENH-CHET"

_LENH_DA_CHET = [
    (
        r"nginx/conf\.d/default\.conf\.template",
        "đường template CŨ — đã chuyển sang nginx/templates/ và nay nằm trong image",
    ),
    (
        r"nginx -s reload",
        "nạp lại đúng bản render CŨ của chính tiến trình đó; `nginx -t` vẫn xanh",
    ),
    (
        r"restart\s+(-\S+\s+)*nginx\b",
        "`restart` tái dùng biến môi trường đã nướng vào container — cần gạt câm",
    ),
    (
        r"restart\s+(-\S+\s+)*backend\b",
        "`env_file` chỉ đọc lúc TẠO container; `restart` giữ ADMISSION_FROZEN cũ. "
        "Dùng `up -d --no-deps --wait backend`",
    ),
    (
        r"envsubst[^\n]*>\s*nginx/",
        "render trên host chính là thứ đẻ ra tệp ngoài git đã làm site chết",
    ),
    (
        r"cp\s+-r\s+nginx_conf_backup",
        "khôi phục vào một thư mục không còn được mount — im lặng không làm gì",
    ),
    (
        # Vòng 3 (13-10-2026): `docker restart` theo TÊN hay theo CID cùng họ với
        # `compose restart` — tái dùng biến môi trường + bản render đã nướng lúc
        # TẠO container. Guard cũ chỉ thấy `restart … nginx` theo TÊN, nên
        # `docker restart "$CID"` lọt. Ngoại lệ: chỉ các dòng trong `_NGOAI_LE_DOCKER_RESTART`.
        r"\bdocker\s+(container\s+)?restart\b",
        "`docker restart` (tên hay CID) tái dùng biến + bản render đã nướng lúc TẠO "
        "— chỉ dòng khai trong _NGOAI_LE_DOCKER_RESTART được miễn",
    ),
]

_TAI_LIEU_VAN_HANH = [
    "Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md",
    "Documents/PRODUCTION_DEPLOY_GUIDE.md",
    "tests-e2e/nginx-packaging/README.md",
]


def _dong_lenh_trong_tai_lieu(duong: Path) -> list[tuple[int, str]]:
    """Các dòng NẰM TRONG khối ``` và không phải chú thích."""
    ra: list[tuple[int, str]] = []
    trong_khoi = False
    for so, dong in enumerate(_doc(duong).splitlines(), 1):
        if dong.lstrip().startswith("```"):
            trong_khoi = not trong_khoi
            continue
        if trong_khoi and dong.strip() and not dong.lstrip().startswith("#"):
            if _VAN_THOAT in dong:
                continue
            ra.append((so, dong))
    return ra


def test_tai_lieu_van_hanh_khong_con_lenh_da_chet():
    """Ba cần gạt hỏng nặng nhất của 12-08 nằm trong RUNBOOK, không trong script.

    Chúng đều "thành công": `nginx -t` in *syntax is ok*, `reload` và `restart`
    trả 0 — trong khi `POST /api/admissions/` vẫn 200. Đã tái hiện đúng như vậy.
    Nên tài liệu vận hành phải bị canh y như mã nguồn.
    """
    da_soi = 0
    pham = []
    for ten in _TAI_LIEU_VAN_HANH:
        d = _GOC / ten
        if not d.is_file():
            continue
        da_soi += 1
        for so, dong in _dong_lenh_trong_tai_lieu(d):
            for mau, ly_do in _LENH_DA_CHET:
                if re.search(mau, dong):
                    pham.append(f"{ten}:{so}: {dong.strip()[:90]}  ← {ly_do}")
    assert da_soi, "không soi được tài liệu vận hành nào — guard đang xanh vô nghĩa"
    assert not pham, "còn lệnh vận hành đã chết trong tài liệu:\n  " + "\n  ".join(pham)


# Script chạm PRODUCTION. Luật ghim `-f` chỉ áp cho nhóm này.
#
# CỐ Ý loại `import-prod-to-dev.sh` và `fe-check.sh`: chúng làm việc trên stack
# DEV và *cần* `docker-compose.override.yml` được nạp — ghim `-f` vào đó là bẻ
# gãy chúng. Một luật áp bừa lên mọi script sẽ hoặc bị tắt đi, hoặc bị lách
# bằng ngoại lệ rải rác; danh sách tường minh thì đọc được và cãi được.
_SCRIPT_PRODUCTION = [
    "deploy.sh",
    # Cần gạt đóng băng (RUNBOOK §6.1b, §7.2): `up` thẳng backend và nginx đang phục vụ.
    "admission-freeze.sh",
    "setup-ssl.sh",
    "nginx-apply.sh",
    "nginx-verify.sh",
    "phase3-pre-deploy-snapshot.sh",
    "rollback-preflight.sh",
    # Gói D lượt D1 (D1.7): công cụ L1/L2 runbook lùi — chạy TRÊN máy chủ, tra container redis bằng
    # `docker compose ps` trong thư mục triển khai production.
    "reset-gen-lui-d1.sh",
    # Lượt L1b: đường DUY NHẤT dựng lại bốn dịch vụ ứng dụng khi lùi (RUNBOOK §8.1 Step 4/5/7).
    "rollback-up.sh",
    # RUNBOOK §8.5: đổi bản mà giữ nguyên dữ liệu.
    "rollback-keep-data.sh",
    # RUNBOOK §8.1 Step 3: đưa CSDL về một bản sao.
    "restore-db.sh",
]


def _co_lenh_compose(dong: str) -> bool:
    """Dòng TÀI LIỆU có gọi `docker compose` trực tiếp.

    Chỉ dùng cho tài liệu vận hành (.md), nơi mỗi dòng đã là một lệnh trần.
    Mã shell thật đi qua `_lenh_compose_trong_script` — xem hợp đồng ở đó.
    """
    if "docker compose" not in dong:
        return False
    # `command -v docker compose` là phép kiểm cài đặt, không phải lời gọi.
    if "command -v docker compose" in dong:
        return False
    return True


# ===========================================================================
# Bộ phân loại ngữ cảnh cho MÃ SHELL — hợp đồng tường minh
# ===========================================================================
# Bản trước hỏi `"docker compose" in dong` rồi thôi. Nó soi cả dòng THÔNG BÁO,
# và chưa đỏ lần nào chỉ vì văn bản của những dòng ấy TÌNH CỜ có sẵn
# `-f docker-compose.yml` — tức guard đã luôn soi nhầm, chỉ là chưa gặp dòng
# thông báo nào thiếu cờ.
#
# CỐ Ý KHÔNG ghi số lượng hay danh sách số dòng ở đây: `deploy.sh` còn đổi, mà
# một con số trong chú thích thì âm thầm cũ đi không ai biết. Bất biến được
# neo bằng TEST (xem `test_guard_compose_van_thay_du_hai_loai_o_deploy_sh`),
# không bằng câu chữ.
#
# HỢP ĐỒNG (dựa trên HÌNH DẠNG cú pháp, không dựa trên số dòng / tên hàm /
# câu chữ tiếng Việt cụ thể):
#
#   A. Ngữ cảnh MÃ (ngoài mọi trích dẫn, ngoài chú thích) ⇒ LÀ LỆNH.
#      Bao gồm: gọi trực tiếp · sau `if !` · trong `$( )` (kể cả khi `$( )`
#      nằm bên trong nháy kép) · gán mảng `X=(docker compose …)`.
#      Ngoại lệ duy nhất: `command -v docker compose` — phép kiểm cài đặt.
#
#   B. Trong CHUỖI TRÍCH DẪN — nháy kép HOẶC NHÁY ĐƠN, cùng một luật ⇒ chỉ
#      tính là "lệnh in cho operator / gán vào biến" khi có hình dạng
#      nhãn-rồi-lệnh mà người ta copy-paste được:
#        B1. KHÔNG nằm trong ngoặc đơn còn mở bên trong chuỗi ấy
#            (dấu ngoặc = lời chú thích phụ, không phải lệnh để chạy);
#        B2. đứng ở ĐẦU chuỗi (bỏ qua khoảng trắng) HOẶC ngay sau `": "`.
#      `error "… (docker compose ps -aq thất bại)"` trượt CẢ HAI: nó nằm trong
#      ngoặc, và không ở đầu chuỗi cũng không sau dấu hai chấm.
#
#      🔴 NHÁY ĐƠN PHẢI ĐI CHUNG LUẬT VỚI NHÁY KÉP. Bản trước bỏ qua toàn bộ
#      nháy đơn và vì thế FAIL-OPEN với cả wrapper lẫn gợi ý operator:
#      `DC='docker compose up -d'`, `COMPOSE='docker compose ps'`,
#      `log 'docker compose up -d'`, `echo 'docker compose ps'` đều lọt sạch.
#      Với shell thì `'…'` và `"…'` chỉ khác ở phép bung biến — khác biệt đó
#      KHÔNG liên quan gì tới việc chuỗi ấy có phải một lệnh hay không, nên
#      lấy nó làm cớ để miễn kiểm là tự mở một đường vòng.
#
#   C. Chú thích ⇒ bỏ qua.
#
#   D. FAIL-CLOSED: cú pháp mà bộ phân loại KHÔNG mô hình hoá (heredoc,
#      ANSI-C `$'…'`) mà lại chứa `docker compose` ⇒ trả về dạng UNSUPPORTED
#      để guard ĐỎ, tuyệt đối không im lặng coi là prose an toàn.
#
# Nếu ai đó cần nới hợp đồng, sửa ở đây và thêm ca hồi quy — đừng thêm ngoại lệ
# theo số dòng.
_NGU_CANH_MA = "ma"
_NGU_CANH_NHAY_KEP = "nhay_kep"
_NGU_CANH_NHAY_DON = "nhay_don"
_NGU_CANH_CHU_THICH = "chu_thich"


def _ngu_canh_tung_ky_tu(noi_dung: str) -> list[str]:
    """Gắn nhãn ngữ cảnh cho TỪNG ký tự của toàn bộ nội dung script.

    Nhận cả tệp chứ không nhận từng dòng: chuỗi và `$( )` đều có thể trải nhiều
    dòng, mà một regex "giả vờ hiểu nháy" chỉ đúng với dòng hiện tại là đúng cái
    bẫy đã cắn kho này.
    """
    n = len(noi_dung)
    nhan = [_NGU_CANH_MA] * n
    ngan_xep: list[str] = []          # ngữ cảnh cha khi bước vào `$( )`
    tt = _NGU_CANH_MA
    i = 0
    while i < n:
        c = noi_dung[i]

        if tt == _NGU_CANH_CHU_THICH:
            if c == "\n":
                tt = _NGU_CANH_MA
                nhan[i] = _NGU_CANH_MA
            else:
                nhan[i] = _NGU_CANH_CHU_THICH
            i += 1
            continue

        if tt == _NGU_CANH_NHAY_DON:
            nhan[i] = _NGU_CANH_NHAY_DON
            if c == "'":
                tt = _NGU_CANH_MA
            i += 1
            continue

        # Còn lại: ngữ cảnh MÃ hoặc NHÁY KÉP (hai chỗ duy nhất `$( )` mở được).
        if c == "\\" and i + 1 < n:
            nhan[i] = tt
            nhan[i + 1] = tt
            i += 2
            continue

        if c == "$" and i + 1 < n and noi_dung[i + 1] == "(":
            nhan[i] = nhan[i + 1] = _NGU_CANH_MA
            ngan_xep.append(tt)
            tt = _NGU_CANH_MA
            i += 2
            continue

        if c == ")" and ngan_xep:
            nhan[i] = _NGU_CANH_MA
            tt = ngan_xep.pop()
            i += 1
            continue

        if tt == _NGU_CANH_NHAY_KEP:
            nhan[i] = _NGU_CANH_NHAY_KEP
            if c == '"':
                tt = _NGU_CANH_MA
            i += 1
            continue

        nhan[i] = _NGU_CANH_MA
        if c == '"':
            tt = _NGU_CANH_NHAY_KEP
        elif c == "'":
            tt = _NGU_CANH_NHAY_DON
        elif c == "#" and (i == 0 or noi_dung[i - 1] in " \t\n;&|("):
            tt = _NGU_CANH_CHU_THICH
            nhan[i] = _NGU_CANH_CHU_THICH
        i += 1
    return nhan


def _lat_lenh_ma(noi_dung: str, vt: int) -> str:
    """Lấy nguyên một lệnh từ vị trí `vt`, NỐI các dòng tiếp nối `\\`."""
    ra: list[str] = []
    j, n = vt, len(noi_dung)
    while j < n:
        c = noi_dung[j]
        if c == "\\" and j + 1 < n and noi_dung[j + 1] == "\n":
            ra.append(" ")
            j += 2
            continue
        if c in "\n;":
            break
        ra.append(c)
        j += 1
    return "".join(ra)


def _lat_chuoi(noi_dung: str, nhan: list[str], vt: int) -> tuple[str, int]:
    """Nội dung chuỗi trích dẫn bao quanh `vt`, kèm độ lệch của `vt` trong đó.

    Dùng chung cho nháy kép LẪN nháy đơn: hai loại chỉ khác ở phép bung biến,
    còn câu hỏi "chuỗi này có phải một lệnh không" thì y hệt nhau.
    """
    loai = nhan[vt]
    d = vt
    while d > 0 and nhan[d - 1] == loai:
        d -= 1
    c = vt
    n = len(noi_dung)
    while c < n and nhan[c] == loai:
        c += 1
    return noi_dung[d:c], vt - d


def _la_goi_y_operator(chuoi: str, lech: int) -> bool:
    """Hợp đồng B: chuỗi này có đang IN MỘT LỆNH cho người trực không?"""
    truoc = chuoi[:lech]
    # B1 — nằm trong ngoặc đơn còn mở ⇒ là lời chú thích phụ, không phải lệnh.
    if truoc.count("(") > truoc.count(")"):
        return False
    # B2 — đầu chuỗi (bỏ khoảng trắng) hoặc ngay sau `": "`.
    if truoc.strip() == "":
        return True
    return truoc.endswith(": ")


def _cu_phap_khong_mo_hinh_hoa(noi_dung: str, vt: int) -> str | None:
    """Hợp đồng D: `docker compose` có đang nằm trong cú pháp CHƯA mô hình hoá?

    Trả về tên cú pháp (⇒ UNSUPPORTED, guard phải ĐỎ) hoặc None.
    """
    truoc = noi_dung[:vt]
    # heredoc: `<<EOF` / `<<-'EOF'` mở trước đó mà chưa thấy dấu đóng.
    for m in re.finditer(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", truoc):
        dau = m.group(2)
        # Dấu đóng đứng riêng một dòng.
        if not re.search(rf"^\s*{re.escape(dau)}\s*$", truoc[m.end():], re.M):
            return f"heredoc <<{dau}"
    # ANSI-C quoting `$'…'` — bộ quét coi `'` sau `$` như nháy đơn thường.
    if re.search(r"\$'[^']*$", truoc):
        return "ANSI-C $'…'"
    return None


def _lenh_compose_trong_script(noi_dung: str):
    """Sinh `(so_dong, doan_lenh)` cho MỌI lần `docker compose` là LỆNH thật.

    Chuỗi trả về của ca UNSUPPORTED cố ý KHÔNG chứa `-f docker-compose.yml`
    nên nó luôn làm guard đỏ — fail-closed theo hợp đồng D.
    """
    nhan = _ngu_canh_tung_ky_tu(noi_dung)
    moc = "docker compose"
    vt = noi_dung.find(moc)
    while vt != -1:
        loai = nhan[vt]
        so_dong = noi_dung.count("\n", 0, vt) + 1
        chua_ho_tro = _cu_phap_khong_mo_hinh_hoa(noi_dung, vt)
        if chua_ho_tro is not None:
            yield so_dong, f"UNSUPPORTED ({chua_ho_tro}) — bộ phân loại không đọc được ngữ cảnh này"
        elif loai == _NGU_CANH_MA:
            lenh = _lat_lenh_ma(noi_dung, vt)
            # Phép kiểm cài đặt, không phải lời gọi.
            if not noi_dung[:vt].rstrip().endswith("command -v"):
                yield so_dong, lenh
        elif loai in (_NGU_CANH_NHAY_KEP, _NGU_CANH_NHAY_DON):
            # Nháy đơn đi CHUNG luật với nháy kép — xem hợp đồng B.
            chuoi, lech = _lat_chuoi(noi_dung, nhan, vt)
            if _la_goi_y_operator(chuoi, lech):
                yield so_dong, chuoi.strip()
        vt = noi_dung.find(moc, vt + 1)


def test_lenh_compose_phai_ghim_docker_compose_yml():
    """Thiếu `-f docker-compose.yml` là Compose TỰ NẠP override DEV.

    Đo thật trong worktree này: cùng một lệnh
    `docker compose --env-file .env.production --profile production config`
      * KHÔNG `-f`: backend `command = uvicorn app.main:app --reload`,
        `APP_ENV = development`, và `docker-compose.override.yml` kéo theo
        `env_file: ./Backend_FastAPI/.env` + bind-mount mã nguồn;
      * CÓ `-f`:   `command = None`, `APP_ENV = None` (đúng ảnh production).
    Trên một máy chưa có `Backend_FastAPI/.env` thì lệnh đổ — ồn ào nhưng vô
    hại. Trên máy CÓ tệp đó, nó dựng cấu hình development trên production mà
    không báo gì cả. Đó mới là ca đáng sợ.

    Bao gồm cả `down`/`up -d` trần: trên prod, cặp ấy gỡ stack production rồi
    dựng stack dev lên thay.
    """
    pham = []
    for ten in _TAI_LIEU_VAN_HANH:
        d = _GOC / ten
        if not d.is_file():
            continue
        for so, dong in _dong_lenh_trong_tai_lieu(d):
            if _co_lenh_compose(dong) and "-f docker-compose.yml" not in dong:
                pham.append(f"{ten}:{so}: {dong.strip()[:90]}")
    da_soi_script = 0
    for sh in _cac_script():
        if sh.name not in _SCRIPT_PRODUCTION:
            continue
        da_soi_script += 1
        for so, lenh in _lenh_compose_trong_script(_doc(sh)):
            if "-f docker-compose.yml" not in lenh:
                pham.append(f"{sh.relative_to(_GOC)}:{so}: {lenh.strip()[:90]}")
    assert da_soi_script == len(_SCRIPT_PRODUCTION), (
        f"chỉ soi được {da_soi_script}/{len(_SCRIPT_PRODUCTION)} script production — "
        "một tên trong _SCRIPT_PRODUCTION đã bị đổi/xoá và guard đang canh hụt"
    )
    assert not pham, (
        "lệnh `docker compose` thiếu `-f docker-compose.yml` (Compose sẽ tự nạp "
        "docker-compose.override.yml của DEV):\n  " + "\n  ".join(pham)
    )


# ---------------------------------------------------------------------------
# Hồi quy cho bộ phân loại ngữ cảnh (hợp đồng A/B/C ở trên)
# ---------------------------------------------------------------------------
# Mỗi ca nuôi một mẩu shell tổng hợp vào `_lenh_compose_trong_script` và hỏi
# ĐÚNG MỘT câu. Không ca nào dựa vào số dòng, tên hàm, hay câu chữ hiện tại của
# `deploy.sh` — nếu guard chỉ đúng nhờ những thứ đó thì nó chưa hiểu ngữ cảnh.

def _bat(noi_dung: str) -> list[str]:
    """Các đoạn bị coi là LỆNH và THIẾU `-f docker-compose.yml`."""
    return [
        lenh
        for _, lenh in _lenh_compose_trong_script(noi_dung)
        if "-f docker-compose.yml" not in lenh
    ]


@pytest.mark.parametrize(
    "ten_ca,manh",
    [
        # (1) chẩn đoán trong ngoặc — chính là deploy.sh:515, KHÔNG được bắt.
        ("chẩn đoán trong ngoặc đơn",
         '''error "không liệt kê được container của service '$ten' (docker compose ps -aq thất bại)"'''),
        # (2) chú thích.
        ("chú thích", '# docker compose up -d rồi chờ healthy'),
        ("chú thích thụt lề", '    # dùng docker compose ps để xem trạng thái'),
        # (3) phép kiểm cài đặt.
        ("command -v", 'command -v docker compose >/dev/null 2>&1 || error "thiếu"'),
        # (4) văn xuôi có nhắc tên công cụ nhưng không phải lệnh in ra.
        ("văn xuôi giữa câu", 'log "nhớ rằng docker compose sẽ nạp override nếu thiếu cờ"'),
        ("văn xuôi trong ngoặc sau dấu hai chấm",
         'warn "Cảnh báo: bước này (docker compose sẽ tự nạp override) rất dễ sai"'),
        # Nháy đơn CHỈ sạch khi thật sự là văn xuôi — cùng luật với nháy kép.
        ("nháy đơn văn xuôi giữa câu",
         "echo 'hãy nhớ rằng docker compose có thể nạp override'"),
        ("nháy đơn văn xuôi trong ngoặc",
         "warn 'Cảnh báo: bước này (docker compose sẽ tự nạp override) rất dễ sai'"),
    ],
)
def test_guard_compose_khong_bat_nham_van_ban(ten_ca: str, manh: str) -> None:
    assert _bat(manh) == [], f"{ten_ca}: bắt nhầm văn bản không phải lệnh"


@pytest.mark.parametrize(
    "ten_ca,manh",
    [
        # (5) gọi trực tiếp.
        ("gọi trực tiếp", 'docker compose --profile production ps'),
        # (6) sau `if !`.
        ("sau if !", 'if ! docker compose exec -T postgres pg_isready; then\n  exit 1\nfi'),
        # (7) command substitution.
        ("command substitution", 'ds=$(docker compose ps -aq backend)'),
        ("command substitution trong nháy kép", 'echo "kết quả: $(docker compose ps -aq backend)"'),
        # (8) gán mảng / gán chuỗi.
        ("gán mảng", 'COMPOSE=(docker compose --env-file "$_ENV_FILE")'),
        ("gán mảng có gạch dưới", '_COMPOSE=(docker compose --env-file "$_ENV_FILE")'),
        # (9) gợi ý operator bắt đầu bằng `docker compose`.
        ("gợi ý đầu chuỗi", 'log "  docker compose --profile production logs -f"'),
        ("gợi ý đầu chuỗi qua cutover", 'cutover "  docker compose --profile production exec backend alembic upgrade head"'),
        ("gợi ý đầu chuỗi qua echo", 'echo "  docker compose exec postgres pg_restore -U qlts"'),
        # (10) gợi ý operator sau dấu hai chấm.
        ("gợi ý sau dấu hai chấm",
         'error "PostgreSQL không sẵn sàng.\n       Kiểm tra: docker compose --profile production ps postgres"'),
        ("gợi ý sau dấu hai chấm, câu dài",
         'error "mơ hồ.\n       Dọn container thừa rồi deploy lại: docker compose ps -a $ten"'),
        # 🔴 NHÁY ĐƠN — đường fail-open của bản trước. Bốn dạng chủ sở hữu nêu.
        ("wrapper nháy đơn DC=", "DC='docker compose up -d'"),
        ("wrapper nháy đơn COMPOSE=", "COMPOSE='docker compose ps'"),
        ("gợi ý nháy đơn qua log", "log 'docker compose up -d'"),
        ("gợi ý nháy đơn qua echo", "echo 'docker compose ps'"),
        ("gợi ý nháy đơn sau dấu hai chấm",
         "error 'PostgreSQL hỏng. Kiểm tra: docker compose ps postgres'"),
        ("nháy đơn thụt lề đầu chuỗi", "log '  docker compose --profile production ps'"),
    ],
)
def test_guard_compose_bat_khi_thieu_co(ten_ca: str, manh: str) -> None:
    assert _bat(manh), f"{ten_ca}: LỌT — thiếu `-f docker-compose.yml` mà guard im lặng"


@pytest.mark.parametrize(
    "ten_ca,manh",
    [
        ("heredoc không dấu nháy", "cat <<EOF\ndocker compose up -d\nEOF\n"),
        ("heredoc có dấu nháy", "cat <<'EOF'\ndocker compose ps\nEOF\n"),
        ("heredoc thụt lề", "cat <<-EOF\n\tdocker compose ps\nEOF\n"),
        ("ANSI-C quoting", "DC=$'docker compose ps\\n'"),
    ],
)
def test_guard_compose_cu_phap_la_thi_fail_closed(ten_ca: str, manh: str) -> None:
    """Hợp đồng D: cú pháp chưa mô hình hoá ⇒ ĐỎ, không im lặng cho qua.

    Đây là chỗ dễ sa vào bẫy nhất: "bộ quét không hiểu" và "chuỗi này an toàn"
    là HAI kết luận khác nhau, gộp chúng lại là tự mở một đường vòng.
    """
    ra = _bat(manh)
    assert ra, f"{ten_ca}: cú pháp lạ mà guard im lặng"
    assert any("UNSUPPORTED" in r for r in ra), (
        f"{ten_ca}: phải nói rõ là UNSUPPORTED chứ không đoán bừa, nhận: {ra}"
    )


@pytest.mark.parametrize(
    "ten_ca,manh",
    [
        ("gọi trực tiếp", 'docker compose -f docker-compose.yml --profile production ps'),
        ("sau if !", 'if ! docker compose -f docker-compose.yml exec -T postgres pg_isready; then\n  exit 1\nfi'),
        ("command substitution", 'ds=$(docker compose -f docker-compose.yml ps -aq backend)'),
        ("gán mảng", 'COMPOSE=(docker compose -f docker-compose.yml --env-file "$_ENV_FILE")'),
        ("gợi ý đầu chuỗi", 'log "  docker compose -f docker-compose.yml ps"'),
        ("gợi ý sau dấu hai chấm", 'error "hỏng.\n       Kiểm tra: docker compose -f docker-compose.yml ps postgres"'),
        ("nối dòng, cờ ở dòng đầu",
         'docker compose -f docker-compose.yml --profile production \\\n    up -d backend'),
        # Nháy đơn có cờ ⇒ phải XANH, nếu không luật mới thành "chặn tất".
        ("wrapper nháy đơn có cờ", "DC='docker compose -f docker-compose.yml up -d'"),
        ("gợi ý nháy đơn có cờ", "log '  docker compose -f docker-compose.yml ps'"),
        ("gợi ý nháy đơn sau hai chấm có cờ",
         "error 'hỏng. Kiểm tra: docker compose -f docker-compose.yml ps postgres'"),
    ],
)
def test_guard_compose_doi_chung_co_co_thi_xanh(ten_ca: str, manh: str) -> None:
    """Đối chứng: có `-f` thì KHÔNG được kêu.

    Thiếu nhóm ca này thì một bản vá "bắt tất" vẫn làm mọi ca ở trên xanh.
    """
    assert _bat(manh) == [], f"{ten_ca}: kêu oan một lệnh đã ghim đúng cờ"


def test_guard_compose_van_thay_du_hai_loai_o_deploy_sh():
    """Tripwire thay cho con số trong chú thích.

    Chú thích ghi "bốn dòng string" đã lỗi thời trong im lặng (thật ra là bảy).
    Nên bất biến được neo bằng PHÉP ĐO, không bằng câu chữ: guard phải còn nhìn
    thấy CẢ HAI loại trong `deploy.sh` — lệnh trong ngữ cảnh mã, VÀ gợi ý
    operator nằm trong chuỗi. Mất một loại nghĩa là bộ phân loại vừa câm đi một
    nửa, dù mọi ca tổng hợp vẫn xanh.
    """
    d = _GOC / "scripts" / "deploy.sh"
    if not d.is_file():
        pytest.skip("không có scripts/deploy.sh")
    noi_dung = _doc(d)
    nhan = _ngu_canh_tung_ky_tu(noi_dung)
    so_dong_thay = {so for so, _ in _lenh_compose_trong_script(noi_dung)}
    assert so_dong_thay, "guard không thấy lệnh `docker compose` nào — chắc chắn đã câm"

    trong_ma, trong_chuoi = 0, 0
    for so in so_dong_thay:
        vt = 0
        for _ in range(so - 1):
            vt = noi_dung.index("\n", vt) + 1
        het = noi_dung.find("\n", vt)
        het = len(noi_dung) if het == -1 else het
        k = noi_dung.find("docker compose", vt, het)
        if k == -1:
            continue
        if nhan[k] == _NGU_CANH_MA:
            trong_ma += 1
        else:
            trong_chuoi += 1

    assert trong_ma > 0, "không còn thấy lệnh nào trong ngữ cảnh MÃ"
    assert trong_chuoi > 0, (
        "không còn thấy gợi ý operator nào trong chuỗi — nhánh B của hợp đồng "
        "đã chết mà các ca tổng hợp không phát hiện ra"
    )
    # Mọi thứ guard thấy trong tệp thật đều PHẢI đã ghim cờ (nếu không, ca đích
    # `test_lenh_compose_phai_ghim_docker_compose_yml` đang đỏ).
    assert _bat(noi_dung) == [], f"deploy.sh có lệnh thiếu cờ: {_bat(noi_dung)}"


def test_guard_compose_van_thay_dong_515_la_khong_phai_lenh():
    """Neo vào tệp THẬT: dòng chẩn đoán của `deploy.sh` không được tính là lệnh.

    Ca này cố ý đọc `scripts/deploy.sh` thật thay vì một mẩu tổng hợp — nếu ai
    đó sửa wording của dòng ấy để né guard thay vì sửa guard, ca tổng hợp vẫn
    xanh còn ca này sẽ đổi nghĩa và bắt phải đọc lại.
    """
    d = _GOC / "scripts" / "deploy.sh"
    if not d.is_file():
        pytest.skip("không có scripts/deploy.sh")
    noi_dung = _doc(d)
    assert "(docker compose ps -aq thất bại)" in noi_dung, (
        "dòng chẩn đoán đã bị đổi wording — guard phải được kiểm lại theo HÌNH "
        "DẠNG, không phải theo câu chữ này"
    )
    so_dong = [so for so, _ in _lenh_compose_trong_script(noi_dung)]
    dong_chan_doan = noi_dung[: noi_dung.index("(docker compose ps -aq thất bại)")].count("\n") + 1
    assert dong_chan_doan not in so_dong, (
        f"dòng {dong_chan_doan} là câu chẩn đoán trong ngoặc, không phải lệnh"
    )


def test_tai_lieu_khong_bao_dat_bien_ma_khong_ai_doc():
    """Một `export` mà không ai đọc là một quy trình xanh nhưng không làm gì.

    Ca thật: §8.1 Step 3 bảo người trực
        export BACKEND_IMAGE_TAG=pre-admission-cutover-${DATE}
        export FRONTEND_IMAGE_TAG=...
        docker compose ... down && docker compose ... up -d
    nhưng `docker-compose.yml` KHÔNG hề đọc hai biến ấy — bốn service ứng dụng
    chỉ khai `build:`, không khai `image:`. Đo thật: render compose với hai tag
    giả cho `services.backend.image` = None, và `grep -c IMAGE_TAG` = 0. Nên
    rollback "recommended" chỉ dựng lại đúng ảnh hiện hành. Ba lệnh, ba lần
    exit 0, và phiên bản cũ không hề quay lại.

    Luật: biến được `export` trong khối lệnh của tài liệu vận hành phải hoặc
    được `docker-compose.yml` nội suy, hoặc được chính tài liệu ấy dùng lại ở
    một dòng lệnh khác.
    """
    compose_tho = _doc(_COMPOSE)
    pham = []
    for ten in _TAI_LIEU_VAN_HANH:
        d = _GOC / ten
        if not d.is_file():
            continue
        dong_lenh = _dong_lenh_trong_tai_lieu(d)
        for so, dong in dong_lenh:
            m = re.match(r"\s*export\s+([A-Z_][A-Z0-9_]*)=", dong)
            if not m:
                continue
            bien = m.group(1)
            if f"${{{bien}" in compose_tho:
                continue
            dung_lai = any(
                s2 != so and re.search(r"\$\{?" + bien + r"\b", d2)
                for s2, d2 in dong_lenh
            )
            if not dung_lai:
                pham.append(f"{ten}:{so}: export {bien} — không ai đọc biến này")
    assert not pham, (
        "tài liệu bảo đặt biến mà không cơ chế nào tiêu thụ:\n  " + "\n  ".join(pham)
    )


# Ngoại lệ HẸP cho `docker restart`: (tệp, dòng lệnh NGUYÊN VĂN sau khi bỏ thụt
# lề) — mỗi cặp phải xuất hiện ĐÚNG MỘT lần. Lý do của dòng `deploy.sh`: nhánh
# lùi (pha CHƯA migrate) của `scripts/deploy.sh` khởi động lại CHÍNH container
# nginx cũ (theo CID ghi ở Step 4c, cùng ảnh, cùng bản render) để nó phân giải
# lại `upstream backend` khi IP backend đổi sau `docker start` — KHÔNG phải cách
# (vòng 6: lời gọi được bọc `timeout` với hạn riêng QLTS_HAN_NGINX_RESTART; dòng ngoại
# lệ đổi theo, vẫn ĐÚNG MỘT lời gọi, và `docker restart` vẫn nằm NGUYÊN VĂN trong dòng
# để mẫu của guard thấy nó — gói vào một hàm bọc sẽ giấu lời gọi khỏi guard)
# áp cấu hình (việc đó chỉ qua `nginx-apply.sh`), và kết quả được ĐO ngay sau qua
# SNI thật. Thêm một `docker restart` khác, chép dòng này lần hai, hay mang nó
# sang tệp khác ⇒ đỏ. Dòng này biến mất ⇒ cũng đỏ (ngoại lệ chết phải dọn).
#
# `scripts/rollback-keep-data.sh`: cùng một việc, sau khi `rollback-up.sh` vừa tạo lại bốn dịch vụ ứng dụng.
# `nginx-apply.sh` chỉ dựng lại nginx khi ảnh hoặc biến khác, nên nginx đang chạy sẵn đúng ảnh sẽ giữ địa chỉ cũ
# mãi. Cấu hình vẫn chỉ đi qua `nginx-apply.sh` ở bước kế, và trang web được đo qua SNI thật ở bước cuối.
_MAU_DOCKER_RESTART = r"\bdocker\s+(container\s+)?restart\b"
_NGOAI_LE_DOCKER_RESTART = frozenset({
    ("scripts/deploy.sh", 'timeout -k 5 "$_DCG_HAN_NGINX_RESTART" docker restart -t 10 "$_DCG_NGINX_CID" >/dev/null && kq=0 || kq=$?'),
    ("scripts/rollback-keep-data.sh", 'docker restart -t 10 "$nginx_cid" >/dev/null || echo "không khởi động lại được nginx" >&2'),
})
assert any(m == _MAU_DOCKER_RESTART for m, _ in _LENH_DA_CHET), "mẫu docker restart rời _LENH_DA_CHET"


def _dong_lenh_logic(noi_dung: str) -> list[tuple[int, str]]:
    """Dòng LỆNH logic: nối các dòng tiếp `\\` — `docker \\` + `restart …` là MỘT lệnh."""
    ra: list[tuple[int, str]] = []
    gom: list[str] = []
    bat_dau = 0
    for so, dong in enumerate(noi_dung.splitlines(), 1):
        if not gom:
            bat_dau = so
        if dong.rstrip().endswith("\\") and not dong.lstrip().startswith("#"):
            gom.append(dong.rstrip()[:-1].strip())
            continue
        gom.append(dong.strip())
        ra.append((bat_dau, " ".join(x for x in gom if x)))
        gom = []
    if gom:
        ra.append((bat_dau, " ".join(x for x in gom if x)))
    return ra


def _quet_lenh_da_chet(
    cac_tep: list[tuple[str, str]],
    ngoai_le: frozenset = _NGOAI_LE_DOCKER_RESTART,
) -> list[str]:
    """Quét (tên tương đối, nội dung) theo `_LENH_DA_CHET`; trả danh sách vi phạm."""
    pham: list[str] = []
    da_dung: dict[tuple[str, str], int] = {}
    for ten, noi_dung in cac_tep:
        for so, dong in _dong_lenh_logic(noi_dung):
            if dong.startswith("#") or _VAN_THOAT in dong:
                continue
            for mau, ly_do in _LENH_DA_CHET:
                if not re.search(mau, dong):
                    continue
                if mau == _MAU_DOCKER_RESTART and (ten, dong) in ngoai_le:
                    da_dung[(ten, dong)] = da_dung.get((ten, dong), 0) + 1
                    continue
                pham.append(f"{ten}:{so}: {dong[:90]}  ← {ly_do}")
    for (ten, dong) in sorted(ngoai_le):
        n = da_dung.get((ten, dong), 0)
        if n != 1:
            pham.append(f"{ten}: ngoại lệ `docker restart` xuất hiện {n} lần (phải ĐÚNG 1): {dong[:70]}")
    return pham


def _cac_script_va_noi_dung() -> list[tuple[str, str]]:
    return [(sh.relative_to(_GOC).as_posix(), _doc(sh)) for sh in _cac_script()]


def test_script_khong_con_lenh_da_chet():
    """Cùng bộ luật, áp lên `scripts/*.sh` (theo dòng LỆNH logic, có ngoại lệ hẹp)."""
    assert _cac_script(), "không thấy scripts/*.sh — guard đang xanh vô nghĩa"
    pham = _quet_lenh_da_chet(_cac_script_va_noi_dung())
    assert not pham, "còn lệnh đã chết trong scripts:\n  " + "\n  ".join(pham)


# --- Kiểm ngược guard `docker restart` — mỗi ca vi phạm ĐÚNG MỘT bất biến ------
_DONG_NGOAI_LE = 'timeout -k 5 "$_DCG_HAN_NGINX_RESTART" docker restart -t 10 "$_DCG_NGINX_CID" >/dev/null && kq=0 || kq=$?'


def _ban_deploy_va_con_lai() -> tuple[str, list[tuple[str, str]]]:
    tep = _cac_script_va_noi_dung()
    deploy = [nd for ten, nd in tep if ten == "scripts/deploy.sh"]
    assert len(deploy) == 1, "không thấy scripts/deploy.sh"
    assert deploy[0].count(_DONG_NGOAI_LE) == 1, "dòng ngoại lệ không còn ĐÚNG MỘT lần trong deploy.sh"
    return deploy[0], [(t, nd) for t, nd in tep if t != "scripts/deploy.sh"]


@pytest.mark.parametrize(
    "ten_ca,them",
    [
        ("thêm một `docker restart` theo CID nginx khác", '    docker restart "$_DCG_NGINX_CID" >/dev/null\n'),
        ("`docker container restart`", '    docker container restart "$_DCG_NGINX_CID"\n'),
        ("xuống dòng giữa `docker` và `restart`", '    if ! docker \\\n        restart "$_DCG_NGINX_CID"; then :; fi\n'),
        ("chép ĐÚNG dòng ngoại lệ lần hai", "        " + _DONG_NGOAI_LE + "\n"),
        # Vòng 6: bọc `timeout` KHÔNG được làm guard mù — một lời gọi thứ hai cũng bọc
        # `timeout` (khác hạn) vẫn phải đỏ.
        ("lời gọi thứ hai cũng bọc timeout", '        timeout -k 5 60 docker restart -t 10 "$_DCG_NGINX_CID" >/dev/null || true\n'),
    ],
)
def test_kiem_nguoc_docker_restart_ngoai_ngoai_le_thi_do(ten_ca: str, them: str):
    deploy, con_lai = _ban_deploy_va_con_lai()
    assert _quet_lenh_da_chet([("scripts/deploy.sh", deploy)] + con_lai) == [], "bản gốc phải xanh"
    pham = _quet_lenh_da_chet([("scripts/deploy.sh", deploy + them)] + con_lai)
    assert pham, f"{ten_ca}: guard KHÔNG đỏ — `docker restart` lọt"


def test_kiem_nguoc_dong_ngoai_le_mang_sang_tep_khac_thi_do():
    deploy, con_lai = _ban_deploy_va_con_lai()
    pham = _quet_lenh_da_chet(
        [("scripts/deploy.sh", deploy), ("scripts/nginx-apply.sh", "        " + _DONG_NGOAI_LE + "\n")]
    )
    assert any(p.startswith("scripts/nginx-apply.sh:") for p in pham), pham


def test_kiem_nguoc_bo_ngoai_le_thi_dong_phuc_hoi_bi_bat():
    """Không có ngoại lệ ⇒ mỗi dòng được miễn thành ĐÚNG MỘT vi phạm, không hơn: ngoại lệ HẸP và CẦN."""
    pham = _quet_lenh_da_chet(_cac_script_va_noi_dung(), ngoai_le=frozenset())
    assert sorted(p.split(":", 1)[0] for p in pham) == sorted(ten for ten, _ in _NGOAI_LE_DOCKER_RESTART), pham
    assert all("nginx" in p.lower() for p in pham), pham


def test_kiem_nguoc_ngoai_le_chet_thi_do():
    deploy, con_lai = _ban_deploy_va_con_lai()
    pham = _quet_lenh_da_chet([("scripts/deploy.sh", deploy.replace(_DONG_NGOAI_LE, "if ! true; then"))] + con_lai)
    assert any("xuất hiện 0 lần" in p for p in pham), pham


# ---------------------------------------------------------------------------
# setup-ssl.sh: bốn tính chất, mỗi cái từng là một ca hỏng thật
# ---------------------------------------------------------------------------

_SETUP_SSL = _GOC / "scripts" / "setup-ssl.sh"


@pytest.fixture(scope="module")
def ma_setup_ssl() -> str:
    if not _SETUP_SSL.is_file():
        pytest.skip("không có scripts/setup-ssl.sh")
    return _ma_lenh(_SETUP_SSL)


def test_setup_ssl_certbot_khong_keo_nginx_production_len(ma_setup_ssl: str):
    """`certbot` khai `depends_on: nginx` — thiếu `--no-deps` là tranh cổng 80.

    Ở bước bootstrap, chứng thư chưa tồn tại nên nginx production còn chưa khởi
    động nổi; đồng thời container bootstrap đang giữ cổng 80.

    Và `--entrypoint certbot` là bắt buộc: service này override entrypoint thành
    vòng lặp `certbot renew … sleep 12h`. `run` chỉ thay COMMAND chứ không thay
    ENTRYPOINT, nên thiếu cờ ấy thì `certonly …` chỉ là đối số không được thực
    thi — chứng thư không bao giờ được cấp, mà lệnh vẫn "chạy xong".
    """
    lenh = [d for d in ma_setup_ssl.splitlines() if "run --rm" in d and "certbot" in d]
    assert lenh, "setup-ssl.sh không còn lệnh `run --rm ... certbot`"
    for d in lenh:
        assert "--no-deps" in d, f"thiếu `--no-deps`: {d.strip()}"
        assert "--entrypoint certbot" in d, f"thiếu `--entrypoint certbot`: {d.strip()}"


def test_setup_ssl_chay_lai_duoc_khi_chung_thu_da_ton_tai(ma_setup_ssl: str):
    """Không có `--keep-until-expiring` thì lần chạy thứ hai tự khoá mình.

    `certonly --non-interactive` gặp một lineage trùng khít và chưa gần hết hạn
    sẽ rơi vào lời nhắc tương tác, `NoninteractiveDisplay` biến nó thành
    `MissingCommandlineFlag`, và người vận hành đọc thông điệp lỗi rồi đi mò DNS.
    Ca này rất dễ gặp vì Step 5 là một cổng CỨNG: hỏng ở đó thì phản xạ đầu tiên
    là chạy lại script.
    """
    assert "--keep-until-expiring" in ma_setup_ssl, (
        "certbot thiếu `--keep-until-expiring` — chạy lại script sẽ chết ở Step 3 "
        "với một thông điệp chỉ sai hướng"
    )


def test_setup_ssl_khoi_dong_nginx_KEM_theo_upstream(ma_setup_ssl: str):
    """Trên VPS mới upstream chưa chạy ⇒ nginx `[emerg] host not found` lúc nạp config.

    `nginx/nginx.conf` khai `upstream backend { server backend:8000; }` và nginx
    phân giải hostname upstream NGAY LÚC NẠP CONFIG, vô điều kiện. Nên setup-ssl.sh
    phải gọi nginx-apply.sh với `QLTS_NGINX_NO_DEPS=0` (bật Nhịp 0: dựng upstream
    CÒN THIẾU trước khi đụng nginx).

    Gói dọn nhỏ 09-12-2026 — vế thứ hai ĐỔI: bản trước đòi "`up nginx` của
    setup-ssl.sh KHÔNG mang `--no-deps`" (vế ấy vô đối tượng: setup-ssl.sh không
    còn lệnh `up nginx` nào, và nay trái hẳn luật — bước nginx của nginx-apply.sh
    LUÔN `--no-deps`, khoá ở `test_nhip3_luon_no_deps`). Thay bằng: setup-ssl.sh
    KHÔNG tự `up` service `nginx` — bàn giao chỉ đi qua nginx-apply.sh (cổng
    candidate + Nhịp 0 không thay container ứng dụng).
    """
    assert "QLTS_NGINX_NO_DEPS=0" in ma_setup_ssl, (
        "setup-ssl.sh phải gọi nginx-apply.sh với QLTS_NGINX_NO_DEPS=0 — trên VPS "
        "mới thì backend/frontend chưa chạy, và nginx không nạp nổi config"
    )
    for d in ma_setup_ssl.splitlines():
        tok = [t.strip("\"';") for t in d.split()]
        if "up" not in tok:
            continue
        # Chỉ đối số của CHÍNH lệnh `up` — dừng ở toán tử nối lệnh: lệnh bootstrap
        # nối `|| error "… nginx bootstrap …"`, chữ `nginx` trong câu báo lỗi không
        # phải tên service.
        doi_so: list[str] = []
        for t in tok[tok.index("up") + 1 :]:
            if t in ("||", "&&", "|", ""):
                break
            doi_so.append(t)
        if "nginx" in doi_so:
            raise AssertionError(
                "setup-ssl.sh tự `up` service nginx — đi vòng cổng candidate của "
                f"nginx-apply.sh: {d.strip()}"
            )


def test_setup_ssl_bat_lai_container_last_good_khi_hong(ma_setup_ssl: str):
    """Script này dừng nginx — nên mọi đường thoát khác 0 phải bật lại nó.

    Bản trước chỉ trap dọn bootstrap: bootstrap hỏng, certbot hỏng, candidate
    hỏng hay bàn giao hỏng đều để lại một máy chủ KHÔNG có nginx nào chạy, mà
    người vận hành không được báo là mình cần bật lại.
    """
    assert re.search(r"trap\s+\S*khoi_phuc\S*\s+EXIT", ma_setup_ssl), (
        "trap EXIT phải gọi hàm khôi phục last-good, không chỉ dọn bootstrap"
    )
    # Neo vào ĐẦU DÒNG: script còn một dòng `echo "... docker start $_CID..."`
    # để chỉ cho người vận hành cách chạy tay. Một biểu thức không neo sẽ khớp
    # đúng dòng thông báo ấy và xanh cả khi lệnh thật đã bị thay bằng `up -d`.
    # Chính bài đột biến đã lộ ra chỗ này — cùng lớp lỗi mà đợt review tìm thấy
    # ở guard `_vi_tri("scripts/deploy.sh")` của bản trước.
    assert re.search(
        r"^\s*(if\s+!\s+)?docker start\s+\"\$_CID_NGINX_CU\"", ma_setup_ssl, re.M
    ), (
        "phải `docker start` ĐÚNG container cũ theo ID đã ghi lại — `up -d` có "
        "thể dựng một container khác từ một cấu hình khác, đó không phải last-good"
    )
    assert "_DA_BAN_GIAO=1" in ma_setup_ssl, (
        "phải có cờ đánh dấu đã bàn giao xong, nếu không trap sẽ bật lại container "
        "cũ ngay cả trên đường thoát THÀNH CÔNG"
    )
    # Cờ chỉ được bật SAU khi nginx-apply.sh đạt.
    vt_apply = ma_setup_ssl.index("nginx-apply.sh")
    vt_co = ma_setup_ssl.index("_DA_BAN_GIAO=1")
    assert vt_apply < vt_co, (
        "cờ bàn giao được bật TRƯỚC khi nginx-apply.sh chứng minh container mới "
        "phục vụ được — trap sẽ im lặng ở đúng lúc cần nó nhất"
    )


# ---------------------------------------------------------------------------
# setup-ssl.sh Step 0: ẢNH phải dựng được TRƯỚC cổng 80 và TRƯỚC ACME
# ---------------------------------------------------------------------------
# Đo thật trên bản trước: `grep -c build scripts/setup-ssl.sh` = 0 — script chưa
# bao giờ dựng ảnh nginx. Thiệt hại KHÔNG phải hạn mức Let's Encrypt
# (`--keep-until-expiring` đã lo), mà là đường lùi: chứng thư đã cấp ở Step 3,
# bootstrap đã gỡ ở Step 4, Step 5 đỏ vì ảnh cũ/không có, `_DA_BAN_GIAO` còn 0 ⇒
# trap bật lại container nginx CŨ — mà trên VPS mới thì KHÔNG CÓ container cũ
# nào, nên trap lặng lẽ không làm gì và máy chủ ở lại KHÔNG có nginx.
#
# Guard TĨNH không đủ cho nhóm này: câu hỏi là "build có xảy ra TRƯỚC lệnh chạm
# nginx đang chạy không", tức một câu hỏi về THỨ TỰ THỰC THI. Nên các ca dưới
# đây CHẠY THẬT `setup-ssl.sh` với `docker` và `git` GIẢ trên PATH, rồi so VỊ
# TRÍ trong nhật ký argv — không so sự có mặt (một guard chỉ hỏi "có dòng build
# không" vẫn xanh khi dòng ấy nằm ở Step 5).
#
# Không certbot thật, không build/recreate nginx thật, không `docker compose up`
# thật: mọi lời gọi `docker` đều dừng ở stub.

# Thân RIÊNG của sân khấu `setup-ssl.sh`: các cần gạt build/pull/certbot và ngữ
# nghĩa `compose ps` của riêng nó (có `nginx-bootstrap`, và `nginx` CÓ THỂ vắng
# mặt — đó là kịch bản VPS mới).
#
# LÕI dùng chung đã `exit` trước khi tới đây cho `inspect`/`image`/`history`/
# `exec`/`run` — tức đúng những lệnh mà G1/G2 của `nginx-apply.sh` gọi ở Step 5.
# `setup-ssl.sh` không gọi `docker run` trần (certbot đi qua `docker compose
# run`, nên `$1` là `compose` và rơi xuống đây), nên LÕI không nuốt cần gạt nào.
_THAN_STUB_SSL = r"""
_a="$*"
case "$_a" in
    # Step 0a-1 (gói dọn nhỏ lượt 2): container ứng dụng — có ⇒ máy ĐANG PHỤC VỤ.
    # Mặc định RỖNG = máy TRỐNG, nên mọi ca cũ của sân khấu này giữ nguyên nghĩa.
    *"ps -aq backend frontend celery-worker celery-beat"*)
        [ "${STUB_PS_UNG_DUNG_RC:-0}" = "0" ] || exit "$STUB_PS_UNG_DUNG_RC"
        if [ -n "${STUB_CID_UNG_DUNG:-}" ]; then echo "$STUB_CID_UNG_DUNG"; fi
        exit 0 ;;
    # Step 0a-1b (sửa Codex K3): container celery — chỉ hỏi khi THIẾU marker. Mặc
    # định RỖNG (setup-ssl.sh không bao giờ tạo celery).
    *"ps -aq celery-worker celery-beat"*)
        [ "${STUB_PS_CELERY_RC:-0}" = "0" ] || exit "$STUB_PS_CELERY_RC"
        if [ -n "${STUB_CID_CELERY:-}" ]; then echo "$STUB_CID_CELERY"; fi
        exit 0 ;;
    *" build "*|*" build")
        exit "${STUB_BUILD_RC:-0}" ;;
    *" pull "*|*" pull")
        exit "${STUB_PULL_RC:-0}" ;;
    *certonly*)
        exit "${STUB_CERTBOT_RC:-0}" ;;
    # Nhánh riêng phải đứng TRƯỚC nhánh chung: `*"ps -q nginx"*` có dấu sao hai
    # đầu nên nó khớp luôn cả `ps -q nginx-candidate`.
    *"ps -aq nginx-bootstrap"*|*"ps -q nginx-bootstrap"*)
        echo "cid-bootstrap-0001"; exit 0 ;;
    *"ps -aq nginx-candidate"*|*"ps -q nginx-candidate"*)
        echo "cid-candidate-0001"; exit 0 ;;
    *"ps -aq nginx"*|*"ps -q nginx"*)
        if [ -n "${STUB_CID_NGINX:-}" ]; then echo "$STUB_CID_NGINX"; fi
        exit 0 ;;
esac
exit 0
"""

_STUB_DOCKER = _ma_stub_docker("", _THAN_STUB_SSL)

# Container id mà `compose ps` của sân khấu setup-ssl trả về — khai ở đây để ca
# kiểm neo được vào ĐÚNG hai container mà cổng đồng nhất (G2) phải đọc.
_CID_CANDIDATE_SSL = "cid-candidate-0001"
_CID_NGINX_SSL = "cid-nginx-0001"

_STUB_GIT = r"""#!/usr/bin/env bash
# `git` GIẢ: trạng thái cây nguồn do biến môi trường quyết định.
printf 'git %s\n' "${*//$'\n'/ }" >> "$QLTS_STUB_LOG"
case "${1:-}" in
    rev-parse)
        if [ "${STUB_GIT_REV_RC:-0}" != "0" ]; then exit "${STUB_GIT_REV_RC}"; fi
        echo "${STUB_GIT_SHA:-1111111111111111111111111111111111111111}"
        exit 0 ;;
    status)
        # Step 0a-1 hỏi tệp ĐƯỢC THEO DÕI trên CẢ cây (`--untracked-files=no`) —
        # biến RIÊNG, để một ca phá được đúng phép kiểm ấy mà cổng cây nguồn
        # (0a, `status --porcelain -- <build context>`) không nhìn thấy gì.
        case " $* " in
            *" --untracked-files=no "*)
                if [ -n "${STUB_GIT_BAN_THEO_DOI:-}" ]; then printf '%s\n' "$STUB_GIT_BAN_THEO_DOI"; fi
                exit "${STUB_GIT_STATUS_THEO_DOI_RC:-0}" ;;
        esac
        if [ -n "${STUB_GIT_BAN:-}" ]; then printf '%s\n' "$STUB_GIT_BAN"; fi
        exit "${STUB_GIT_STATUS_RC:-0}" ;;
    ls-files)
        if [ -n "${STUB_GIT_CHUA_THEO_DOI:-}" ]; then printf '%s\n' "$STUB_GIT_CHUA_THEO_DOI"; fi
        exit "${STUB_GIT_LS_RC:-0}" ;;
esac
exit 0
"""


def _moi_truong_gia(tmp_path: Path, **bien: str) -> tuple[dict, Path]:
    """PATH có `docker`/`git` giả, `.env` giả, và một nhật ký argv rỗng.

    Step 5 của `setup-ssl.sh` gọi THẬT sang `scripts/nginx-apply.sh`, và script
    ấy mang cổng NỘI DUNG (G1) + cổng ĐỒNG NHẤT (G2). Nên sân khấu này phải
    dựng đủ thứ để một lượt chạy ĐẠT là đạt vì đúng lý do:
      * cây "ảnh" chụp byte-nguyên từ `nginx/` THẬT của kho — G1 chiều xuôi so
        sha256 từng tệp, nên một bản "gần đúng" là đỏ;
      * cùng cây ấy KHÔNG có tệp nào ngoài bảng COPY + bốn tệp của ảnh nền —
        G1 chiều ngược gọi là mồ côi ngay nếu có;
      * lịch sử build có đuôi TRÙNG KHÍT lịch sử ảnh nền — `_dich_copy_trong_lich_su`
        fail-closed khi đuôi lệch;
      * `STUB_ANH_CANDIDATE` = `STUB_ANH_NGINX` = MỘT image id `sha256:` +
        64 hex — G2 từ chối cả khi hai bên lệch lẫn khi giá trị không đúng dạng.
    Mọi giá trị đều đi qua `**bien`, nên ca kiểm ngược nào muốn phá đúng MỘT
    trong bốn thứ trên vẫn phá được bằng một biến duy nhất.
    """
    shim = tmp_path / "shim"
    shim.mkdir(parents=True, exist_ok=True)
    for ten, ma in (("docker", _STUB_DOCKER), ("git", _STUB_GIT)):
        p = shim / ten
        p.write_text(ma, encoding="utf-8", newline="\n")
        p.chmod(0o755)
    nhat_ky = tmp_path / "argv.log"
    nhat_ky.write_text("", encoding="utf-8", newline="\n")
    env_gia = tmp_path / "gia.env"
    env_gia.write_text(
        "DOMAIN=vi-du.test\nCERTBOT_EMAIL=ops@vi-du.test\n",
        encoding="utf-8",
        newline="\n",
    )
    # Sân khấu ảnh dùng CHUNG bộ dựng với nhóm `_chay_apply` — một bản thứ hai
    # sẽ trôi khỏi bản đầu, và bản ở đây (không có ca đột biến riêng) trôi trước.
    san = tmp_path / "san-anh"
    san.mkdir(parents=True, exist_ok=True)
    _dung_cay_anh(_THU_MUC_NGINX, san)
    _ghi_lich_su_anh(_THU_MUC_NGINX, san)
    # Thư mục marker của deploy.sh (Step 0a-1 đọc `$QLTS_ROLLBACK_OPS_DIR/
    # last-deploy.marker`). LUÔN trỏ vào thư mục tạm — mặc định của script là
    # `/opt/qlts-ops/rollback` THẬT, mà một máy chạy test có thể có. Rỗng = không
    # có marker; ca nào cần thì ghi vào qua `_ghi_marker`.
    ops = tmp_path / "ops"
    ops.mkdir(parents=True, exist_ok=True)
    moi = {
        **os.environ,
        # PATH ở dạng BẢN ĐỊA (Windows dùng `;`), còn các biến dưới đi thẳng
        # vào bash nên phải ở dạng POSIX.
        "PATH": str(shim) + os.pathsep + os.environ.get("PATH", ""),
        "MSYS_NO_PATHCONV": "1",
        "QLTS_STUB_LOG": nhat_ky.as_posix(),
        "QLTS_COMPOSE_ENV_FILE": env_gia.as_posix(),
        "QLTS_ROLLBACK_OPS_DIR": ops.as_posix(),
        **_bien_mo_hinh_anh(_THU_MUC_NGINX, san),
        "STUB_ANH_CANDIDATE": _ANH_A,
        "STUB_ANH_NGINX": _ANH_A,
    }
    for thua in ("QLTS_COMPOSE_EXTRA", "QLTS_SSL_KIEM_CAY_NGUON"):
        moi.pop(thua, None)
    moi.update({k: str(v) for k, v in bien.items()})
    return moi, nhat_ky


def _chay_setup_ssl(
    tmp_path: Path, duong: Path | None = None, **bien: str
) -> tuple[int, str, list[str]]:
    """CHẠY THẬT `setup-ssl.sh`; trả `(rc, log người đọc, nhật ký argv)`."""
    moi, nhat_ky = _moi_truong_gia(tmp_path, **bien)
    kb = duong or _SETUP_SSL
    r = subprocess.run(
        [_BASH, kb.as_posix()],
        cwd=str(_GOC),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env=moi,
    )
    lenh = [d for d in nhat_ky.read_text(encoding="utf-8").splitlines() if d.strip()]
    return r.returncode, r.stdout + r.stderr, lenh


def _vt_lenh(lenh: list[str], moc: str) -> int:
    """Vị trí lệnh ĐẦU TIÊN khớp `moc` trong nhật ký; -1 nếu không có."""
    for i, d in enumerate(lenh):
        if moc in d:
            return i
    return -1


def _ghi_ban_sao(tmp_path: Path, dong: list[str]) -> Path:
    """Bản đột biến nằm ở thư mục TẠM, giữ nguyên layout `<goc>/scripts/…`.

    CẤM ghi đè tệp trong worktree để đổi phiên bản: chết giữa chừng là mất việc.
    """
    thu_muc = tmp_path / "ban-dot-bien" / "scripts"
    thu_muc.mkdir(parents=True, exist_ok=True)
    p = thu_muc / "setup-ssl.sh"
    p.write_text("\n".join(dong) + "\n", encoding="utf-8", newline="\n")
    return p


def _vt_lenh_ma(dong: list[str], moc: str) -> int:
    """Vị trí dòng MÃ (không phải chú thích) đầu tiên chứa `moc`."""
    for i, d in enumerate(dong):
        if moc in d and not d.lstrip().startswith("#"):
            return i
    raise AssertionError(f"không thấy dòng mã nào chứa `{moc}` trong setup-ssl.sh")


def _khoi_lenh(dong: list[str], bd: int) -> int:
    """Chỉ số dòng CUỐI của lệnh bắt đầu ở `bd` (đi hết các dòng nối `\\`)."""
    kt = bd
    while dong[kt].rstrip().endswith("\\"):
        kt += 1
    return kt


def _ban_go_step0(tmp_path: Path) -> Path:
    """Bản `setup-ssl.sh` ĐÃ GỠ trọn Step 0 — dùng cho kiểm ngược.

    Vòng 2: Step 0 không còn MỘT lệnh mà là hai (`build …` rồi `pull …`). Cắt
    tới hết lệnh muộn hơn trong hai lệnh ấy, chứ không đóng cứng vào `build` —
    cắt hụt thì bản đột biến vẫn còn `pull` và ca kiểm ngược đo nhầm thứ.
    """
    dong = _doc(_SETUP_SSL).splitlines()
    bd = next(
        i for i, d in enumerate(dong) if d.lstrip().startswith("log ") and "Step 0:" in d
    )
    kt = max(
        _khoi_lenh(dong, _vt_lenh_ma(dong, "--profile production build ")),
        _khoi_lenh(dong, _vt_lenh_ma(dong, "--profile production pull ")),
    )
    assert bd < kt, "mốc cắt Step 0 đảo ngược — đột biến sẽ cắt nhầm chỗ"
    return _ghi_ban_sao(tmp_path, dong[:bd] + dong[kt + 1 :])


def _ban_doi_build_xuong_sau_stop(tmp_path: Path) -> Path:
    """Đột biến TINH VI nhất của nhóm này: DỜI lệnh build xuống sau `stop nginx`.

    Không xoá gì, không đổi một ký tự nào của lệnh — nên mọi guard hỏi "script
    có gọi `compose build` không", "lệnh build có ghim `-f` không", "cây nguồn
    có được xác minh không" đều VẪN XANH. Thứ duy nhất đổi là VỊ TRÍ, và đó
    đúng là thứ quyết định thiệt hại: tới đó thì nginx đang phục vụ đã bị dừng.
    Đặt ngay sau `stop nginx` (tức vẫn TRƯỚC certbot) để đột biến khó bị bắt
    nhất — một guard chỉ so `build < certonly` sẽ không thấy gì.
    """
    dong = _doc(_SETUP_SSL).splitlines()
    bd = _vt_lenh_ma(dong, "--profile production build ")
    kt = _khoi_lenh(dong, bd)
    khoi = dong[bd : kt + 1]
    con_lai = dong[:bd] + dong[kt + 1 :]
    vt_stop = _vt_lenh_ma(con_lai, "--profile production stop nginx")
    return _ghi_ban_sao(
        tmp_path, con_lai[: vt_stop + 1] + khoi + con_lai[vt_stop + 1 :]
    )


# --- Đọc nhật ký argv thành (lệnh compose, có --no-deps, các toán hạng) ------
# Cờ MANG GIÁ TRỊ: token ngay sau chúng là giá trị chứ không phải tên service.
# Thiếu một cái ở đây là đọc nhầm giá trị thành service — `--entrypoint certbot
# certbot` là đúng cái bẫy ấy.
_CO_MANG_GIA_TRI = {
    "-f", "--file", "-p", "--project-name", "--env-file", "--profile",
    "--entrypoint", "-e", "--env", "--name", "--policy", "--tail", "-v",
    "--volume", "-w", "--workdir", "-u", "--user", "--network",
}


def _lat_lenh_compose(dong: str) -> tuple[str, bool, list[str]] | None:
    """`(lệnh, có --no-deps, toán hạng)` cho một dòng nhật ký `docker compose`.

    Trả `None` cho mọi thứ không phải lời gọi `docker compose` — đặc biệt là
    `docker run --rm --network …` của `nginx-verify.sh`, vốn KHÔNG khởi động
    service nào của stack và không được lẫn vào phép đếm.
    """
    tok = dong.split()
    if not tok or tok[0] != "compose":
        return None
    i = 1
    while i < len(tok):
        if tok[i] in _CO_MANG_GIA_TRI:
            i += 2
            continue
        if tok[i].startswith("-"):
            i += 1
            continue
        break
    if i >= len(tok):
        return None
    lenh = tok[i]
    i += 1
    toan_hang: list[str] = []
    no_deps = "--no-deps" in tok
    while i < len(tok):
        if tok[i] in _CO_MANG_GIA_TRI:
            i += 2
            continue
        if tok[i].startswith("-"):
            i += 1
            continue
        toan_hang.append(tok[i])
        i += 1
        # `run <service> <command> …`: chỉ token đầu là service, phần còn lại
        # là lệnh chạy TRONG container (`certonly --non-interactive …`).
        if lenh == "run":
            break
    return lenh, no_deps, toan_hang


def _dich_vu_khoi_dong(lenh: list[str], compose: dict) -> set[str]:
    """Mọi service được `up`/`run` trong đoạn nhật ký, ĐÃ đóng theo `depends_on`.

    Đóng bao là bắt buộc: `up -d nginx` không mang `--no-deps` sẽ kéo cả
    `frontend` + `backend` (rồi `postgres` + `redis`) lên theo, và những ảnh ấy
    cũng phải có mặt từ trước. Lệnh nào có `--no-deps` thì KHÔNG đóng bao.
    """
    dv = compose.get("services", {})
    ra: set[str] = set()
    for d in lenh:
        lat = _lat_lenh_compose(d)
        if lat is None or lat[0] not in ("up", "run"):
            continue
        _, no_deps, ten = lat
        hang_doi = [t for t in ten if t in dv]
        while hang_doi:
            t = hang_doi.pop()
            if t in ra:
                continue
            ra.add(t)
            if no_deps:
                continue
            hang_doi.extend(
                p for p in (dv[t].get("depends_on") or []) if p in dv and p not in ra
            )
    return ra


def _anh_cua(compose: dict, ten: str) -> str:
    """Định danh ẢNH mà service `ten` chạy.

    Ba service nginx (`nginx`, `nginx-candidate`, `nginx-bootstrap`) khai CÙNG
    `image: qlts-nginx:local`, nên build MỘT trong ba là đủ cho cả ba — đó
    chính là lý do phép so phải theo ẢNH chứ không theo tên service.
    """
    dv = compose["services"][ten]
    anh = dv.get("image")
    return anh if anh else f"<ảnh build riêng của {ten}>"


def _build_hay_pull_sau(lenh: list[str], moc: int) -> list[str]:
    """Các lệnh `build`/`pull` nằm SAU vị trí `moc` trong nhật ký."""
    pham = []
    for i, d in enumerate(lenh):
        if i <= moc:
            continue
        lat = _lat_lenh_compose(d)
        if lat is not None and lat[0] in ("build", "pull"):
            pham.append(f"#{i}: {d}")
    return pham


def _ban_go_kiem_cay(tmp_path: Path) -> Path:
    """Bản GỠ riêng khối xác minh cây nguồn, GIỮ nguyên lệnh build."""
    dong = _doc(_SETUP_SSL).splitlines()
    bd = next(
        i for i, d in enumerate(dong) if d.startswith('if [ "${QLTS_SSL_KIEM_CAY_NGUON')
    )
    # `fi` đóng khối NGOÀI nằm ở cột 0; mọi `fi` bên trong đều thụt lề, nên so
    # nguyên văn (không `strip`) là phép cắt chính xác.
    kt = next(i for i in range(bd + 1, len(dong)) if dong[i] == "fi")
    return _ghi_ban_sao(tmp_path, dong[:bd] + dong[kt + 1 :])


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_build_hong_thi_DUNG_truoc_cong_80_va_truoc_acme(tmp_path):
    """Build hỏng ⇒ script dừng khi CHƯA chạm gì — không có gì phải khôi phục.

    Ca hỏng thật mà nhóm này canh: ảnh nginx không dựng được (template thiếu,
    Dockerfile hỏng, đĩa đầy). Nếu phát hiện ấy rơi xuống sau Step 3 thì chứng
    thư đã cấp, nginx đang phục vụ đã bị dừng, cổng 80 đã bị lấy — và trên VPS
    mới thì trap không có container cũ nào để bật lại.
    """
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_BUILD_RC="1")
    assert rc != 0, f"`compose build` trả 1 mà script vẫn trả 0:\n{ra}"
    assert _vt_lenh(lenh, " build nginx") >= 0, (
        "script không hề gọi `compose build nginx` — Step 0 đã biến mất:\n"
        + "\n".join(lenh)
    )
    for cam, vi_sao in (
        ("stop nginx", "đã dừng nginx đang phục vụ"),
        ("nginx-bootstrap", "đã đụng tới cổng 80"),
        ("certonly", "đã gọi ACME"),
    ):
        assert _vt_lenh(lenh, cam) < 0, (
            f"build hỏng mà script vẫn {vi_sao} — phát hiện tới quá muộn "
            f"(`{cam}` trong nhật ký lệnh):\n" + "\n".join(lenh)
        )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_khong_co_step0_thi_di_thang_toi_certbot(tmp_path):
    """KIỂM NGƯỢC: gỡ Step 0 ⇒ script chạy thẳng tới certbot.

    Không có ca này thì ca nền ở trên có thể đang xanh vì một lý do khác hẳn
    (env giả thiếu biến, stub trả sai, script chết ở một dòng vô can) — và một
    guard đỏ vì lý do khác là một guard không canh gì cả.
    """
    ban = _ban_go_step0(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, duong=ban, STUB_BUILD_RC="1", STUB_CERTBOT_RC="1"
    )
    assert not _build_hay_pull_sau(lenh, -1), (
        "bản đột biến vẫn còn lệnh build/pull — phép cắt Step 0 đã trượt "
        "(vòng 2: Step 0 có HAI lệnh, cắt hụt một cái là đo nhầm thứ):\n"
        + "\n".join(lenh)
    )
    assert _vt_lenh(lenh, "stop nginx") >= 0 and _vt_lenh(lenh, "certonly") >= 0, (
        "gỡ Step 0 mà script KHÔNG tới được cổng 80 và certbot ⇒ ca nền đỏ vì "
        f"lý do khác chứ không phải vì Step 0 (rc={rc}):\n{ra}\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_build_dung_TRUOC_moi_lenh_cham_nginx(tmp_path):
    """So VỊ TRÍ trong nhật ký lệnh, không so sự có mặt.

    Một lệnh build đặt ở Step 5 vẫn làm mọi guard "có gọi build không" xanh,
    trong khi nó chữa đúng con số không: tới đó thì cổng 80 đã bị lấy và chứng
    thư đã cấp.
    """
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_CERTBOT_RC="1")
    vt_build = _vt_lenh(lenh, " build nginx")
    vt_stop = _vt_lenh(lenh, "stop nginx")
    vt_acme = _vt_lenh(lenh, "certonly")
    assert min(vt_build, vt_stop, vt_acme) >= 0, (
        f"thiếu mốc trong nhật ký lệnh (build={vt_build} stop={vt_stop} "
        f"certbot={vt_acme}), rc={rc}:\n{ra}\n" + "\n".join(lenh)
    )
    assert vt_build < vt_stop < vt_acme, (
        "thứ tự thực thi SAI — build phải đứng trước mọi lệnh chạm nginx đang "
        f"phục vụ và trước ACME: build={vt_build} stop={vt_stop} "
        f"certbot={vt_acme}\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_tu_choi_build_tu_cay_da_troi(tmp_path):
    """`build` dựng từ CÂY LÀM VIỆC — cây trôi thì ảnh không khớp commit nào.

    Không có cổng này, Step 0 chữa được ca "chưa có ảnh" nhưng lại mở một ca
    mới: nó đưa lặng lẽ mọi sửa đổi đang nằm trên đĩa của VPS lên production.
    """
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_GIT_BAN=" M nginx/templates/default.conf.template"
    )
    assert rc != 0, f"cây nguồn đã trôi mà script vẫn trả 0:\n{ra}"
    for cam in (" build nginx", "stop nginx", "certonly"):
        assert _vt_lenh(lenh, cam) < 0, (
            f"cây nguồn đã trôi mà script vẫn chạy `{cam}`:\n" + "\n".join(lenh)
        )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_go_kiem_cay_thi_cay_troi_van_build(tmp_path):
    """KIỂM NGƯỢC cho cổng cây nguồn: gỡ đúng khối ấy ⇒ build chạy trở lại."""
    ban = _ban_go_kiem_cay(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, duong=ban, STUB_GIT_BAN=" M nginx/x", STUB_CERTBOT_RC="1"
    )
    assert _vt_lenh(lenh, " build nginx") >= 0, (
        "gỡ khối xác minh cây nguồn mà build vẫn không chạy ⇒ ca nền đỏ vì một "
        f"lý do khác (rc={rc}):\n{ra}\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_khong_doc_duoc_HEAD_thi_tu_choi_build(tmp_path):
    """Không biết cây đang ở đâu thì không build — fail-closed, không đoán."""
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_GIT_REV_RC="128")
    assert rc != 0, f"`git rev-parse HEAD` hỏng mà script vẫn trả 0:\n{ra}"
    assert _vt_lenh(lenh, " build nginx") < 0, (
        "không đọc được HEAD mà vẫn build:\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_khong_doc_duoc_git_status_thi_tu_choi_build(tmp_path):
    """`git status` hỏng ⇒ từ chối build. Nhánh ANH EM của ca ngay trên.

    Vá một nhánh thì còn bốn nhánh: cổng cây nguồn hỏi git HAI lần
    (`rev-parse HEAD` rồi `status --porcelain`), và chỉ nhánh thứ nhất từng có
    ca canh. Đo bằng đột biến: đổi `if ! _CAY_BAN=$(git status …); then error`
    thành `_CAY_BAN=$(git status … || true)` là biến một cổng fail-closed thành
    một cổng LUÔN XANH — `_CAY_BAN` rỗng thì cây nào cũng "sạch" — và trước ca
    này thì KHÔNG một ca nào trong 169 ca bắt được.
    """
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_GIT_STATUS_RC="128")
    assert rc != 0, f"`git status` trả 128 mà script vẫn trả 0:\n{ra}"
    assert not _build_hay_pull_sau(lenh, -1), (
        "không đọc được trạng thái cây nguồn mà vẫn build/pull:\n" + "\n".join(lenh)
    )
    assert _vt_lenh(lenh, "stop nginx") < 0 and _vt_lenh(lenh, "certonly") < 0, (
        "cổng cây nguồn đỏ mà script vẫn dừng nginx / gọi ACME:\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_co_thoat_hiem_cay_nguon_chay_duoc(tmp_path):
    """Lối thoát ghi trong thông điệp lỗi phải MỞ ĐƯỢC cổng thật.

    Một `QLTS_SSL_KIEM_CAY_NGUON=0` được quảng cáo mà không ai đọc còn tệ hơn
    không có: người trực gõ nó lúc 2 giờ sáng, cổng vẫn đỏ, và họ đi sửa nhầm
    chỗ.
    """
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path,
        STUB_GIT_BAN=" M nginx/x",
        QLTS_SSL_KIEM_CAY_NGUON="0",
        STUB_CERTBOT_RC="1",
    )
    assert _vt_lenh(lenh, " build nginx") >= 0, (
        "đặt QLTS_SSL_KIEM_CAY_NGUON=0 mà cổng vẫn chặn build "
        f"(rc={rc}):\n{ra}\n" + "\n".join(lenh)
    )


def test_setup_ssl_build_di_qua_mang_COMPOSE_da_ghim(ma_setup_ssl: str):
    """Lệnh build mới phải đi qua mảng `COMPOSE` đã ghim `-f docker-compose.yml`.

    `_lenh_compose_trong_script` tìm chuỗi `docker compose`, nên một dòng viết
    `"${COMPOSE[@]}" … build nginx` là VÔ HÌNH với nó: guard không đỏ, mà cũng
    không xác nhận gì. Cái giữ cho dòng ấy được ghim là khai báo mảng ở đầu tệp
    — và điều đó chỉ đúng chừng nào lệnh build thật sự dùng mảng ấy.
    """
    dong_build = [
        d for d in ma_setup_ssl.splitlines() if re.search(r"\bbuild\s+nginx\b", d)
    ]
    assert dong_build, (
        "setup-ssl.sh không còn lệnh `build nginx` — Step 0 đã biến mất, và với "
        "nó là toàn bộ đường lùi trên VPS mới"
    )
    for d in dong_build:
        assert '"${COMPOSE[@]}"' in d or "-f docker-compose.yml" in d, (
            "lệnh build không ghim `-f docker-compose.yml` và cũng không đi qua "
            f"mảng COMPOSE: {d.strip()[:120]}"
        )


def test_mang_compose_trong_script_production_ghim_va_gan_DUNG_MOT_LAN():
    """Mảng giữ `docker compose` phải ghim `-f`, và chỉ được gán MỘT lần.

    Bộ phân loại ngữ cảnh nhìn thấy `X=(docker compose …)` vì chuỗi ấy có mặt ở
    đó. Nó KHÔNG nhìn thấy `X+=(--profile …)` hay một lần gán lại `X=("${X[@]}"
    -f khac.yml)`: hai dòng ấy không chứa `docker compose` nên không lần nào
    được hỏi tới, mà chúng lại đổi được chính lệnh mà mọi `"${X[@]}"` sau đó
    chạy. Đóng khe ấy ở đây thay vì nới hợp đồng của bộ phân loại.
    """
    re_gan = re.compile(r"^(\w+)=\(\s*docker compose\b(.*)$", re.M)
    pham: list[str] = []
    da_soi = 0
    for sh in _cac_script():
        if sh.name not in _SCRIPT_PRODUCTION:
            continue
        da_soi += 1
        ma = _ma_lenh(sh)
        for m in re_gan.finditer(ma):
            ten, than = m.group(1), m.group(2)
            if "-f docker-compose.yml" not in than:
                pham.append(f"{sh.name}: mảng `{ten}` không ghim -f docker-compose.yml")
            so_lan = len(re.findall(rf"^\s*{re.escape(ten)}\+?=\(", ma, re.M))
            if so_lan != 1:
                pham.append(
                    f"{sh.name}: mảng `{ten}` được gán {so_lan} lần — lần gán "
                    "thứ hai không chứa `docker compose` nên bộ phân loại không "
                    "nhìn thấy nó"
                )
    assert da_soi == len(_SCRIPT_PRODUCTION), (
        f"chỉ soi được {da_soi}/{len(_SCRIPT_PRODUCTION)} script production — "
        "một tên trong _SCRIPT_PRODUCTION đã bị đổi/xoá"
    )
    assert not pham, "mảng lệnh compose không an toàn:\n  " + "\n  ".join(pham)


# ---------------------------------------------------------------------------
# setup-ssl.sh Step 0 — VÒNG 2: phạm vi là MỌI ảnh cần sau điểm dừng nginx
# ---------------------------------------------------------------------------
# Vòng 1 chỉ build `nginx`. Nhưng sau điểm dừng, Step 3 chạy `certbot` và Step 5
# gọi `nginx-apply.sh` với `QLTS_NGINX_NO_DEPS=0`, mà Nhịp 0 của nó là
# `up -d --wait postgres redis backend frontend` (gói dọn nhỏ 09-12-2026: thêm
# `--no-recreate --no-build`). Ảnh backend/frontend thiếu ⇒ bản trước Compose TỰ
# build ngay tại đó, nay `up` ĐỎ; ảnh certbot/postgres/redis thiếu ⇒ một
# `docker pull` phát sinh — cả hai đều rơi vào đúng khoảng thời gian mà Step 0
# sinh ra để dọn trống: cổng 80 đã nhường, nginx đang phục vụ đã bị dừng, và
# (với certbot trở đi) chứng thư đã cấp.
#
# Nhóm ca dưới đây đo bằng NHẬT KÝ LỆNH của một lượt chạy đầy đủ, và so theo VỊ
# TRÍ. Một guard hỏi "có gọi build không" vẫn xanh khi lệnh ấy nằm ở Step 5 —
# `_ban_doi_build_xuong_sau_stop` là đột biến dựng riêng để chứng minh điều đó.


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_setup_ssl_sau_khi_dung_nginx_khong_con_build_hay_pull(tmp_path):
    """SAU `stop nginx`, nhật ký lệnh phải có ĐÚNG 0 lệnh `build` và 0 `pull`.

    Đây là tính chất mà toàn bộ Step 0 tồn tại để bảo đảm. Nó được phát biểu
    trên nhật ký argv của MỘT lượt chạy đi tới cùng (rc=0), chứ không trên văn
    bản script: một lệnh build nằm trong nhánh `if` chẳng bao giờ chạy cũng làm
    guard tĩnh xanh, còn một lệnh build do `nginx-apply.sh` (script KHÁC) phát
    ra thì guard tĩnh trên `setup-ssl.sh` không bao giờ thấy.
    """
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_CID_NGINX="cid-nginx-0001")
    assert rc == 0, f"lượt chạy đầy đủ không tới đích (rc={rc}):\n{ra}\n" + "\n".join(
        lenh
    )
    vt_stop = _vt_lenh(lenh, "stop nginx")
    assert vt_stop >= 0, "không thấy `stop nginx` — mốc đo biến mất:\n" + "\n".join(lenh)

    # CHỐNG XANH RỖNG: nếu script chết ngay sau `stop nginx` thì "0 lệnh build
    # phía sau" đúng một cách vô nghĩa. Bắt buộc phải thấy các mốc muộn nhất.
    for moc, o_dau in (
        ("nginx-bootstrap", "Step 2"),
        ("certonly", "Step 3"),
        ("nginx-candidate", "Step 5 / Nhịp 1"),
    ):
        assert any(moc in d for d in lenh[vt_stop + 1 :]), (
            f"nhật ký sau `stop nginx` không có mốc `{moc}` ({o_dau}) ⇒ lượt "
            "chạy chưa đi hết, ca này đang xanh rỗng:\n" + "\n".join(lenh)
        )
    assert "nginx" in _dich_vu_khoi_dong(lenh[vt_stop + 1 :], _tai_compose(_COMPOSE)), (
        "không thấy service `nginx` được khởi động lại sau điểm dừng ⇒ Step 5 "
        "chưa chạy hết:\n" + "\n".join(lenh)
    )

    # CHỐNG XANH RỖNG, phần hai: Step 5 gọi THẬT sang `nginx-apply.sh`, nên rc=0
    # ở đây cũng là lời khẳng định rằng hai cổng của script ấy đã ĐI QUA chứ
    # không phải được đi vòng. Nếu sân khấu tụt xuống thành "mọi lệnh đều thành
    # công" thì rc vẫn 0 và cả nhóm ca này xanh mà không đo gì — nên đòi đúng
    # dấu vết mà G1/G2 để lại.
    #
    # G1 (cổng NỘI DUNG): thông báo đối chiếu THÀNH CÔNG, và đủ số tệp.
    khop = re.search(r"cổng nội dung: (\d+)/\1 tệp khớp nguồn", ra)
    assert khop, (
        "không thấy cổng NỘI DUNG (G1) của nginx-apply.sh báo đối chiếu thành "
        f"công — lượt chạy này chưa đi qua nó:\n{ra}"
    )
    assert int(khop.group(1)) == len(_DUONG_TRONG_ANH), (
        f"G1 chỉ đối chiếu {khop.group(1)} tệp, bảng COPY của nginx/Dockerfile "
        f"có {len(_DUONG_TRONG_ANH)} — sân khấu đang che bớt tệp cho cổng"
    )
    # …và đúng ba phép đo mà G1 dựa vào, trên nhật ký argv (không phải trên log
    # người đọc): lịch sử build, checksum trong container, và mốc kết của phép
    # liệt kê. Thiếu mốc thì một đầu ra CỤT trông y hệt một danh sách sạch.
    for moc, vi_sao in (
        ("history ", "đọc lịch sử build của ảnh"),
        (" sha256sum ", "đối chiếu checksum trong container"),
        (_MOC_LIET_KE_STUB, "mốc kết của phép liệt kê thư mục đích"),
    ):
        assert any(moc in d for d in lenh), (
            f"nhật ký không có dấu vết `{moc}` ({vi_sao}) ⇒ G1 chưa thật sự "
            "chạy:\n" + "\n".join(lenh)
        )

    # G2 (cổng ĐỒNG NHẤT): image id BẤT BIẾN được đọc ở CẢ HAI container và
    # khớp nhau. `{{.Config.Image}}` không đủ — nó là tên:tag dùng chung.
    cid_doc = {
        d.split()[-1]
        for d in lenh
        if d.startswith("inspect ") and "{{.Image}}" in d
    }
    assert {_CID_CANDIDATE_SSL, _CID_NGINX_SSL} <= cid_doc, (
        "G2 không đọc `{{.Image}}` của CẢ candidate lẫn nginx đang phục vụ "
        f"(thấy: {sorted(cid_doc)}):\n" + "\n".join(lenh)
    )
    assert re.search(r"chạy đúng ảnh đã chứng minh \(sha256:[0-9a-f]{64}\)", ra), (
        "không thấy nginx-apply.sh tuyên bố nginx đang chạy ĐÚNG bản ảnh đã "
        f"được chứng minh (image id bất biến) ⇒ G2 chưa đi qua:\n{ra}"
    )

    pham = _build_hay_pull_sau(lenh, vt_stop)
    assert not pham, (
        "còn lệnh build/pull phát sinh SAU khi nginx đang phục vụ đã bị dừng — "
        "đúng hình dạng thất bại mà Step 0 sinh ra để chặn:\n  "
        + "\n  ".join(pham)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_doi_build_xuong_sau_stop_nginx_thi_ca_tren_DO(tmp_path):
    """KIỂM NGƯỢC cho ca ngay trên: dời build xuống sau `stop nginx` ⇒ ĐỎ.

    Bản đột biến vi phạm ĐÚNG MỘT bất biến (vị trí của lệnh build) và không
    đụng gì khác — nên nếu ca trên vẫn xanh với nó thì ca trên không canh gì.
    Ca này khẳng định hai điều, và cần cả hai: (1) bản đột biến VẪN chạy được
    tới certbot — tức nó tinh vi, không phải một script gãy; (2) phép đo vị trí
    bắt được nó.
    """
    ban = _ban_doi_build_xuong_sau_stop(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, duong=ban, STUB_CID_NGINX="cid-nginx-0001"
    )
    vt_stop = _vt_lenh(lenh, "stop nginx")
    assert vt_stop >= 0, f"đột biến làm hỏng cả mốc `stop nginx` (rc={rc}):\n{ra}"
    assert _vt_lenh(lenh, "certonly") > vt_stop, (
        "bản đột biến không còn chạy tới certbot ⇒ nó THÔ chứ không tinh vi, "
        f"và ca trên có thể đang đỏ vì lý do khác (rc={rc}):\n{ra}\n"
        + "\n".join(lenh)
    )
    pham = _build_hay_pull_sau(lenh, vt_stop)
    assert pham, (
        "dời hẳn lệnh build xuống sau `stop nginx` mà phép đo KHÔNG thấy gì ⇒ "
        "ca `sau khi dừng nginx không còn build/pull` đang xanh vô nghĩa:\n"
        + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_moi_anh_can_sau_diem_dung_deu_do_step0_lo_lieu(tmp_path):
    """Phạm vi Step 0 = ĐÚNG tập ảnh của các service khởi động sau điểm dừng.

    Suy cả hai chiều từ chính nhật ký chạy + `docker-compose.yml`, không từ một
    danh sách chép tay:
      * THIẾU  — một service lên sau điểm dừng mà ảnh của nó không được Step 0
                 lo (build hoặc pull) ⇒ đỏ. Đây là khe hở vòng 1.
      * THỪA   — Step 0 build/pull một ảnh mà không service nào sau điểm dừng
                 dùng ⇒ cũng đỏ. Đây là khe hở ngược lại: mở rộng máy móc sang
                 `celery-worker`/`celery-beat` (không lệnh nào khởi động chúng)
                 bắt một VPS mới trả tiền cho hai ảnh vô dụng.
    So theo ẢNH chứ không theo tên service: ba service nginx dùng chung
    `qlts-nginx:local`, build một là đủ cho cả ba.
    """
    compose = _tai_compose(_COMPOSE)
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_CID_NGINX="cid-nginx-0001")
    assert rc == 0, f"lượt chạy đầy đủ không tới đích (rc={rc}):\n{ra}"
    vt_stop = _vt_lenh(lenh, "stop nginx")
    assert vt_stop >= 0

    ds_build: list[str] = []
    ds_pull: list[str] = []
    for d in lenh[:vt_stop]:
        lat = _lat_lenh_compose(d)
        if lat is None:
            continue
        if lat[0] == "build":
            ds_build += lat[2]
        elif lat[0] == "pull":
            ds_pull += lat[2]
    assert ds_build, "Step 0 không build gì cả:\n" + "\n".join(lenh)
    assert ds_pull, "Step 0 không bảo đảm ảnh mượn nào cả:\n" + "\n".join(lenh)

    dv = compose["services"]
    for t in ds_build:
        assert t in dv and dv[t].get("build"), (
            f"Step 0 build `{t}` nhưng docker-compose.yml không khai `build:` "
            "cho nó — lệnh ấy không dựng được gì"
        )
    for t in ds_pull:
        assert t in dv and not dv[t].get("build"), (
            f"Step 0 `pull {t}` nhưng service ấy có `build:` — ảnh của nó phải "
            "được DỰNG, `pull` sẽ đi tìm một ảnh không ai đẩy lên registry"
        )

    anh_lo = {_anh_cua(compose, t) for t in ds_build + ds_pull}
    khoi_dong = _dich_vu_khoi_dong(lenh[vt_stop + 1 :], compose)
    assert khoi_dong, "không service nào được khởi động sau điểm dừng — xanh rỗng"
    anh_can = {_anh_cua(compose, t) for t in khoi_dong}

    thieu = {
        f"{t} → {_anh_cua(compose, t)}"
        for t in khoi_dong
        if _anh_cua(compose, t) not in anh_lo
    }
    assert not thieu, (
        "service lên SAU điểm dừng nginx mà Step 0 không lo ảnh cho nó — "
        "Compose sẽ tự build/pull đúng lúc cổng 80 đã nhường:\n  "
        + "\n  ".join(sorted(thieu))
    )
    thua = anh_lo - anh_can
    assert not thua, (
        "Step 0 lo những ảnh mà KHÔNG lệnh nào sau điểm dừng dùng tới:\n  "
        + "\n  ".join(sorted(thua))
        + "\n(các service thật sự khởi động: "
        + ", ".join(sorted(khoi_dong))
        + ")"
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_cong_cay_nguon_phu_dung_cac_build_context(tmp_path, ma_setup_ssl: str):
    """Cổng cây nguồn phải soi ĐÚNG các `build.context` của ảnh sắp build.

    Hai chiều, và cả hai đều đã hỏng thật ở đâu đó:
      * soi HỤT  — vòng 1 chỉ gác `nginx` + `docker-compose.yml`; nay Step 0
                   còn build backend + frontend, nên một `Backend_FastAPI/`
                   đang trôi sẽ lặng lẽ lên production;
      * soi THỪA — gác cả cây thì mọi sửa đổi vô can cũng làm cổng đỏ, và một
                   cổng đỏ oan là một cổng sẽ bị tắt.
    Danh sách được suy từ `docker-compose.yml`, nên đổi `build.context` của một
    service mà quên cổng là ca này đỏ.
    """
    m = re.search(r"^_DUONG_CAY_NGUON=\(([^)]*)\)", ma_setup_ssl, re.M)
    assert m, "không thấy khai báo `_DUONG_CAY_NGUON=(…)` trong setup-ssl.sh"
    duong_gac = set(m.group(1).split())

    # Khai báo mà không ai DÙNG là một cổng xanh giả. Buộc chính mảng ấy phải
    # là thứ được truyền cho `git status`.
    assert 'git status --porcelain -- "${_DUONG_CAY_NGUON[@]}"' in ma_setup_ssl, (
        "`_DUONG_CAY_NGUON` được khai nhưng `git status` không dùng nó — cổng "
        "đang gác một danh sách khác với danh sách được kiểm ở đây"
    )

    compose = _tai_compose(_COMPOSE)
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_CID_NGINX="cid-nginx-0001")
    assert rc == 0, f"lượt chạy đầy đủ không tới đích (rc={rc}):\n{ra}"
    ds_build: list[str] = []
    for d in lenh:
        lat = _lat_lenh_compose(d)
        if lat is not None and lat[0] == "build":
            ds_build += lat[2]
    assert ds_build, "Step 0 không build gì cả"

    def _chuan(p: str) -> str:
        return p[2:] if p.startswith("./") else p

    mong = {"docker-compose.yml"}
    for t in ds_build:
        b = compose["services"][t]["build"]
        mong.add(_chuan(b if isinstance(b, str) else b["context"]))

    assert duong_gac == mong, (
        "cổng cây nguồn lệch khỏi các `build.context` thật:\n"
        f"  script gác : {sorted(duong_gac)}\n"
        f"  compose đòi: {sorted(mong)}\n"
        f"  (service sắp build: {ds_build})"
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_break_glass_cay_nguon_la_bien_rieng_va_canh_bao_to(
    tmp_path, ma_setup_ssl: str
):
    """Lối thoát phải là BIẾN RIÊNG và phải hét lên khi được dùng.

    Một cờ dùng chung cho hai hàng rào là cách một hàng rào bị gỡ mà không ai
    định gỡ nó. Một lối thoát im lặng thì tệ hơn nữa: nó biến "owner cố ý bỏ
    qua" thành "không ai biết cổng đã tắt" — và bản ghi vận hành duy nhất về
    việc ảnh production không khớp commit nào sẽ không tồn tại.
    """
    # BIẾN RIÊNG: được ĐỌC đúng một lần, và lần đọc ấy là điều kiện của cổng.
    doc_bien = re.findall(r"\$\{QLTS_SSL_KIEM_CAY_NGUON[:\-]", ma_setup_ssl)
    assert len(doc_bien) == 1, (
        f"`QLTS_SSL_KIEM_CAY_NGUON` được đọc {len(doc_bien)} lần — lối thoát "
        "đang điều khiển nhiều hơn một thứ"
    )
    dong_dk = [
        d for d in ma_setup_ssl.splitlines() if "${QLTS_SSL_KIEM_CAY_NGUON" in d
    ][0]
    assert len(re.findall(r"\$\{", dong_dk)) == 1, (
        "điều kiện của cổng cây nguồn còn đọc biến khác ngoài "
        f"QLTS_SSL_KIEM_CAY_NGUON — lối thoát không còn là của riêng nó: {dong_dk.strip()}"
    )

    rc, ra, lenh = _chay_setup_ssl(
        tmp_path,
        STUB_GIT_BAN=" M nginx/x\n M Backend_FastAPI/y\n?? frontend/z",
        QLTS_SSL_KIEM_CAY_NGUON="0",
        STUB_CID_NGINX="cid-nginx-0001",
    )
    assert rc == 0, f"break-glass mà lượt chạy vẫn hỏng (rc={rc}):\n{ra}"
    assert ra.count("[WARN]") >= 5, (
        "break-glass chỉ cảnh báo lí nhí — một dòng warn lẫn trong log build là "
        f"thứ không ai đọc:\n{ra}"
    )
    assert "BREAK-GLASS" in ra and "THAO TÁC CÓ CHỦ ĐÍCH" in ra, (
        "văn bản cảnh báo không nói rõ đây là thao tác owner có chủ đích chứ "
        f"không phải đường đi thường:\n{ra}"
    )
    assert _vt_lenh(lenh, " build ") >= 0, (
        "break-glass được bật mà cổng vẫn chặn build — lối thoát chỉ là quảng "
        "cáo:\n" + "\n".join(lenh)
    )


# ---------------------------------------------------------------------------
# setup-ssl.sh Step 0a-1 — gói dọn nhỏ lượt 2: máy ĐANG PHỤC VỤ ⇒ MÃ PHẢI KHỚP
# ---------------------------------------------------------------------------
# Owner chọn phương án (c) (09-12-2026): Step 0 build backend/frontend/nginx từ
# CÂY LÀM VIỆC và dời tag ảnh. Trên máy đang phục vụ, cây ≠ mã đang chạy ⇒ lần
# dựng container kế tiếp lên mã CHƯA deploy. Nên máy đã có container ứng dụng mà
# cây làm việc ≠ `# deployed-sha` của marker deploy.sh (hoặc cây bẩn, hoặc không
# đọc được marker) ⇒ DỪNG trước MỌI lệnh build / pull / up / stop. Máy trống ⇒
# chạy như lần cài đầu.
#
# Đo trên NHẬT KÝ ARGV của một lượt chạy THẬT với docker + git giả (§10). Mỗi ca
# vi phạm ĐÚNG MỘT bất biến (§3); các ca "dừng" còn đòi thông điệp đúng lý do,
# để một ca đỏ vì cổng KHÁC (vd cổng cây nguồn 0a) không được tính là bắt.

_SHA_DANG_CHAY = "1" * 40  # = SHA mặc định mà `git rev-parse` giả trả về
_SHA_CAY_KHAC = "2" * 40
_MAY_DANG_PHUC_VU = {"STUB_CID_UNG_DUNG": "cid-backend-0001"}
_HOI_UNG_DUNG = "ps -aq backend frontend celery-worker celery-beat"


def _noi_dung_marker_ssl(dong_sha: list[str]) -> str:
    """Marker theo đúng khuôn deploy.sh ghi (v2), chỉ thay các dòng `# deployed-sha`."""
    return (
        "\n".join(
            [
                "# marker-version\t2",
                *dong_sha,
                "# deployed-at\t2026-12-08T13:40:11Z",
                "backend\tsha256:" + "3" * 64,
            ]
        )
        + "\n"
    )


def _ghi_marker(tmp_path: Path, noi_dung: str) -> None:
    """Ghi marker vào thư mục mà `_moi_truong_gia` trỏ `QLTS_ROLLBACK_OPS_DIR` tới."""
    ops = tmp_path / "ops"
    ops.mkdir(parents=True, exist_ok=True)
    (ops / "last-deploy.marker").write_text(noi_dung, encoding="utf-8", newline="\n")


def _ghi_marker_dung(tmp_path: Path) -> None:
    _ghi_marker(tmp_path, _noi_dung_marker_ssl([f"# deployed-sha\t{_SHA_DANG_CHAY}"]))


def _lenh_compose_khac_ps(lenh: list[str]) -> list[str]:
    """Mọi lời gọi `compose` KHÔNG phải `ps` (build / pull / up / run / stop / rm …)."""
    ra = []
    for i, d in enumerate(lenh):
        lat = _lat_lenh_compose(d)
        if lat is not None and lat[0] != "ps":
            ra.append(f"#{i}: {d}")
    return ra


def _khang_dinh_dung_truoc_step0(
    rc: int, ra: str, lenh: list[str], ly_do: str
) -> None:
    """Một bất biến: Step 0a-1 DỪNG script, vì ĐÚNG `ly_do`, khi chưa làm gì cả."""
    assert any(_HOI_UNG_DUNG in d for d in lenh), (
        "Step 0a-1 không hỏi container ứng dụng — ca này không đo cổng mới:\n"
        + "\n".join(lenh)
    )
    assert rc != 0, f"lẽ ra phải DỪNG (`{ly_do}`) mà script trả 0:\n{ra}"
    assert ly_do in ra, (
        f"script dừng nhưng KHÔNG vì lý do mong đợi `{ly_do}` — có thể một cổng "
        f"khác đỏ thay (rc={rc}):\n{ra}"
    )
    pham = _lenh_compose_khac_ps(lenh)
    assert not pham, (
        "đã có lệnh build / pull / up / stop chạy TRƯỚC khi Step 0a-1 dừng — tag "
        "ảnh có thể đã dời, nginx có thể đã bị dừng:\n  " + "\n  ".join(pham)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_may_trong_thi_chay_binh_thuong(tmp_path):
    """(1) Máy TRỐNG ⇒ chạy như lần cài đầu: không đòi marker, không so SHA.

    Không marker nào, HEAD là một SHA bất kỳ — mà lượt chạy vẫn phải đi tới đích.
    Một cổng coi mọi máy là "đang phục vụ" sẽ chặn đúng lần cấp chứng thư đầu
    tiên mà script này sinh ra để làm.
    """
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_GIT_SHA=_SHA_CAY_KHAC, STUB_CID_NGINX=_CID_NGINX_SSL
    )
    assert any(_HOI_UNG_DUNG in d for d in lenh), (
        "Step 0a-1 không hỏi container ứng dụng — ca này xanh rỗng:\n" + "\n".join(lenh)
    )
    assert "máy TRỐNG" in ra, f"không đi nhánh máy trống:\n{ra}"
    assert rc == 0, f"máy trống mà lượt chạy không tới đích (rc={rc}):\n{ra}"
    assert _vt_lenh(lenh, " build nginx") >= 0, (
        "máy trống mà Step 0 không build:\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_sha_khop_thi_chay_binh_thuong(tmp_path):
    """(2) Máy đang phục vụ, HEAD = `# deployed-sha`, cây sạch ⇒ chạy tới đích."""
    _ghi_marker_dung(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_CID_NGINX=_CID_NGINX_SSL, **_MAY_DANG_PHUC_VU
    )
    assert "máy ĐANG PHỤC VỤ: cây làm việc = mã đang chạy" in ra, (
        f"không đi nhánh máy đang phục vụ — ca này không đo phép so SHA:\n{ra}"
    )
    assert rc == 0, f"SHA khớp mà lượt chạy không tới đích (rc={rc}):\n{ra}"
    assert _vt_lenh(lenh, " build nginx") >= 0, (
        "SHA khớp mà Step 0 không build:\n" + "\n".join(lenh)
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_sha_lech_thi_dung_truoc_moi_build(tmp_path):
    """(3) Máy đang phục vụ, HEAD ≠ `# deployed-sha` ⇒ DỪNG, 0 lệnh build / up."""
    _ghi_marker_dung(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_GIT_SHA=_SHA_CAY_KHAC, **_MAY_DANG_PHUC_VU
    )
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "MÃ LỆCH")
    assert _SHA_DANG_CHAY in ra and _SHA_CAY_KHAC in ra, (
        f"thông điệp không nêu đủ hai SHA để người vận hành đối chiếu:\n{ra}"
    )


# (4) THIẾU marker — sửa Codex K3 (owner 09-12-2026 "Tự nhận máy mới"): máy CHƯA TỪNG deploy (không marker, không
# `.stale-*`, không celery) ⇒ chạy như máy trống; thiếu marker mà có MỘT dấu vết deploy ⇒ DỪNG như trước; không hỏi
# được ⇒ DỪNG. Ca cũ "có container ứng dụng + không marker ⇒ DỪNG" đã bị THAY bằng (4a): đúng ca ấy nay phải qua cổng.
_HOI_CELERY = "ps -aq celery-worker celery-beat"
#: Đúng khuôn tên `rollback-up.sh::_vo_hieu_marker_cu` đặt: `<marker>.stale-<UTC>-<pid>`.
_TEN_STALE = "last-deploy.marker.stale-20261209T010203Z-4242"


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_may_moi_hong_step5_chay_lai_thi_qua_cong(tmp_path):
    """(4a) Lần cài đầu trên VPS mới hỏng ở Step 5 ⇒ Nhịp 0 đã để lại backend / frontend; chưa có marker, thư mục marker
    không có `.stale-*`, không có celery ⇒ chạy lại PHẢI qua cổng như máy trống và đi tới đích.

    Trước sửa: thấy container ứng dụng ⇒ "THIẾU marker" ⇒ DỪNG — script tự khoá lời hứa "chạy lại được" ở đầu tệp.
    """
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_GIT_SHA=_SHA_CAY_KHAC, STUB_CID_NGINX=_CID_NGINX_SSL, **_MAY_DANG_PHUC_VU
    )
    assert any(_HOI_CELERY in d for d in lenh), (
        "Step 0a-1b không hỏi container celery — ca này không đo nhánh máy chưa từng deploy:\n" + "\n".join(lenh)
    )
    assert "máy CHƯA TỪNG deploy" in ra, f"không đi nhánh máy chưa từng deploy:\n{ra}"
    assert rc == 0, f"máy chưa từng deploy mà lượt chạy lại không tới đích (rc={rc}):\n{ra}"
    assert _vt_lenh(lenh, " build nginx") >= 0, "máy chưa từng deploy mà Step 0 không build:\n" + "\n".join(lenh)


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_thieu_marker_co_celery_thi_dung(tmp_path):
    """(4b) Thiếu marker, KHÔNG `.stale-*`, nhưng CÓ container celery ⇒ máy đã từng deploy (setup-ssl.sh không bao giờ
    tạo celery) ⇒ DỪNG, không đoán. Bản phá: bỏ điều kiện celery ⇒ ca này đỏ."""
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_CID_CELERY="cid-celery-worker-0001", **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "có container celery-worker / celery-beat")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_thieu_marker_co_stale_thi_dung(tmp_path):
    """(4c) Thiếu marker, KHÔNG celery, nhưng thư mục marker có `last-deploy.marker.stale-*` (rollback-up.sh đã vô hiệu
    marker) ⇒ DỪNG. Bản phá: bỏ điều kiện `.stale` ⇒ ca này đỏ."""
    ops = tmp_path / "ops"
    ops.mkdir(parents=True, exist_ok=True)
    (ops / _TEN_STALE).write_text(_noi_dung_marker_ssl([f"# deployed-sha\t{_SHA_DANG_CHAY}"]), encoding="utf-8",
                                  newline="\n")
    rc, ra, lenh = _chay_setup_ssl(tmp_path, **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "có marker cũ đã bị vô hiệu")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_thieu_marker_khong_hoi_duoc_celery_thi_dung(tmp_path):
    """(4d) Thiếu marker và `ps -aq` celery LỖI ⇒ DỪNG (§8). Đột biến cần canh: `… || true` biến lỗi thành "không celery"
    ⇒ máy bị nhận nhầm là chưa từng deploy."""
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_PS_CELERY_RC="1", **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "không hỏi được container celery")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_thieu_marker_thu_muc_marker_khong_phai_thu_muc_thi_dung(tmp_path):
    """(4e) Thiếu marker và đường thư mục marker là một TỆP ⇒ không tìm được dấu vết `.stale-*` ⇒ DỪNG (§8), không coi
    như "thư mục chưa tồn tại". Đột biến cần canh: chỉ xét thư mục khi `-d` ⇒ tệp lạ bị đọc thành "không có gì"."""
    tep = tmp_path / "ops-la-tep"
    tep.write_text("khong phai thu muc\n", encoding="utf-8")
    rc, ra, lenh = _chay_setup_ssl(tmp_path, QLTS_ROLLBACK_OPS_DIR=tep.as_posix(), **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "KHÔNG phải thư mục")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
@pytest.mark.parametrize(
    "dong_sha, ly_do",
    [
        ([], "có 0 dòng '# deployed-sha'"),
        (
            [f"# deployed-sha\t{_SHA_DANG_CHAY}", f"# deployed-sha\t{_SHA_DANG_CHAY}"],
            "có 2 dòng '# deployed-sha'",
        ),
        ([f"# deployed-sha\t{_SHA_DANG_CHAY[:39]}"], "dài 39 ký tự"),
        ([f"# deployed-sha\t{'A' * 40}"], "không phải hex thường"),
    ],
    ids=["khong-co-dong-sha", "hai-dong-sha", "39-hex", "hex-hoa"],
)
def test_ma_dang_chay_marker_hong_thi_dung(tmp_path, dong_sha, ly_do):
    """(4b) Marker có mặt nhưng HỎNG ⇒ DỪNG, theo đúng luật đọc của deploy.sh."""
    _ghi_marker(tmp_path, _noi_dung_marker_ssl(dong_sha))
    rc, ra, lenh = _chay_setup_ssl(tmp_path, **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, ly_do)


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_cay_ban_tep_theo_doi_thi_dung(tmp_path):
    """(5) SHA khớp nhưng có tệp ĐƯỢC THEO DÕI đã sửa chưa commit ⇒ DỪNG.

    Tệp bẩn nằm NGOÀI build context (`scripts/…`) để cổng cây nguồn 0a không
    thấy nó: ca này đỏ CHỈ vì phép kiểm cây bẩn của Step 0a-1.
    """
    _ghi_marker_dung(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path, STUB_GIT_BAN_THEO_DOI=" M scripts/deploy.sh", **_MAY_DANG_PHUC_VU
    )
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "cây làm việc BẨN")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_tep_chua_theo_doi_trong_build_context_thi_dung(tmp_path):
    """(5b) SHA khớp, có tệp CHƯA THEO DÕI trong build context ⇒ DỪNG.

    Break-glass cây nguồn BẬT (`QLTS_SSL_KIEM_CAY_NGUON=0`) để cổng 0a im lặng:
    ca này đỏ CHỈ vì Step 0a-1 — và cùng lúc khẳng định không biến nào mở được
    cổng mới trên máy đang phục vụ.
    """
    _ghi_marker_dung(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(
        tmp_path,
        STUB_GIT_CHUA_THEO_DOI="nginx/templates/them.conf.template",
        QLTS_SSL_KIEM_CAY_NGUON="0",
        **_MAY_DANG_PHUC_VU,
    )
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "có tệp CHƯA THEO DÕI trong build context")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_ma_dang_chay_khong_hoi_duoc_container_thi_dung(tmp_path):
    """(6) `ps -aq` lỗi ⇒ DỪNG — không biết máy trống hay đang phục vụ (§8).

    Đột biến cần canh: `… ps -aq … || true` biến lỗi thành "máy trống" và mở
    toang cổng (không marker, không so SHA).
    """
    rc, ra, lenh = _chay_setup_ssl(tmp_path, STUB_PS_UNG_DUNG_RC="1")
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, "không hỏi được container ứng dụng")


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
@pytest.mark.parametrize(
    "bien, ly_do",
    [
        ("STUB_GIT_STATUS_THEO_DOI_RC", "không đọc được trạng thái cây làm việc"),
        ("STUB_GIT_LS_RC", "không liệt kê được tệp chưa theo dõi"),
    ],
    ids=["git-status-loi", "git-ls-files-loi"],
)
def test_ma_dang_chay_git_loi_thi_dung(tmp_path, bien, ly_do):
    """(7) Không đọc được cây ⇒ DỪNG. Nhánh ANH EM của (5) / (5b) (§6).

    `x=$(git … || true)` biến lỗi thành "cây sạch" — đúng đột biến đã từng lọt
    ở cổng cây nguồn (xem `test_setup_ssl_khong_doc_duoc_git_status_thi_tu_choi_build`).
    """
    _ghi_marker_dung(tmp_path)
    rc, ra, lenh = _chay_setup_ssl(tmp_path, **{bien: "128"}, **_MAY_DANG_PHUC_VU)
    _khang_dinh_dung_truoc_step0(rc, ra, lenh, ly_do)


# Các dòng ĐỌC marker của deploy.sh Step 3b, NGUYÊN VĂN (sau khi bỏ thụt lề).
# setup-ssl.sh Step 0a-1 chép đúng chúng — hai bản của cùng một phép đọc, nên
# CLAUDE.md §7 buộc có ca khoá bằng nhau.
_DONG_DOC_MARKER = (
    r'_RA_OPS="${QLTS_ROLLBACK_OPS_DIR:-/opt/qlts-ops/rollback}"',
    r'_RA_MARKER="$_RA_OPS/last-deploy.marker"',
    r'if [ ! -f "$_RA_MARKER" ]; then',
    r'_ra_dem() { grep -cE "$1" "$_RA_MARKER" || true; }',
    r"""_RA_N=$(_ra_dem '^# deployed-sha'$'\t')""",
    r'if [ "$_RA_N" -ne 1 ]; then',
    r"""_RA_SRC=$(awk -F'\t' '$1=="# deployed-sha"{print $2}' "$_RA_MARKER")""",
    r'case "$_RA_SRC" in',
    r"""*[!0-9a-f]*) error "marker: deployed-sha '$_RA_SRC' có ký tự không phải hex thường" ;;""",
    r'if [ "${#_RA_SRC}" -ne 40 ]; then',
)


def _dong_ma_bo_thut_le(duong: Path) -> set[str]:
    return {
        d.strip()
        for d in _doc(duong).splitlines()
        if d.strip() and not d.lstrip().startswith("#")
    }


def test_doc_marker_setup_ssl_cung_cach_deploy():
    """(8) MỘT cách đọc "SHA đang chạy" (§7): setup-ssl.sh = deploy.sh Step 3b.

    Đổi cách đọc ở một bên (đường marker, luật đếm, awk, hex, độ dài) mà quên
    bên kia ⇒ đỏ. Danh sách phải khớp ở CẢ HAI tệp — kể cả khi deploy.sh đổi,
    ca này đỏ để buộc rà lại setup-ssl.sh.
    """
    deploy = _dong_ma_bo_thut_le(_DEPLOY)
    ssl = _dong_ma_bo_thut_le(_SETUP_SSL)
    thieu_deploy = [d for d in _DONG_DOC_MARKER if d not in deploy]
    assert not thieu_deploy, (
        "deploy.sh không còn đọc marker theo đúng các dòng này — rà lại CẢ "
        "setup-ssl.sh Step 0a-1 rồi cập nhật danh sách:\n  " + "\n  ".join(thieu_deploy)
    )
    thieu_ssl = [d for d in _DONG_DOC_MARKER if d not in ssl]
    assert not thieu_ssl, (
        "setup-ssl.sh Step 0a-1 đọc marker KHÁC deploy.sh — hai nguồn 'SHA đang "
        "chạy' sẽ trôi khỏi nhau:\n  " + "\n  ".join(thieu_ssl)
    )


# ---------------------------------------------------------------------------
# Đường vận hành: workflow deploy
# ---------------------------------------------------------------------------


def _dong_khong_comment(duong: Path) -> list[str]:
    return [d for d in _doc(duong).splitlines() if not d.lstrip().startswith("#")]


def test_workflow_pull_TRUOC_khi_chay_deploy_script():
    """Bash nạp script vào bộ nhớ lúc gọi — phải cập nhật cây TRƯỚC."""
    wf = _GOC / ".github" / "workflows" / "deploy.yml"
    if not wf.is_file():
        pytest.skip("không có .github/workflows/deploy.yml")
    dong = _dong_khong_comment(wf)

    def _vi_tri(mau: str) -> int:
        for i, d in enumerate(dong):
            if mau in d:
                return i
        return -1

    # Cây được cập nhật bằng `git pull --ff-only origin main` (bản cũ) HOẶC
    # `git fetch` + `git merge --ff-only "$SHA_MONG_DOI"` (bản ghim SHA — xem
    # tests/unit/test_deploy_ghim_sha.py). Bất biến cần canh là THỨ TỰ, không
    # phải tên lệnh; neo cứng vào chữ `git pull` làm guard đỏ oan ngay khi đường
    # ghim SHA thay nó, dù cây vẫn được cập nhật trước.
    #
    # `max` chứ không phải `min`: nếu có nhiều lệnh cập nhật cây thì lệnh CUỐI
    # CÙNG vẫn phải đứng trước lời gọi script.
    vt_pull = max(_vi_tri("git pull"), _vi_tri("git merge --ff-only"))
    # Neo vào LỜI GỌI, không vào chuỗi con `scripts/deploy.sh`: bản guard trước
    # lấy `max(_vi_tri("scripts/deploy.sh"), _vi_tri("deploy.sh"))`, mà chuỗi
    # thứ nhất là superset của chuỗi thứ hai nên CẢ HAI cùng trỏ về dòng
    # `test -f scripts/deploy.sh` — tức nó sắp thứ tự với phép kiểm tiền đề chứ
    # không phải với lời gọi. Dời lời gọi lên trên `git pull` mà test vẫn xanh.
    vt_chay = _vi_tri("bash scripts/deploy.sh")
    assert vt_pull != -1, "workflow deploy không cập nhật cây trước khi chạy script"
    assert vt_chay != -1, "workflow deploy không gọi `bash scripts/deploy.sh`"
    assert vt_pull < vt_chay, (
        "workflow chạy deploy.sh TRƯỚC khi pull — lần deploy đầu sau merge sẽ "
        "chạy bản script cũ"
    )
    assert "--ff-only" in "\n".join(dong), (
        "dùng `git pull --ff-only` để merge lạ không âm thầm xảy ra trên prod"
    )


def test_workflow_khong_chay_script_tu_tmp():
    """Chép script sang /tmp làm PROJECT_DIR suy từ BASH_SOURCE thành `/`."""
    wf = _GOC / ".github" / "workflows" / "deploy.yml"
    if not wf.is_file():
        pytest.skip("không có deploy.yml")
    assert "/tmp/deploy" not in "\n".join(_dong_khong_comment(wf)), (
        "workflow chạy deploy.sh từ /tmp — script suy PROJECT_DIR từ BASH_SOURCE "
        "nên project root sẽ thành `/`"
    )


# ---------------------------------------------------------------------------
# Cổng CI: gate phải NHÌN THẤY thứ nó canh
# ---------------------------------------------------------------------------

# Mọi đường dẫn mà chính tệp test này đọc. Sửa bất kỳ đường nào trong số đó đều
# có thể phá hợp đồng đóng gói — nên cả bộ phải nằm trong `paths:` của gate.
_DUONG_GUARD_DOC = [
    "docker-compose.yml",
    "docker-compose.rollback.yml",
    "nginx/Dockerfile",
    "nginx/templates/default.conf.template",
    "nginx/docker-entrypoint.d/10-qlts-kiem-bien.sh",
    "scripts/nginx-apply.sh",
    "scripts/nginx-verify.sh",
    "scripts/deploy.sh",
    "scripts/setup-ssl.sh",
    ".github/workflows/deploy.yml",
    "tests-e2e/nginx-packaging/docker-compose.nginx-test.yml",
]


def _khop_glob(duong: str, mau: str) -> bool:
    """Khớp kiểu `paths:` của GitHub Actions, đủ dùng cho các mẫu ta khai."""
    if mau.endswith("/**"):
        return duong.startswith(mau[:-2])
    if mau.endswith("/*"):
        return duong.startswith(mau[:-1]) and "/" not in duong[len(mau) - 1 :]
    return duong == mau


def test_bo_loc_paths_cua_gate_phu_moi_duong_ma_guard_doc():
    """Gate không nhìn thấy thứ nó canh thì nó không canh gì cả.

    `paths:` của `backend-test.yml` trước 13-08-2026 không có `docker-compose.yml`
    lẫn `nginx/**` — mà bộ guard này gần như CHỈ khẳng định về hai thứ đó. Nghĩa
    là đúng những sửa đổi nó sinh ra để chặn (mount lại `conf.d`, bỏ `DOMAIN`,
    dời template) lại là những sửa đổi khiến workflow không chạy: required check
    treo ở "expected, not run", và lối thoát tự nhiên là chạm bừa một tệp trong
    `Backend_FastAPI/`. Memory `ci-allowlist-tep-khong-duoc-gac`.
    """
    wf = _GOC / ".github" / "workflows" / "backend-test.yml"
    if not wf.is_file():
        pytest.skip("không có backend-test.yml")
    noi_dung = yaml.safe_load(_doc(wf))
    # `on:` là hằng `True` của YAML 1.1 khi safe_load — tra cả hai khoá.
    kich_hoat = noi_dung.get("on", noi_dung.get(True, {}))
    mau = kich_hoat.get("pull_request", {}).get("paths") or []
    assert mau, "backend-test.yml không có bộ lọc `paths:`"
    # `_TAI_LIEU_VAN_HANH` cũng phải nằm trong danh sách: guard tài liệu ĐỌC
    # từng tệp trong đó, nên một tệp không có mặt ở `paths:` là một tệp mà guard
    # canh trên giấy còn CI thì không bao giờ chạy để canh. `PRODUCTION_DEPLOY_
    # GUIDE.md` đã đúng vào ca đó. `_TEP_HUONG_DAN_AGENT` cũng thế: guard `-f`
    # đọc từng tệp trong đó, mà CLAUDE.md/AGENTS.md ở gốc không thuộc mẫu nào.
    can_phu = _DUONG_GUARD_DOC + _TAI_LIEU_VAN_HANH + _TEP_HUONG_DAN_AGENT
    thieu = [d for d in can_phu if not any(_khop_glob(d, m) for m in mau)]
    assert not thieu, (
        f"gate `pytest` KHÔNG chạy khi các đường sau đổi: {thieu}. "
        f"Bộ lọc hiện có: {mau}"
    )


# ---------------------------------------------------------------------------
# Override E2E: phải hỏi MODEL COMPOSE SAU KHI GỘP, không đọc YAML thô
# ---------------------------------------------------------------------------

_E2E = _GOC / "tests-e2e" / "nginx-packaging"
_E2E_OVERRIDE = _E2E / "docker-compose.nginx-test.yml"
_E2E_README = _E2E / "README.md"


def test_override_e2e_dung_override_cho_ports_va_profiles():
    """Lớp tĩnh — luôn chạy, kể cả khi không có Docker.

    Compose GỘP danh sách: `ports: []` không xoá cổng nào, và `profiles: [x]`
    NỐI vào chứ không thay, nên giá trị gộp thành `["production","x"]` và
    service vẫn khớp `--profile production`. Chỉ `!override` mới thay thật.
    """
    if not _E2E_OVERRIDE.is_file():
        pytest.skip("không có override E2E")
    tho = _doc(_E2E_OVERRIDE)
    assert not re.search(r"^\s*ports:\s*\[\]\s*$", tho, re.M), (
        "còn `ports: []` trần — nó KHÔNG gỡ cổng nào; Compose gộp danh sách"
    )
    assert re.search(r"profiles:\s*!override", tho), (
        "`profiles:` của certbot thiếu `!override` — giá trị gộp vẫn chứa "
        "`production`, nên `up -d` khởi động một certbot thật với vòng gia hạn "
        "12h sống qua cả lần khởi động lại máy"
    )


def _co_docker() -> bool:
    import shutil

    return shutil.which("docker") is not None


@pytest.mark.skipif(not _co_docker(), reason="cần Docker CLI để hỏi model Compose")
def test_model_compose_sau_khi_gop_dung_nhu_override_tuyen_bo(tmp_path):
    """Lớp hành vi — hỏi CHÍNH Compose, vì luật gộp không đọc được từ YAML thô.

    Bản trước khai `profiles: - khong-dung` và `ports: []` rồi coi như xong;
    một phép kiểm parse YAML cũng sẽ "thấy" đúng như thế và báo xanh. Chỉ khi
    hỏi `docker compose config` mới lộ ra giá trị gộp thật.

    Chỉ SKIP khi thật sự không nói chuyện được với Docker daemon. Mọi lỗi khác
    của `docker compose config` là FAIL: một bài kiểm biến lỗi thành skip thì
    nó chỉ còn là một dòng xanh, và đó đúng là lớp sai mà cả PR này đang vá.
    """
    import json
    import os
    import subprocess

    if not _E2E_OVERRIDE.is_file():
        pytest.skip("không có override E2E")

    # Tệp env rỗng, có thật, nằm ngoài repo — KHÔNG dùng `/dev/null` (trên
    # Windows nó bị hiểu thành một đường dẫn tương đối không tồn tại, và cả bài
    # kiểm rơi vào nhánh skip).
    env_rong = tmp_path / "rong.env"
    env_rong.write_text("", encoding="utf-8")

    moi_truong = {
        **os.environ,
        "MSYS_NO_PATHCONV": "1",
        "DOMAIN": "nginx-test.local",
        "POSTGRES_PASSWORD": "x",
        "NEXT_PUBLIC_API_URL": "http://x",
        "TEST_BACKEND_IMAGE": "busybox",
        "TEST_FRONTEND_IMAGE": "busybox",
        "QLTS_ENV_FILE": str(env_rong),
    }
    ket_qua = subprocess.run(
        [
            "docker", "compose",
            "-f", str(_COMPOSE),
            "-f", str(_E2E_OVERRIDE),
            "--profile", "production",
            "config", "--format", "json",
        ],
        cwd=str(_GOC),
        capture_output=True,
        text=True,
        env=moi_truong,
    )
    if ket_qua.returncode != 0:
        loi = ket_qua.stderr.lower()
        khong_co_daemon = any(
            d in loi
            for d in (
                "cannot connect to the docker daemon",
                "docker daemon is not running",
                "is not a docker command",
                "permission denied while trying to connect",
            )
        )
        if khong_co_daemon:
            pytest.skip(f"không nói chuyện được với Docker daemon: {ket_qua.stderr[:160]}")
        pytest.fail(f"`docker compose config` lỗi: {ket_qua.stderr[:600]}")

    dich_vu = json.loads(ket_qua.stdout)["services"]
    assert "certbot" not in dich_vu, (
        "certbot VẪN nằm trong stack kiểm sau khi gộp — `profiles` bị NỐI chứ "
        "không bị thay. Lệnh `up -d` trong README sẽ khởi động một certbot thật."
    )
    # KHÔNG khẳng định "postgres không publish cổng": trong `docker-compose.yml`
    # production, postgres vốn đã không publish gì (cổng 5433 chỉ có ở
    # `docker-compose.override.yml` của dev). Một khẳng định như thế đúng kể cả
    # khi `!override` bị gỡ sạch — tức nó không canh gì cả.
    # Khẳng định CÓ NỘI DUNG: sau khi gộp, không service nào được mở ra ngoài
    # loopback. Nó đúng cho hôm nay (chỉ nginx publish) và vẫn còn răng vào ngày
    # ai đó thêm cổng cho một service khác.
    lo_ra_ngoai = {
        ten: [p for p in dv.get("ports", []) if p.get("host_ip") not in ("127.0.0.1",)]
        for ten, dv in dich_vu.items()
        if any(p.get("host_ip") not in ("127.0.0.1",) for p in dv.get("ports", []))
    }
    assert not lo_ra_ngoai, (
        f"stack KIỂM đang mở cổng ra ngoài loopback sau khi gộp: {lo_ra_ngoai}. "
        "Nó chạy trên máy người phát triển và trên cùng host với stack thật."
    )
    cong_nginx = dich_vu["nginx"].get("ports", [])
    assert cong_nginx, "nginx của stack kiểm không publish cổng nào — E2E sẽ không gọi được"
    assert {str(p.get("published")) for p in cong_nginx} != {"80", "443"}, (
        "nginx của stack kiểm vẫn giữ 80/443 của production — `ports` bị GỘP "
        "chứ không bị thay"
    )


_ROLLBACK = _GOC / "docker-compose.rollback.yml"

# Bốn service ứng dụng có ảnh RIÊNG (`<project>-<service>`), nên rollback phải
# ghim đủ bốn. Lùi backend mà quên celery là chạy worker phiên bản MỚI trên lược
# đồ CSDL đã lùi.
_SERVICE_PHAI_LUI = ["backend", "celery-worker", "celery-beat", "frontend"]


def test_co_tep_rollback_ghim_anh_cu():
    """Bốn service ứng dụng KHÔNG được rơi khỏi bản ghim.

    ⚠️ Phép kiểm này CỐ Ý không còn đòi bằng ĐÚNG bốn. Owner chốt Đường A ngày
    24-09-2026: mọi image runtime bị ``compose build`` ghi đè đều phải có tài sản
    rollback — nghĩa là **nginx cũng nằm trong bản ghim**, và một service
    ``build:`` thứ sáu sau này cũng vậy. Đòi bằng đúng bốn ở đây là mã hoá chính
    sách CŨ vào một chỗ thứ ba, và nó sẽ đỏ ở đúng ca đang làm ĐÚNG.

    Bất biến "bản ghim phủ HẾT tập bị build" có **một tầng chủ sở hữu duy nhất**:
    ``tests/unit/test_rollback_asset_contract.py``. Tệp này chỉ giữ mối lo riêng
    của nó — bốn service ứng dụng không được quên.
    """
    assert _ROLLBACK.is_file(), (
        "thiếu docker-compose.rollback.yml — không có nó thì rollback phải sinh "
        "ad-hoc giữa lúc sự cố, đúng thứ runbook cấm"
    )
    noi_dung = set(_tai_compose(_ROLLBACK)["services"])
    thieu = sorted(set(_SERVICE_PHAI_LUI) - noi_dung)
    assert not thieu, (
        f"rollback THIẾU service ứng dụng {thieu}; hiện ghim: {sorted(noi_dung)}. "
        "Lùi backend mà quên celery là chạy worker phiên bản MỚI trên lược đồ "
        "CSDL đã lùi."
    )


@pytest.mark.skipif(not _co_docker(), reason="cần Docker CLI để hỏi model Compose")
def test_model_compose_rollback_chon_dung_bon_anh_cu(tmp_path):
    """Bằng chứng hành vi, không phải bằng chứng chữ.

    Quy trình rollback cũ đọc trên giấy thì hợp lý và chạy thì exit 0 — chỉ có
    model Compose mới nói ra rằng không ảnh cũ nào được chọn.
    """
    import json
    import os
    import subprocess

    if not _ROLLBACK.is_file():
        pytest.skip("chưa có docker-compose.rollback.yml")
    env_rong = tmp_path / "rong.env"
    env_rong.write_text("", encoding="utf-8")
    moi_truong = {
        **os.environ,
        "MSYS_NO_PATHCONV": "1",
        "DOMAIN": "nginx-test.local",
        "POSTGRES_PASSWORD": "x",
        "NEXT_PUBLIC_API_URL": "http://x",
        "QLTS_ENV_FILE": str(env_rong),
        "QLTS_ROLLBACK_TAG": "tag-cu-kiem-thu",
    }

    def _config(moi_truong_chay):
        return subprocess.run(
            [
                "docker", "compose",
                "-f", str(_COMPOSE), "-f", str(_ROLLBACK),
                "--profile", "production", "config", "--format", "json",
            ],
            cwd=str(_GOC), capture_output=True, text=True, env=moi_truong_chay,
        )

    kq = _config(moi_truong)
    if kq.returncode != 0:
        loi = kq.stderr.lower()
        if "cannot connect to the docker daemon" in loi or "is not a docker command" in loi:
            pytest.skip(f"không nói chuyện được với Docker daemon: {kq.stderr[:160]}")
        pytest.fail(f"`docker compose config` lỗi: {kq.stderr[:600]}")

    dich_vu = json.loads(kq.stdout)["services"]
    for ten in _SERVICE_PHAI_LUI:
        s = dich_vu[ten]
        assert s.get("image") == f"qlts-{ten}:tag-cu-kiem-thu", (
            f"`{ten}` không được ghim về ảnh cũ; hiện image={s.get('image')!r}"
        )
        assert not s.get("build"), (
            f"`{ten}` vẫn còn `build:` — `up -d` sẽ dựng lại từ mã MỚI, tức "
            "không rollback gì cả"
        )
    # ĐỔI CHÍNH SÁCH 24-09-2026 (Đường A): nginx nay CŨNG được ghim bằng ảnh bất
    # biến. Câu cũ ở đây đòi `nginx` VẪN còn `build:` — đó là chính sách CŨ, và
    # đây là chỗ THỨ BA mã hoá nó (sau `_SERVICE_PHAI_LUI` và chú thích trong
    # `docker-compose.rollback.yml`). Nó chỉ chạy khi có Docker CLI, nên nó im
    # lặng ở máy không có `docker` trong container và chỉ đỏ trên CI.
    #
    # Vì sao đổi: "dựng lại từ nguồn" KHÔNG tương đương "lùi về đúng ảnh cũ" —
    # base image, build-arg và cache đều có thể đã đổi giữa hai lần build. Nguồn
    # git vẫn là cổng NỘI DUNG của nginx (G1 của `nginx-apply.sh`); ảnh đã ghim
    # là TÀI SẢN ROLLBACK, không phải nguồn chuẩn thứ hai.
    s_nginx = dich_vu["nginx"]
    assert s_nginx.get("image") == "qlts-nginx:tag-cu-kiem-thu", (
        f"`nginx` không được ghim về ảnh cũ; hiện image={s_nginx.get('image')!r}"
    )
    assert not s_nginx.get("build"), (
        "`nginx` vẫn còn `build:` — `up -d` sẽ dựng lại từ mã MỚI thay vì dùng "
        "ảnh đã ghim, tức không rollback gì cả"
    )

    # Quên tag phải ĐỔ, không được lặng lẽ dựng lại ảnh hiện hành.
    thieu_tag = {k: v for k, v in moi_truong.items() if k != "QLTS_ROLLBACK_TAG"}
    assert _config(thieu_tag).returncode != 0, (
        "thiếu QLTS_ROLLBACK_TAG mà lệnh vẫn xanh — đúng cái bẫy của quy trình cũ"
    )


@pytest.mark.skipif(not _co_docker(), reason="cần Docker CLI để hỏi model Compose")
def test_backend_lui_ban_khong_tu_chay_migration_con_deploy_thuong_thi_co(tmp_path):
    """Ảnh cũ tự chạy `alembic upgrade head` trên lược đồ mới hơn nó thì dừng, lặp mãi. Cửa sổ lệnh đang đặt cờ ngược lại cũng không
    được thắng; và cờ ấy chỉ có khi lùi: lượt deploy thường vẫn phải tự chạy migration lúc khởi động."""
    env_rong = tmp_path / "rong.env"
    env_rong.write_text("", encoding="utf-8")
    moi_truong = {**os.environ, "MSYS_NO_PATHCONV": "1", "DOMAIN": "nginx-test.local", "POSTGRES_PASSWORD": "x", "NEXT_PUBLIC_API_URL": "http://x",
                  "QLTS_ENV_FILE": str(env_rong), "QLTS_ROLLBACK_TAG": "tag-cu-kiem-thu", "RUN_MIGRATIONS_ON_STARTUP": "true"}
    co = {}
    for luot, tep in {"lui": [_COMPOSE, _ROLLBACK], "deploy": [_COMPOSE]}.items():
        kq = subprocess.run(
            ["docker", "compose", *(x for t in tep for x in ("-f", str(t))), "--profile", "production", "config", "--format", "json"],
            cwd=str(_GOC), capture_output=True, text=True, encoding="utf-8", env=moi_truong, timeout=60)
        if "is not a docker command" in kq.stderr.lower():
            pytest.skip(f"không có Compose: {kq.stderr[:160]}")
        assert kq.returncode == 0, kq.stderr[:600]
        co[luot] = json.loads(kq.stdout)["services"]["backend"]["environment"]["RUN_MIGRATIONS_ON_STARTUP"]
    assert co == {"lui": "false", "deploy": "true"}


_RUNBOOK = _GOC / "Documents" / "ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md"
_PREFLIGHT = _GOC / "scripts" / "rollback-preflight.sh"


def _khoi_rollback() -> list[tuple[int, str]]:
    r"""Các LỆNH trong §8.1 (khối rollback), kèm số dòng của dòng đầu lệnh.

    Dòng nối tiếp `\` được NỐI LẠI. Không nối thì guard mù: lệnh
        docker compose -f docker-compose.yml -f docker-compose.rollback.yml \
            --env-file .env.production --profile production up -d --wait \
            backend celery-worker celery-beat frontend
    có `docker compose` ở dòng 1 và tên service ở dòng 3, nên một phép kiểm
    theo từng dòng thấy "lệnh compose không chạm service nào" rồi bỏ qua. Bản
    nháp đầu của chính guard này đã xanh vô nghĩa đúng như vậy — 0/3 đột biến
    bị bắt — cho tới khi mỗi lệnh được đột biến riêng lẻ mới lộ ra.
    """
    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 8.1")
    j = noi_dung.index("### 8.2", i)
    truoc = noi_dung[:i].count("\n")
    ra: list[tuple[int, str]] = []
    trong = False
    dang_noi: tuple[int, str] | None = None
    for k, dong in enumerate(noi_dung[i:j].splitlines(), start=truoc + 1):
        if dong.lstrip().startswith("```"):
            trong = not trong
            continue
        if not trong or not dong.strip() or dong.lstrip().startswith("#"):
            continue
        if dang_noi is not None:
            so_dau, truoc_do = dang_noi
            gop = truoc_do + " " + dong.strip()
        else:
            so_dau, gop = k, dong
        if gop.rstrip().endswith("\\"):
            dang_noi = (so_dau, gop.rstrip()[:-1].rstrip())
        else:
            dang_noi = None
            ra.append((so_dau, gop))
    if dang_noi is not None:
        ra.append(dang_noi)
    return ra


def test_kiem_tai_san_rollback_chay_TRUOC_khi_cham_CSDL():
    """Đảo thứ tự này là tự đưa mình vào trạng thái không tiến không lùi.

    Bản trước khôi phục CSDL rồi mới đi tìm ảnh cũ. Ảnh không còn (registry đã
    dọn, tag đã trôi, máy đã prune) thì lúc phát hiện, lược đồ CŨ đã được nạp
    lại trong khi mã đang chạy vẫn là mã MỚI.
    """
    assert _PREFLIGHT.is_file(), "thiếu scripts/rollback-preflight.sh"
    dong = _khoi_rollback()
    vt_kiem = next((i for i, (_, d) in enumerate(dong) if "rollback-preflight.sh" in d), -1)
    vt_db = next((i for i, (_, d) in enumerate(dong) if "restore-db.sh" in d), -1)
    assert vt_kiem != -1, "§8.1 không gọi scripts/rollback-preflight.sh"
    assert vt_db != -1, "§8.1 không còn bước khôi phục CSDL?"
    assert vt_kiem < vt_db, (
        "kiểm tài sản rollback nằm SAU `restore-db.sh` — CSDL bị đụng trước khi biết "
        "có đường lùi hay không"
    )


def test_rollback_khong_nuot_loi():
    """`docker pull ... || echo "DUNG LAI"` trả exit 0 rồi chạy tiếp."""
    pham = [
        f"{so}: {d.strip()[:80]}"
        for so, d in _khoi_rollback()
        if re.search(r"\|\|\s*echo", d)
    ]
    assert not pham, (
        "§8.1 còn nuốt lỗi bằng `|| echo` — trong cửa sổ rollback thì một lệnh "
        f"hỏng phải DỪNG, không phải in ra một câu rồi đi tiếp: {pham}"
    )


def test_moi_lenh_sau_khi_lui_deu_giu_tep_rollback():
    """Thiếu một `-f` ở bước sau là tự hoàn tác rollback, im lặng.

    Đo model: có tệp rollback thì `backend image=qlts-backend:<cũ> build=false`;
    thiếu nó thì `image=None build=true` — tức `up` dựng lại từ mã MỚI. Bản
    trước đúng vào bẫy ấy ở Step "restore env/config" và Step "unlock".
    """
    dong = _khoi_rollback()
    bat_dau = next(
        (i for i, (_, d) in enumerate(dong)
         if "rollback-preflight.sh" in d or "docker-compose.rollback.yml" in d),
        None,
    )
    assert bat_dau is not None, "§8.1 không hề nhắc tới tài sản rollback"
    pham = []
    for so, d in dong[bat_dau:]:
        if "docker compose" not in d:
            continue
        if not any(s in d for s in _SERVICE_PHAI_LUI):
            continue  # nginx build từ cây git là đúng, không cần tệp rollback
        if re.search(r"--profile production stop ", d):
            continue  # dừng thì không dựng gì
        if "-f docker-compose.rollback.yml" not in d:
            pham.append(f"{so}: {d.strip()[:90]}")
    # Lượt L1b: §8.1 không còn `up` gõ tay — bốn dịch vụ lùi qua `scripts/rollback-up.sh`.
    # Bất biến DỜI theo lệnh: mọi lệnh compose chạm service đã lùi TRONG script cũng phải mang
    # tệp rollback, và script phải còn ÍT NHẤT một `up` (không thì phần này xanh rỗng).
    nguon = _doc(_GOC / "scripts" / "rollback-up.sh").replace("\\\n", " ")
    lenh_sc = [
        d for d in nguon.splitlines()
        if "docker compose" in d.split("#", 1)[0] and any(s in d for s in _SERVICE_PHAI_LUI + ["$DS", "${DS"])
    ]
    assert any(re.search(r"\bup\b", d) for d in lenh_sc), (
        "scripts/rollback-up.sh không còn lệnh `docker compose … up` nào chạm dịch vụ đã lùi — "
        "phần soi script đang canh hụt"
    )
    pham += [
        f"rollback-up.sh: {d.strip()[:90]}" for d in lenh_sc if "-f docker-compose.rollback.yml" not in d
    ]
    assert not pham, (
        "lệnh compose chạm service đã lùi mà THIẾU `-f docker-compose.rollback.yml`:\n  "
        + "\n  ".join(pham)
    )


def test_tag_rollback_lay_tu_container_dang_chay_khong_tu_latest():
    """`qlts-<service>:latest` là tag DI ĐỘNG.

    Nó có thể đã trôi sang một bản build khác từ trước khi ta chạm vào, nên tag
    từ nó là tạo ra tài sản rollback SAI ngay lúc tạo — và không gì phát hiện
    được về sau. `.Image` của container đang chạy mới là "phiên bản đang phục vụ".
    """
    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 5.4")
    j = noi_dung.index("### 5.5", i)
    khoi = noi_dung[i:j]
    assert not re.search(r"docker tag\s+\"?qlts-\$?\{?S?\}?[^\"\s]*:latest", khoi), (
        "§5.4 còn tag từ `:latest` — phải lấy `.Image` của container đang chạy"
    )
    assert "ps -q" in khoi and "{{.Image}}" in khoi, (
        "§5.4 phải suy ảnh từ container đang chạy (`ps -q` → `inspect .Image`)"
    )
    assert "MANIFEST" in khoi, (
        "§5.4 phải ghi manifest (service · container ID · image ID · reference) — "
        "đó là thứ `rollback-preflight.sh` đối chiếu để phát hiện tag đã trôi"
    )


_GUIDE = _GOC / "Documents" / "PRODUCTION_DEPLOY_GUIDE.md"


def test_runbook_push_registry_khong_bi_nuot_loi():
    """`set +e` trước vòng `docker push` biến "đẩy hỏng" thành im lặng.

    Hậu quả không dừng ở đó: tag khi ấy chỉ tồn tại TRÊN MÁY, mà preflight lại
    `docker image inspect` trước — thấy tag cục bộ nên không bao giờ `pull`.
    Cổng T-1d vì thế ĐẠT cho một tài sản rollback sẽ bốc hơi ngay khi máy chủ
    mất hoặc bị prune.
    """
    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 5.4")
    j = noi_dung.index("### 5.5", i)
    # Chỉ giữ dòng LỆNH: chú thích của chính khối này có nhắc cả `set -e` lẫn
    # `docker push`, nên neo vào chuỗi thô sẽ khớp trúng câu văn và guard xanh
    # vô nghĩa — bản nháp đầu đã đúng như vậy (0/1 đột biến bị bắt).
    lenh = [d for d in noi_dung[i:j].splitlines() if d.strip() and not d.lstrip().startswith("#")]
    vt_push = next((k for k, d in enumerate(lenh) if re.match(r"\s*docker push\b", d)), -1)
    assert vt_push != -1, "§5.4 không còn dòng LỆNH `docker push`?"
    truoc = "\n".join(lenh[:vt_push])
    vt_bat = max(k for k, d in enumerate(lenh[:vt_push]) if d.strip() == "set -e")
    vt_tat = max((k for k, d in enumerate(lenh[:vt_push]) if d.strip() == "set +e"), default=-1)
    assert "set -e" in truoc, "vòng push không nằm trong phạm vi `set -e`"
    assert vt_bat > vt_tat, (
        "`set +e` được bật lại TRƯỚC vòng `docker push` — lỗi đẩy ảnh sẽ bị nuốt, "
        "và preflight vẫn ĐẠT vì tag cục bộ khiến nó không bao giờ `pull`"
    )


def test_preflight_kiem_anh_co_that_NGOAI_may():
    """Ảnh có trên máy này không chứng minh còn rollback được sau khi mất máy."""
    ma = _ma_lenh(_PREFLIGHT)
    assert "docker manifest inspect" in ma, (
        "preflight chỉ kiểm ảnh cục bộ — phải hỏi registry bằng "
        "`docker manifest inspect` (không tải ảnh) mới biết tài sản có ở ngoài máy"
    )
    assert "QLTS_ROLLBACK_LOCAL_ONLY" in ma, (
        "phải có đường chấp nhận rủi ro TƯỜNG MINH cho ca không dùng registry — "
        "im lặng bỏ qua thì lại thành cổng xanh giả"
    )


def test_rollback_khoi_phuc_cay_nginx_chinh_xac():
    """`cp -r backup/* nginx/` để lại tệp mà bản LỖI thêm vào.

    Image dựng ra là bản LAI giữa cấu hình cũ và chính cấu hình vừa gây sự cố,
    nên rollback có thể tái tạo lại đúng sự cố.
    """
    khoi = "\n".join(d for _, d in _khoi_rollback())
    assert not re.search(r"cp\s+-r\s+\S*nginx_backup\S*\s+nginx/", khoi), (
        "còn `cp -r … nginx/` — chép chồng KHÔNG xoá tệp chỉ có ở bản lỗi"
    )
    assert re.search(r"git checkout --no-overlay\s+\"?\$\w+\"?\s+--\s+nginx/", khoi), (
        "phải `git checkout --no-overlay <pre-cutover-sha> -- nginx/` để cây khớp CHÍNH XÁC: "
        "thiếu cờ ấy thì tệp bản lỗi thêm vào vẫn ở lại, và `git clean` không xoá tệp đã được theo dõi"
    )
    assert "git clean -fd nginx/" in khoi, (
        "thiếu `git clean -fd nginx/` — tệp chưa vào git vẫn ở lại"
    )
    # Neo vào LỆNH GHI, không vào chuỗi "git-rev" — chuỗi ấy còn xuất hiện ở
    # dòng `awk` đọc lại và ở chú thích mô tả cột manifest, nên một phép kiểm
    # `"git-rev" in ...` vẫn xanh sau khi lệnh ghi đã bị gỡ.
    assert re.search(r"printf[^\n]*git-rev[^\n]*>>\s*\"?\$MANIFEST", _doc(_RUNBOOK)), (
        "§5.4 phải GHI revision git vào manifest; không có nó thì Step 5 không "
        "biết `git checkout` về đâu"
    )


def test_deploy_guide_build_ca_nginx():
    """nginx nay có `build:` + tag cố định — bỏ nó ra là dùng lại ảnh CŨ.

    `up -d` không tự dựng lại khi tag `qlts-nginx:local` đã tồn tại, nên thay
    đổi template/entrypoint lặng lẽ không được deploy. Đường `scripts/deploy.sh`
    build `--parallel` toàn bộ nên miễn nhiễm; chỉ đường deploy TAY mới hở.
    """
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    pham = []
    for so, dong in _dong_lenh_trong_tai_lieu(_GUIDE):
        if "docker compose" not in dong or " build " not in dong:
            continue
        if "..." in dong:
            continue
        # Chỉ bắt lần build ĐẦY ĐỦ (cả backend lẫn frontend). Build một service
        # là chủ ý — "chỉ deploy backend" thì dựng lại nginx là thừa; ca đụng
        # `nginx/` đã có khối riêng chỉ sang `scripts/nginx-apply.sh`.
        day_du = "backend" in dong and "frontend" in dong
        if day_du and "nginx" not in dong:
            pham.append(f"{so}: {dong.strip()[:95]}")
    assert not pham, (
        "lệnh build ĐẦY ĐỦ trong hướng dẫn deploy tay bỏ sót `nginx` — máy đã có "
        "tag `qlts-nginx:local` sẽ dùng lại ảnh CŨ:\n  " + "\n  ".join(pham)
    )
    assert "nginx-apply.sh" in _doc(_GUIDE), (
        "hướng dẫn deploy tay phải chỉ đường cho ca đụng `nginx/` sang "
        "scripts/nginx-apply.sh (dựng candidate + đo request thật)"
    )


def test_preflight_dinh_nghia_moi_ham_no_goi():
    """Hàm gọi mà chưa định nghĩa = `exit 127` dưới `set -e`.

    `warn` từng được gọi ở nhánh `QLTS_ROLLBACK_LOCAL_ONLY=1` mà không hề được
    định nghĩa. Nhánh ấy chưa từng được chạy nên không ai thấy — đúng loại đường
    thoát hiểm chỉ hỏng đúng lúc cần tới.
    """
    ma = _ma_lenh(_PREFLIGHT)
    dinh_nghia = set(re.findall(r"^\s*(\w+)\s*\(\)\s*\{", ma, re.M))
    goi = set(re.findall(r"^\s*(log|warn|error)\b", ma, re.M))
    thieu = sorted(goi - dinh_nghia)
    assert not thieu, f"gọi hàm chưa định nghĩa (exit 127 dưới `set -e`): {thieu}"


def test_preflight_kiem_git_sha_TRUOC_khi_cham_csdl():
    """Manifest hỏng / commit biến mất chỉ lộ ra SAU `pg_restore` là quá muộn."""
    ma = _ma_lenh(_PREFLIGHT)
    # Neo vào ĐÚNG phép kiểm commit (`^{commit}`), không vào chuỗi `git cat-file`
    # chung: script còn một `cat-file -e …:nginx` nữa, nên phép kiểm lỏng vẫn
    # xanh sau khi phép kiểm commit đã bị gỡ.
    assert re.search(r"git cat-file -e[^\n]*\^\{commit\}", ma), (
        "preflight phải xác nhận commit pre-cutover CÒN TỒN TẠI; §8.1 Step 5 mới "
        "`git checkout` thì lúc đó CSDL đã bị `pg_restore --clean` phá"
    )
    assert re.search(r"\[0-9a-f\]\{40\}", ma), (
        "phải kiểm git-rev là SHA ĐẦY ĐỦ 40 ký tự — SHA rút gọn có thể mơ hồ"
    )
    assert re.search(r"cat-file -e[^\n]*:nginx", ma), (
        "phải xác nhận commit đó CÓ thư mục nginx/"
    )


def test_preflight_doi_chieu_DIGEST_chu_khong_chi_ton_tai_tag():
    """Tag ở registry có thể đã bị đẩy đè bởi một ảnh KHÁC.

    `docker manifest inspect <tag>` chỉ chứng minh "có gì đó ở đó", không chứng
    minh đó là ảnh cũ. Digest thì bất biến.
    """
    ma = _ma_lenh(_PREFLIGHT)
    assert re.search(r"docker manifest inspect\s+\"?\$DIGEST", ma), (
        "phải hỏi registry BẰNG DIGEST đã ghi, không bằng tag"
    )
    # Neo vào lệnh ĐỌC trường offsite, không vào chuỗi `# offsite` — chuỗi ấy
    # còn nằm trong chính thông điệp lỗi, nên phép kiểm lỏng vẫn xanh sau khi
    # lệnh đọc đã bị gỡ.
    assert re.search(r'awk[^\n]*\$1=="# offsite"[^\n]*\$MANIFEST', ma), (
        "phải ĐỌC trường offsite từ manifest — mất host thì còn ảnh trên registry "
        "nhưng không biết digest nào là ảnh cũ"
    )
    assert "RepoDigests" in _doc(_RUNBOOK), (
        "§5.4 phải ghi digest (`docker inspect --format '{{index .RepoDigests 0}}'`) "
        "vào manifest sau mỗi lần push"
    )


# Ký tự mà SAU nó một TỪ mới bắt đầu ⇒ `#` đứng ngay sau mở chú thích (bash chỉ coi `#` là chú thích ở ĐẦU TỪ).
_BIEN_GIOI_TU = frozenset(" \t;&|")


def _bo_khoang_trang_thoat_cuoi(giu: list[str]) -> None:
    r"""Bỏ khoảng trắng (thường hay đã thoát `\ `) ở CUỐI phần lệnh của một dòng đã kết thúc — sửa tại chỗ."""
    while giu and (giu[-1].isspace() or giu[-1] in ("\\ ", "\\\t")):
        giu.pop()


def _quet_dong_lenh(dong: str, nhay: str | None, dau_tu: bool) -> tuple[str, str | None, bool, bool]:
    r"""Quét MỘT dòng như bash. → (phần lệnh còn giữ, nháy còn mở, `#` kế tiếp có mở chú thích được không, lệnh còn nối).

    Luật hỗ trợ (và chỉ chúng):
      * nháy ĐƠN ``'…'``: mọi ký tự là chữ, kể cả ``#`` và ``\``, tới nháy đơn kế tiếp;
      * nháy KÉP ``"…"``: ``\`` thoát đúng bốn ký tự ``" \ $ ```; còn lại ``\`` là chữ; ``#`` là chữ;
      * hai loại nháy có thể kéo qua nhiều dòng (``nhay`` mang sang dòng sau);
      * NGOÀI nháy: ``\x`` là MỘT ký tự đã thoát (``\\`` ở cuối dòng KHÔNG nối; ``\ `` là dấu cách đã thoát, không ngắt từ);
        ``\`` ngay cuối dòng nối dòng; ``#`` ở ĐẦU TỪ (đầu dòng, sau dấu cách / tab / ``;`` ``&`` ``|``) mở chú thích tới hết
        dòng — chú thích KẾT THÚC lệnh (dòng sau là lệnh khác, dù chú thích kết thúc bằng ``\``).
    Giới hạn (không hỗ trợ): ``$'…'`` (ANSI-C), heredoc ``<<EOF``, ``#`` sau ``(`` ``)`` ``<`` ``>``, nháy nằm trong ``$(…)`` lồng nháy.
    Một dấu cách / tab ĐÃ THOÁT đứng CUỐI lệnh (``… backend \  # ghi chú``) bị bỏ: bash coi nó là một đối số chỉ gồm dấu cách
    — vô nghĩa, và KHÔNG để nó thành "tên dịch vụ lạ" làm ồn lý do đỏ của chính dòng đó.
    """
    giu: list[str] = []
    i, n = 0, len(dong)
    while i < n:
        c = dong[i]
        if nhay == "'":
            giu.append(c)
            if c == "'":
                nhay = None
            i += 1
        elif nhay == '"':
            if c == "\\" and i + 1 == n:  # `\` + xuống dòng TRONG nháy kép: bash bỏ cả hai
                return "".join(giu), nhay, False, True
            if c == "\\" and dong[i + 1] in '"\\$`':
                giu.append(dong[i:i + 2])
                i += 2
                continue
            giu.append(c)
            if c == '"':
                nhay = None
            i += 1
        elif c == "\\":
            if i + 1 == n:  # `\` ngay cuối dòng NGOÀI nháy: nối dòng
                return "".join(giu), None, dau_tu, True
            giu.append(dong[i:i + 2])  # `\x`: một ký tự đã thoát (gồm `\\`, `\ `, `\#`)
            dau_tu = False
            i += 2
        elif c == "#" and dau_tu:
            _bo_khoang_trang_thoat_cuoi(giu)
            return "".join(giu), None, False, False
        else:
            if c in "'\"":
                nhay = c
            giu.append(c)
            dau_tu = c in _BIEN_GIOI_TU
            i += 1
    if nhay is None:
        _bo_khoang_trang_thoat_cuoi(giu)
    return "".join(giu), nhay, dau_tu, nhay is not None


def _lenh_trong_khoi(van_ban: str, van_thoat: str | None = None) -> list[tuple[int, int, str]]:
    r"""[(số dòng đầu, chỉ số khối ```, lệnh)] — MỘT bộ đọc lệnh cho mọi guard đọc tài liệu (§7): N ở đây, R gọi lại qua
    ``_nguon_chung()``.

    Chỉ dòng TRONG khối mã ```; mỗi khối đọc RIÊNG (hết khối ⇒ lệnh đang nối đóng, không nối xuyên sang khối sau). Đọc như bash
    (``_quet_dong_lenh``): nối ``\``, chú thích đóng lệnh, dòng trống đóng lệnh, ``#`` TRONG nháy là chữ. Phần trong nháy được
    GIỮ (phép so ``"$TAG_BE" = "$TRUOC_BE"``, ``'{{.Id}}'``, lệnh bọc ``ssh prod '…'`` nằm trong nháy). Lệnh trả về đã gộp
    khoảng trắng. Nháy còn mở khi hết khối ⇒ ``AssertionError`` (không biết lệnh kết thúc ở đâu ⇒ guard đang mù, KHÔNG xanh).

    ``van_thoat``: lọc SAU ghép — lệnh đã ghép mà MỘT dòng thô của nó (kể cả chú thích cuối dòng) mang chuỗi này bị bỏ nguyên
    lệnh; dòng chỉ có chú thích không được tính (không thuộc lệnh nào)."""
    ra: list[tuple[int, int, str]] = []
    trong, khoi = False, 0
    dem: list[str] = []
    dau: int | None = None
    nhay: str | None = None
    dau_tu, bo = True, False

    def chot() -> None:
        nonlocal dem, dau, nhay, dau_tu, bo
        lenh = re.sub(r"\s+", " ", "".join(dem)).strip()
        if lenh and not bo:
            ra.append((dau, khoi, lenh))
        dem, dau, nhay, dau_tu, bo = [], None, None, True, False

    def kiem_nhay_dong() -> None:
        assert nhay is None, (
            f"nháy {nhay} mở trong lệnh bắt đầu ở dòng {dau} không đóng trước hết khối mã — bộ đọc lệnh không biết lệnh "
            "kết thúc ở đâu (guard sẽ mù)"
        )

    for so, d in enumerate(van_ban.splitlines(), 1):
        if d.lstrip().startswith("```"):
            kiem_nhay_dong()
            chot()
            khoi += 0 if trong else 1
            trong = not trong
            continue
        if not trong:
            continue
        phan, nhay, dau_tu, noi_tiep = _quet_dong_lenh(d, nhay, dau_tu)
        if dau is None:
            dau = so
        if van_thoat and van_thoat in d and phan.strip():
            bo = True
        dem.append(phan)
        if noi_tiep:
            if nhay is not None:  # xuống dòng nằm TRONG nháy: là một ký tự của chuỗi
                dem.append(" ")
            continue
        chot()
    kiem_nhay_dong()
    chot()
    return ra


def _lenh_ghep_trong_tai_lieu(duong: Path) -> list[tuple[int, str]]:
    r"""Các LỆNH trong khối ``` của tài liệu, đã NỐI dòng `\` — qua bộ đọc CHUNG `_lenh_trong_khoi`.

    Không nối thì mọi guard đọc theo dòng đều né được bằng đúng một lần xuống
    dòng: `--profile production \` + `    up -d` là cùng MỘT lệnh mà phép kiểm
    từng dòng không thấy gì cả. Đã vấp đúng lỗi này (0/3 đột biến bị bắt) nên
    nó thành helper chung thay vì mỗi nơi tự chống một kiểu.

    Đọc như bash (nợ Codex K3 08-12): chú thích và dòng trống ĐÓNG lệnh đang nối, `\` trước chú thích không nối, `#` trong
    nháy là chữ, hai khối ``` liền nhau không nối xuyên. Chú thích cuối dòng bị cắt: `up -d --wait backend  # KHÔNG restart`
    không được tính chữ trong lời nhắc là một tên service.

    Van thoát `_VAN_THOAT` lọc SAU ghép: lệnh có một dòng mang van (kể cả trong chú thích cuối dòng) không bị soi."""
    return [(so, lenh) for so, _, lenh in _lenh_trong_khoi(_doc(duong), van_thoat=_VAN_THOAT)]


_KHOI_MAU = "```bash\n%s\n```\n"
#: (tên, văn bản, [(số dòng đầu, chỉ số khối, lệnh đã gộp khoảng trắng)]). Dòng 1 của mỗi mẫu là hàng rào ```bash ⇒ lệnh đầu ở dòng 2.
#: Mỗi hàng khoá ĐÚNG MỘT luật đọc của `_quet_dong_lenh` / `_lenh_trong_khoi`.
_MAU_DOC_LENH = [
    # chú thích / dòng trống ĐÓNG lệnh đang nối (bản cũ bỏ chúng rồi nối xuyên)
    ("chu-thich-cot-0-chen-giua-noi", _KHOI_MAU % "a b \\\n# ghi chú\nc d", [(2, 1, "a b"), (4, 1, "c d")]),
    ("chu-thich-thut-chen-giua-noi", _KHOI_MAU % "a b \\\n    # ghi chú\n    c d", [(2, 1, "a b"), (4, 1, "c d")]),
    ("chu-thich-cuoi-dong-ket-thuc-bang-gach", _KHOI_MAU % "a b  # ghi chú \\\nc d", [(2, 1, "a b"), (3, 1, "c d")]),
    ("gach-truoc-chu-thich-cuoi-dong-bo-dau-cach-thoat", _KHOI_MAU % "a b \\  # ghi chú\nc d", [(2, 1, "a b"), (3, 1, "c d")]),
    ("dong-trong-dong-lenh-noi", _KHOI_MAU % "a b \\\n\nc d", [(2, 1, "a b"), (4, 1, "c d")]),
    ("hai-khoi-lien-nhau-khong-noi-xuyen", "```bash\na b \\\n```\n```bash\nc d\n```\n", [(2, 1, "a b"), (5, 2, "c d")]),
    ("noi-dong-binh-thuong", _KHOI_MAU % "a b \\\n    c d", [(2, 1, "a b c d")]),
    # nợ Codex K4(1): `#` TRONG nháy là chữ, không phải chú thích
    ("thang-trong-nhay-kep-khong-phai-chu-thich", _KHOI_MAU % 'echo "b1  # x" && docker compose up -d backend',
     [(2, 1, 'echo "b1 # x" && docker compose up -d backend')]),
    ("thang-trong-nhay-don-khong-phai-chu-thich", _KHOI_MAU % "echo 'a  # b' c", [(2, 1, "echo 'a # b' c")]),
    ("nhay-keo-qua-nhieu-dong-giu-thang-va-khong-ngat-lenh", _KHOI_MAU % 'psql -c "\nSELECT 1;\n# khong phai chu thich\n" && x',
     [(2, 1, 'psql -c " SELECT 1; # khong phai chu thich " && x')]),
    # nợ Codex K4(2): `\\` cuối dòng là một dấu `\` đã thoát — bash KHÔNG nối; `\\\` là `\\` rồi `\` ⇒ nối
    ("hai-gach-cuoi-dong-khong-noi", _KHOI_MAU % "a b \\\\\nc d", [(2, 1, "a b \\\\"), (3, 1, "c d")]),
    ("ba-gach-cuoi-dong-van-noi", _KHOI_MAU % "a \\\\\\\n b", [(2, 1, "a \\\\ b")]),
    # `#` chỉ là chú thích ở ĐẦU TỪ
    ("dau-cach-da-thoat-khong-ngat-tu-nen-thang-khong-phai-chu-thich", _KHOI_MAU % "a\\ #b c", [(2, 1, "a\\ #b c")]),
    ("thang-giua-tu-khong-phai-chu-thich", _KHOI_MAU % 'echo a#b ${#X} $# "$@"', [(2, 1, 'echo a#b ${#X} $# "$@"')]),
    ("thang-sau-cham-phay-la-chu-thich", _KHOI_MAU % "a;# x\nb", [(2, 1, "a;"), (3, 1, "b")]),
    ("gach-truoc-thang-la-chu-khong-phai-chu-thich", _KHOI_MAU % "echo \\# x", [(2, 1, "echo \\# x")]),
    ("dau-cach-da-thoat-sau-dau-cach-khong-ngat-tu", _KHOI_MAU % "a \\ #b c", [(2, 1, "a \\ #b c")]),
    # luật nháy lồng nhau: trong nháy KÉP, `\"` là dấu nháy kép đã thoát và `'` là chữ; trong nháy ĐƠN, `"` là chữ
    ("nhay-kep-chua-gach-nhay-kep-khong-dong-nhay", _KHOI_MAU % 'echo "a \\" # b" && x', [(2, 1, 'echo "a \\" # b" && x')]),
    ("nhay-don-trong-nhay-kep-khong-mo-nhay", _KHOI_MAU % 'echo "it\'s # x" y', [(2, 1, 'echo "it\'s # x" y')]),
    ("nhay-kep-trong-nhay-don-khong-mo-nhay", _KHOI_MAU % "echo 'say \"hi # x' y", [(2, 1, "echo 'say \"hi # x' y")]),
]


@pytest.mark.parametrize("ten, van_ban, ky_vong", _MAU_DOC_LENH, ids=[c[0] for c in _MAU_DOC_LENH])
def test_doc_lenh_chung_doc_nhu_bash(ten: str, van_ban: str, ky_vong: list[tuple[int, int, str]]) -> None:
    """Bộ đọc lệnh CHUNG (nợ Codex K3 / K4, 08-12): tám guard N và các guard `up` của R cùng đi qua nó — hàng ở đây khoá
    NGỮ NGHĨA đọc, các guard chỉ khoá việc chúng GỌI nó. Hàng sai nghĩa thì mọi guard đọc tài liệu xanh sai cùng lúc."""
    assert _lenh_trong_khoi(van_ban) == ky_vong, ten


def test_doc_lenh_chung_van_thoat_loc_sau_ghep():
    """Van `CO-Y-LENH-CHET` bỏ NGUYÊN lệnh đã ghép, kể cả khi van nằm ở chú thích cuối dòng hay ở dòng nối tiếp; dòng CHỈ có
    chú thích mang van không thuộc lệnh nào ⇒ không miễn lệnh nào. Lệnh ở dòng 2 và lệnh trải dòng 5–6 được miễn (van), lệnh
    dòng 3 vẫn bị soi."""
    van_ban = _KHOI_MAU % (
        "docker restart nginx  # CO-Y-LENH-CHET\n"
        "docker restart nginx\n"
        "# CO-Y-LENH-CHET\n"
        "docker \\\n"
        "  restart nginx  # CO-Y-LENH-CHET"
    )
    assert _lenh_trong_khoi(van_ban, van_thoat=_VAN_THOAT) == [(3, 1, "docker restart nginx")]
    assert len(_lenh_trong_khoi(van_ban)) == 3, "không đưa van thì không lệnh nào được miễn"


def test_doc_lenh_chung_van_thoat_o_dong_chi_co_chu_thich_khong_mien_lenh_nao():
    """Dòng CHỈ có chú thích mang van đóng lệnh đang nối (`docker restart \\`) nhưng KHÔNG thuộc lệnh ấy ⇒ `docker restart` vẫn
    bị soi. Nếu bộ lọc van nhìn cả dòng chú thích thuần thì một dòng chú thích bất kỳ miễn được lệnh đứng trước nó."""
    van_ban = _KHOI_MAU % "docker restart \\\n# CO-Y-LENH-CHET: chú thích đóng lệnh, không thuộc lệnh nào\nnginx"
    assert _lenh_trong_khoi(van_ban, van_thoat=_VAN_THOAT) == [(2, 1, "docker restart"), (4, 1, "nginx")]


@pytest.mark.parametrize(
    "van_ban",
    ['```bash\necho "abc\ndef\n```\n', "```bash\necho 'abc\n```\n", '```bash\necho "abc\\\n```\n'],
    ids=["nhay-kep-chua-dong", "nhay-don-chua-dong", "nhay-kep-gach-cuoi-chua-dong"],
)
def test_doc_lenh_chung_nhay_chua_dong_het_khoi_thi_do(van_ban: str) -> None:
    """Nháy còn mở khi hết khối ⇒ bộ đọc không biết lệnh kết thúc ở đâu ⇒ ĐỎ (guard mù không được xanh)."""
    with pytest.raises(AssertionError, match="không đóng trước hết khối"):
        _lenh_trong_khoi(van_ban)


def _ly_do_up_cham_nginx(lenh: str) -> str | None:
    """MỘT nguồn (§7) cho câu hỏi "lệnh này có `up` chạm thẳng nginx không" — lý do, hoặc `None`.

    Dùng bởi guard GUIDE / CLAUDE.md (`_up_d_cham_nginx`) VÀ guard RUNBOOK §8.1 của
    `test_rollback_asset_contract.py` (Codex rà nợ `--no-deps` lượt 3 K1, owner 08-12-2026 vá luôn: ca §8.1 từng đọc
    từng dòng thô qua `_bo_nhay` riêng ⇒ né được bằng `up -d \\`↵`nginx`, `up --wait nginx`, `ssh prod '… up -d nginx'`).
    `lenh` là MỘT lệnh đã ghép bởi bộ đọc chung `_lenh_trong_khoi` (nối `\\` đã gộp, phần trong nháy GIỮ nguyên).

    Hai vế, lấy HỢP — không vế nào làm guard yếu đi so với luật cũ:
      * luật cũ: chữ `up -d` ở bất cứ đâu trong lệnh (kể cả compose không viết nguyên văn `docker compose`, vd `$DC up -d`)
        — sau `up -d` bỏ CỜ: không còn gì ⇒ trần; còn chữ `nginx` ⇒ liệt kê nginx. Bỏ CỜ, không bỏ tham số theo sau:
        `--\\S+(\\s+\\S+)?` sẽ nuốt luôn `nginx` trong `up -d --wait nginx` và guard mất đúng thứ nó canh;
      * MỌI cách viết `up` của `docker compose` (`_doi_so_lenh_up`: `--detach`, `--wait`, không cờ, cờ toàn cục đứng
        trước lệnh con) qua `_service_cua_up` với tập {nginx}: không tên service ⇒ MỌI service; tên KHÔNG phải service của
        Compose (biến `"$DV"`, gõ sai, chỗ giữ) ⇒ fail-closed, coi như chạm nginx.
    """
    if re.search(r"\bup -d\b", lenh):
        sau = re.sub(r"--\S+", "", lenh.split("up -d", 1)[1]).strip()
        if not sau:
            return "`up -d` trần"
        if re.search(r"\bnginx\b", sau):
            return "`up -d` liệt kê nginx"
    doi_so = _doi_so_lenh_up(lenh)
    if doi_so is None:
        return None
    if "nginx" in _service_cua_up(doi_so, {"nginx"}, _moi_service_compose()):
        if not _ten_service_trong_up(doi_so):
            return "`up` trần (mọi service, gồm nginx)"
        return "`up` chạm nginx (liệt kê nginx, hoặc tên service không đọc ra được)"
    return None


def _up_d_cham_nginx(duong: Path, chi_production: bool = False) -> list[str]:
    """Các lệnh `up` chạm thẳng nginx (trần, liệt kê nginx, hoặc tên không đọc ra được) — luật ở `_ly_do_up_cham_nginx`."""
    pham = []
    for so, dong in _lenh_ghep_trong_tai_lieu(duong):
        if chi_production and not (
            "--profile production" in dong or ".env.production" in dong
        ):
            continue  # mục DEV cố ý dùng override — áp luật production vào là sai
        ly_do = _ly_do_up_cham_nginx(dong)
        if ly_do:
            pham.append(f"{so}: {ly_do} — {dong.strip()[:80]}")
    return pham


#: (lệnh ĐÃ GHÉP, có chạm nginx không) — khoá hai vế của `_ly_do_up_cham_nginx` (nợ `--no-deps` lượt 3 K1, 08-12-2026).
_MAU_UP_CHAM_NGINX = [
    pytest.param("docker compose -f docker-compose.yml --profile production up -d nginx", True, id="up-d-liet-ke-nginx"),
    pytest.param("docker compose --profile production up -d", True, id="up-d-tran"),
    pytest.param("docker compose -f docker-compose.yml --env-file .env.production up -d --wait nginx", True,
                 id="co-toan-cuc-truoc-up-d-wait-nginx"),
    # vế MỚI (mọi cách viết `up` của `docker compose`) — luật cũ chỉ thấy chữ `up -d`
    pytest.param("docker compose --profile production up --wait nginx", True, id="up-wait-khong-d"),
    pytest.param("docker compose up --detach --no-deps nginx", True, id="up-detach"),
    pytest.param("docker compose --profile production up", True, id="up-tran-khong-co"),
    pytest.param('docker compose up -d --wait "$DV"', True, id="ten-qua-bien-la-moi-service"),
    pytest.param("docker compose up -d --wait ngnix", True, id="ten-go-sai-la-moi-service"),
    # phần trong nháy GIỮ (bộ đọc chung) ⇒ lệnh bọc ssh vẫn bị đọc
    pytest.param("ssh prod 'cd /opt/qlts && docker compose --profile production up -d'", True, id="ssh-boc-up-d-tran"),
    # `…` viết tắt cờ giữa `docker compose` và `up` — `_doi_so_lenh_up` tự bỏ (lượt 3b K1)
    pytest.param("docker compose … up --wait nginx", True, id="ba-cham-truoc-up-wait-nginx"),
    # `…` SAU `up` ở vị trí tên dịch vụ = tên KHÔNG đọc ra được ⇒ chạm MỌI dịch vụ, kể cả nginx (Codex rà 3c: bỏ `…` cả dòng làm
    # yếu đúng luật này — `up -d --wait backend …` từng xanh)
    pytest.param("docker compose up -d --wait backend …", True, id="ba-cham-sau-up-la-ten-khong-doc-duoc"),
    # vế CŨ (chữ `up -d` ở bất cứ đâu) — giữ cho compose không viết nguyên văn `docker compose`
    pytest.param("$DC up -d nginx", True, id="compose-qua-bien-luat-cu"),
    pytest.param("docker compose --profile production up -d --no-deps --no-build --wait backend", False, id="up-backend"),
    pytest.param("docker compose up -d --wait postgres redis backend celery-worker celery-beat frontend", False,
                 id="up-du-ung-dung-khong-nginx"),
    pytest.param("docker compose --profile production build nginx", False, id="build-nginx-khong-phai-up"),
    pytest.param('bash scripts/nginx-apply.sh "$DOMAIN"', False, id="nginx-apply"),
]


@pytest.mark.parametrize("lenh, cham", _MAU_UP_CHAM_NGINX)
def test_ly_do_up_cham_nginx_mau(lenh, cham):
    assert (_ly_do_up_cham_nginx(lenh) is not None) is cham, (lenh, _ly_do_up_cham_nginx(lenh))


def test_doi_so_lenh_up_giu_ba_cham_sau_up():
    """`…` chỉ được bỏ ở đoạn GIỮA `docker compose` và `up`; SAU `up` nó còn nguyên trong đối số (để `_service_cua_up` coi là
    tên không đọc ra được). Ca chỉ kiểm MỘT bất biến: token `…` sau `up` không bị nuốt."""
    assert _doi_so_lenh_up("docker compose -f x.yml … up -d --wait backend …") == ["-d", "--wait", "backend", "…"]


def test_deploy_guide_khong_up_d_TRAN_cham_nginx():
    """`up -d` trần thay thẳng nginx đang phục vụ, bỏ qua cổng candidate."""
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    pham = _up_d_cham_nginx(_GUIDE)
    assert not pham, (
        "nginx phải được áp qua `scripts/nginx-apply.sh`, không qua `up -d`:\n  "
        + "\n  ".join(pham)
    )
    assert "nginx-apply.sh" in _doc(_GUIDE)


def test_preflight_doi_chieu_image_id_chu_khong_chi_ton_tai():
    """Ảnh "có mặt" không chứng minh nó là ảnh CŨ."""
    ma = _ma_lenh(_PREFLIGHT)
    assert "{{.Id}}" in ma, "preflight không đọc image ID thật để đối chiếu"
    assert "config --images" in ma, (
        "preflight phải hỏi model Compose xem ảnh nào SẼ được dùng, không chỉ "
        "kiểm ảnh có tồn tại"
    )
    assert re.search(r"grep\s+-qxF", ma), (
        "so khớp ảnh phải KHỚP CẢ DÒNG (`grep -qxF`): một `grep -E` lỏng sẽ xanh "
        "khi chỉ một trong bốn ảnh khớp"
    )


def test_ca_hoi_quy_e2e_dung_no_deps():
    """Thiếu `--no-deps`, một ca chưa hề chạy vẫn báo lại trạng thái của ca trước.

    `up -d --force-recreate nginx-candidate` mà không `--no-deps` thì tập `up`
    là {postgres, redis, backend, frontend, nginx-candidate} và `--force-recreate`
    đụng tất: `backend` chạy lại `alembic upgrade head` + nạp Casbin, và nếu nó
    không kịp `service_healthy` thì lệnh `up` BỎ DỞ trước khi chạm candidate —
    container của ca trước còn đứng nguyên, và người chạy đọc trạng thái của nó
    rồi đánh dấu ca này PASS.
    """
    # Lớp 1 — nơi lệnh THẬT SỰ chạy.
    ma_apply = _ma_lenh(_APPLY)
    lenh_candidate = re.search(r"[^\n]*up -d[^\n]*nginx-candidate[^\n]*", ma_apply)
    assert lenh_candidate, "nginx-apply.sh không dựng nginx-candidate"
    assert "--no-deps" in lenh_candidate.group(0), (
        f"lệnh dựng candidate thiếu `--no-deps`: {lenh_candidate.group(0).strip()}"
    )

    # Lớp 2 — tài liệu E2E phải gọi ĐÚNG script đó, không chép tay vòng lặp.
    if not _E2E_README.is_file():
        pytest.skip("không có README E2E")
    tho = _doc(_E2E_README)
    assert "nginx-apply.sh" in tho, (
        "README E2E tự chép một vòng `up -d` thay vì gọi scripts/nginx-apply.sh — "
        "bản chép chỉ chứng minh giả định của người viết tài liệu"
    )
    for dong in tho.splitlines():
        if "up -d" in dong and "nginx-candidate" in dong:
            assert "--no-deps" in dong, f"ca hồi quy thiếu `--no-deps`: {dong.strip()}"


def test_readme_e2e_khong_chep_de_env_production():
    """`cp fixture .env.production` phá tệp bí mật không khôi phục được."""
    if not _E2E_README.is_file():
        pytest.skip("không có README E2E")
    pham = [
        d.strip()
        for d in _doc(_E2E_README).splitlines()
        if re.search(r"^\s*cp\s+\S+\s+\.env\.production", d)
    ]
    assert not pham, (
        f"README E2E hướng dẫn ghi đè .env.production: {pham}. Dùng "
        "`QLTS_ENV_FILE` — docker-compose.yml đã khai "
        "`env_file: ${QLTS_ENV_FILE:-.env.production}` chính vì việc này."
    )


# ---------------------------------------------------------------------------
# Đường OFF-HOST của rollback: registry · digest · bản kê ngoài máy
#
# Ba guard dưới đây canh cùng một sự thật: tài sản rollback chỉ có giá trị khi
# nó còn dùng được SAU KHI mất chính máy chủ này. Mọi phép kiểm "có trên máy"
# đều ĐẠT ở T-1d và vô dụng ở T+0.
# ---------------------------------------------------------------------------

_CLAUDE_MD = _GOC / "CLAUDE.md"


def _lenh_5_4() -> str:
    r"""Chỉ DÒNG LỆNH của §5.4, đã nối `\`, đã bỏ chú thích.

    Bỏ chú thích là bắt buộc: khối này giải thích khá dài về `docker push`,
    `# offsite`, `set -e`… nên guard neo vào chuỗi thô sẽ khớp trúng câu văn và
    xanh cả sau khi lệnh thật đã bị gỡ. Đã đúng như vậy hai lần.
    """
    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 5.4")
    j = noi_dung.index("### 5.5", i)
    tho = "\n".join(
        d for d in noi_dung[i:j].splitlines()
        if d.strip() and not d.lstrip().startswith("#")
    )
    return re.sub(r"\\\n\s*", " ", tho)


def test_runbook_push_ref_phai_co_namespace():
    """`docker push qlts-backend:<tag>` KHÔNG đẩy vào kho của dự án.

    Ref không có namespace được Docker phân giải thành
    `docker.io/library/qlts-backend` — không gian tên của ảnh thư viện chính
    thức, ta không sở hữu, nên push bị từ chối. Cả đường off-host của bản nháp
    trước vì thế chưa từng chạy nổi một lần, mà preflight vẫn ĐẠT vì tag cục bộ
    có mặt: đúng hình dạng "cổng xanh cho tài sản không tồn tại".
    """
    lenh = _lenh_5_4()
    assert re.search(r"QLTS_ROLLBACK_REGISTRY:\?", lenh), (
        "§5.4 phải ĐỔ NGAY khi chưa khai registry (`${QLTS_ROLLBACK_REGISTRY:?…}`); "
        "thiếu nó thì `docker push` nhắm vào docker.io/library"
    )
    assert re.search(r'REMOTE="\$\{QLTS_ROLLBACK_REGISTRY\}/qlts-', lenh), (
        "ref đem push phải mang namespace của kho dự án"
    )
    pham = [
        d.strip()[:90]
        for d in lenh.splitlines()
        if re.match(r"\s*docker push\b", d) and "$REMOTE" not in d
    ]
    assert not pham, (
        "còn `docker push` một ref không mang registry của dự án:\n  "
        + "\n  ".join(pham)
    )


def test_runbook_5_4_chay_duoc_o_che_do_local_only():
    """`${QLTS_ROLLBACK_REGISTRY:?…}` ở MỨC KHỐI thì local-only chết ngay tại đó.

    Tài liệu bảo "máy không có registry thì khai QLTS_ROLLBACK_LOCAL_ONLY=1",
    nhưng dòng `:?` lại chạy vô điều kiện — nên người trực phải tự hiểu mà bỏ
    qua một đoạn giữa. Đã đo bằng cách chạy nguyên khối §5.4 của bản trước ở chế
    độ local-only: đổ đúng tại dòng ấy, chưa kịp ghi được gì. Một quy trình cứu
    hộ đòi đọc-hiểu-rồi-chọn-tay là quy trình sẽ sai vào lúc 3 giờ sáng.

    Guard neo vào CẤU TRÚC (`if` … `else` … dòng `:?` … `fi`), không neo vào thụt
    lề: thụt lề không đổi ngữ nghĩa bash nên một guard theo cột sẽ báo đỏ cho
    bản viết đúng và bỏ lọt bản viết sai.
    """
    dong = _lenh_5_4().splitlines()
    vt_if = next(
        (k for k, d in enumerate(dong)
         if re.match(r'\s*if \[ "\$QLTS_ROLLBACK_LOCAL_ONLY" = "1" \]', d)), -1)
    vt_reg = next(
        (k for k, d in enumerate(dong) if "QLTS_ROLLBACK_REGISTRY:?" in d), -1)
    assert vt_if != -1, "§5.4 không rẽ nhánh theo QLTS_ROLLBACK_LOCAL_ONLY"
    assert vt_reg != -1, "§5.4 không còn đòi registry ở nhánh dùng registry"
    assert vt_if < vt_reg, (
        "dòng đòi registry chạy TRƯỚC nhánh local-only — chế độ local-only sẽ "
        "chết tại đó dù tài liệu bảo nó dùng được"
    )
    giua = dong[vt_if:vt_reg]
    assert any(d.strip() == "else" for d in giua), (
        "giữa `if local-only` và dòng đòi registry không có `else` — dòng ấy "
        "không nằm trong nhánh nào cả"
    )
    assert not any(d.strip() == "fi" for d in giua), (
        "nhánh đã đóng bằng `fi` TRƯỚC dòng đòi registry — nó lại về mức khối"
    )


def test_runbook_truyen_co_local_only_xuong_preflight():
    """"Nhớ tự export" không phải một cơ chế.

    §5.4 diễn tập bằng `rollback-preflight.sh` ngay tại T-1d. Nếu lời gọi ấy chỉ
    truyền tag thì ở chế độ local-only preflight vẫn đi hỏi registry và đỏ —
    trong khi khối vừa CỐ Ý không push gì cả.
    """
    dong = [d for d in _lenh_5_4().splitlines() if "rollback-preflight.sh" in d]
    assert dong, "§5.4 không còn diễn tập bằng rollback-preflight.sh"
    thieu = [d.strip()[:90] for d in dong if "QLTS_ROLLBACK_LOCAL_ONLY" not in d]
    assert not thieu, (
        "lời gọi preflight không truyền QLTS_ROLLBACK_LOCAL_ONLY:\n  "
        + "\n  ".join(thieu)
    )


def test_runbook_ghi_digest_cua_DUNG_repo_vua_push():
    """`{{index .RepoDigests 0}}` lấy phần tử ĐẦU, không phải phần tử ĐÚNG.

    Một ảnh từng được push vào nhiều repo mang nhiều RepoDigests; phần tử 0 khi
    ấy có thể là digest của repo KHÁC — preflight sẽ kéo về một ảnh không phải
    ảnh cũ, và mọi phép so ID sau đó đều nói dối theo cùng một hướng.
    """
    lenh = _lenh_5_4()
    assert "{{range .RepoDigests}}" in lenh, (
        "phải duyệt HẾT RepoDigests rồi lọc, không lấy `index … 0`"
    )
    assert re.search(r"grep\s+\"\^\$\{QLTS_ROLLBACK_REGISTRY\}/qlts-", lenh), (
        "phải lọc digest theo đúng repo vừa push"
    )


def test_runbook_upload_ban_ke_HOAN_CHINH():
    """Bản kê đưa ra ngoài phải TỰ ĐỦ, nếu không nó tự làm mình đỏ.

    Bản nháp trước `cp` TRƯỚC rồi mới `printf '# offsite'` vào bản local, nên
    tệp lên S3 thiếu đúng cái dòng mà preflight bắt buộc phải có. Khôi phục bản
    kê từ S3 về một máy trắng rồi chạy preflight = đỏ ngay. Đường cứu hộ hỏng
    đúng vào lúc dùng tới nó.
    """
    lenh = _lenh_5_4()
    dong = lenh.splitlines()
    vt_offsite = next(
        (k for k, d in enumerate(dong)
         if re.search(r'printf[^\n]*# offsite[^\n]*>>\s*"\$MANIFEST"', d)), -1)
    vt_cp = next(
        (k for k, d in enumerate(dong) if re.match(r'\s*cp\s+"\$MANIFEST"', d)), -1)
    assert vt_offsite != -1, "§5.4 không còn GHI dòng '# offsite' vào manifest"
    assert vt_cp != -1, "§5.4 không còn copy manifest ra tệp đem đi offsite"
    assert vt_offsite < vt_cp, (
        "`cp` chạy TRƯỚC khi manifest hoàn chỉnh — bản đưa lên S3 sẽ thiếu dòng "
        "'# offsite' mà chính preflight bắt buộc phải có"
    )
    # Neo vào HÀNH VI (đẩy checksum đi kèm), không vào TÊN CÔNG CỤ: đích offsite
    # nay có thể là S3 hoặc một remote rclone, và guard khoá vào `aws` sẽ đỏ khi
    # đổi provider dù bất biến vẫn được giữ nguyên.
    assert re.search(r"day_offsite[^\n]*\.sha256", lenh), (
        "phải upload checksum đi kèm — không có nó thì bản tải về không kiểm được"
    )
    assert re.search(r"cmp -s[^\n]*offsite-check", lenh), (
        "phải tải NGƯỢC bản kê về và so nội dung: lệnh upload trả 0 không chứng "
        "minh object đọc lại được (quyền, KMS, lifecycle, sai bucket/remote)"
    )


def test_preflight_keo_anh_bang_DIGEST_khong_bang_TAG():
    """Host bị prune + tag registry đã trôi = pull theo tag kéo về ảnh MỚI.

    Script khi ấy dừng vì ID lệch, trong khi ảnh cũ vẫn nằm nguyên ở registry
    dưới digest cũ. Câu "tag trôi thành không liên quan" chỉ đúng khi KHÔNG còn
    chỗ nào hỏi registry bằng tag nữa.
    """
    ma = _ma_lenh(_PREFLIGHT)
    # Neo vào THAM SỐ của `pull`, không vào cả dòng: dòng ấy còn mang thông điệp
    # lỗi có nhắc `$DIGEST`, nên phép kiểm `"$DIGEST" not in d` vẫn xanh sau khi
    # lệnh đã bị đổi sang `pull "$REF"`. Bản nháp đầu đúng như vậy — lỗi này tái
    # phát lần thứ ba trong cùng đợt, và lần nào cũng chỉ ma trận đột biến bắt được.
    pham = []
    for d in ma.splitlines():
        m = re.search(r"\bdocker pull\s+(\S+)", d)
        if m and "$DIGEST" not in m.group(1):
            pham.append(f"{d.strip()[:70]}  ← kéo `{m.group(1)}`")
    assert not pham, (
        "còn `docker pull` theo TAG — phải kéo bằng digest đã ghi:\n  "
        + "\n  ".join(pham)
    )
    assert re.search(r'docker tag "\$DIGEST" "\$REF"', ma), (
        "kéo bằng digest xong phải tự đóng lại tag mà docker-compose.rollback.yml ghim"
    )


def test_preflight_tu_choi_digest_khong_co_namespace():
    """Manifest ghi `qlts-backend@sha256:…` nghĩa là ảnh KHÔNG ở ngoài máy.

    Ref ấy phân giải thành `docker.io/library/qlts-backend`. Nó tồn tại trong
    manifest chỉ khi §5.4 chạy bằng bản cũ — tức đường off-host chưa từng có.
    """
    ma = _ma_lenh(_PREFLIGHT)
    assert 'REPO="${DIGEST%%@*}"' in ma, (
        "preflight không tách phần repo ra khỏi digest thì không kiểm được namespace"
    )
    assert "docker.io/library/*" in ma, (
        "phải từ chối tường minh kho thư viện chính thức"
    )


def test_preflight_chung_minh_ban_ke_offsite_DOC_DUOC():
    """Chuỗi đường dẫn không rỗng không chứng minh gì cả.

    Object có thể chưa bao giờ được upload, đã bị lifecycle dọn, hoặc không đọc
    lại được (thiếu quyền, sai KMS key, sai bucket). Phải TẢI VỀ và so nội dung.
    """
    ma = _ma_lenh(_PREFLIGHT)
    assert re.search(r'_offsite_lay "\$OFFSITE"', ma), (
        "preflight chỉ kiểm chuỗi không rỗng — phải tải object về mới biết nó còn"
    )
    assert "sha256sum" in ma, "phải đối chiếu checksum của bản tải về"
    assert re.search(r'cmp -s "\$TMP_OFFSITE/manifest\.txt" "\$MANIFEST"', ma), (
        "phải chứng minh bản offsite khớp bản local; nếu không thì khôi phục từ "
        "nó rồi chạy chính script này sẽ tự đỏ"
    )


def _service_co_build() -> set[str]:
    dv = _tai_compose(_COMPOSE).get("services", {})
    return {t for t, c in dv.items() if isinstance(c, dict) and c.get("build")}


# Cờ TOÀN CỤC của `docker compose` có nhận giá trị. Chúng đứng TRƯỚC lệnh con,
# nên phải bỏ cả giá trị (`--profile production`) mới tìm ra lệnh con thật.
_CO_COMPOSE_CO_GIA_TRI = frozenset({
    "-f", "--file", "--env-file", "--profile", "-p", "--project-name",
    "--project-directory", "--ansi", "--progress", "--parallel",
})
# Cờ của `up` có nhận giá trị: giá trị ấy KHÔNG phải tên service.
_CO_UP_CO_GIA_TRI = frozenset({
    "-t", "--timeout", "--wait-timeout", "--scale", "--exit-code-from",
    "--attach", "--no-attach", "--pull",
})
# `X=$(docker inspect -f '{{.Image}}' <container>)` — image ID của container
# ĐANG chạy, cùng trường mà `deploy.sh` Step 3b đọc.
_GAN_ANH_CONTAINER = re.compile(
    r"^\s*(?P<bien>[A-Za-z_]\w*)=\$\(\s*docker\s+(?:container\s+)?inspect\s+"
    r"(?:-f|--format)[\s=]+(?P<q>['\"])\{\{\s*\.Image\s*\}\}(?P=q)\s+(?P<dich>[^\s)]+)"
)
# `X=$(docker image inspect -f '{{.Id}}' <tag>)` — image ID mà TAG Compose đang trỏ. `up --no-build`
# tạo container từ TAG này, không từ ảnh của container đang chạy (Codex rà mã L1b lượt 2).
_GAN_ANH_TAG = re.compile(
    r"^\s*(?P<bien>[A-Za-z_]\w*)=\$\(\s*docker\s+image\s+inspect\s+"
    r"(?:-f|--format)[\s=]+(?P<q>['\"])\{\{\s*\.Id\s*\}\}(?P=q)\s+(?P<dich>[^\s)]+)"
)


def _la_tag_compose(dich: str, service: str) -> bool:
    """`dich` có phải đúng tag Compose của `service` không: `qlts-<service>` hoặc `…:latest`.

    Bốn service ứng dụng chỉ khai `build:` ⇒ Compose đặt tên ảnh `<project>-<service>`
    (`docker-compose.rollback.yml` đầu tệp; `deploy.sh` gọi `qlts-<svc>:latest` là tag di động).
    So KHỚP NGUYÊN VẸN, không chứa-chuỗi: `qlts-backend:pre-x` (tag lùi) hay tag của service khác
    không thay được phép so tag mà `up` thật sự dùng.
    """
    return dich in (f"qlts-{service}", f"qlts-{service}:latest")


# `X=$(… marker …)` — đọc dòng của một service trong marker của `deploy.sh`.
_GAN_TU_LENH = re.compile(r"^\s*(?P<bien>[A-Za-z_]\w*)=\$\((?P<than>.*)")
# `"$A" = "$B"` (hoặc `==`). CỐ Ý không nhận `!=`: `[ a != b ] || exit 1` dừng
# khi KHỚP — đảo ngược đúng thứ cổng phải canh.
_SO_BANG_HAI_BIEN = re.compile(
    r'"\$\{?(?P<a>[A-Za-z_]\w*)\}?"\s*==?\s*"\$\{?(?P<b>[A-Za-z_]\w*)\}?"'
)


def _doi_so_lenh_up(dong: str) -> list[str] | None:
    """Đối số SAU lệnh con `up` của lời gọi `docker compose … up` đầu tiên trong dòng.

    `None` nếu dòng không gọi `up`. Nhận MỌI cách viết, không riêng `up -d`:
    `up --detach …`, `up --wait …` (ngầm detach), `up` không cờ, `-d` đứng sau
    cờ khác (`up --no-deps -d …`), cờ toàn cục có giá trị đứng trước lệnh con
    (`-f x --env-file y --profile z up …`). Bản trước chỉ khớp `\\bup -d\\b`:
    viết `up --detach` là ra khỏi tầm nhìn của ca — và đúng điều ấy đã xảy ra
    trong guide (04-12-2026), như một cách né ca thay vì làm cho đúng.

    Token `...` / `…` đứng riêng CHỈ ở đoạn GIỮA `docker compose` và `up` (tài liệu viết tắt cờ toàn cục) được bỏ qua khi
    dò: không bỏ thì bộ dò dừng ở nó và cả lệnh `up` lọt. Bỏ ở ĐÂY (một chỗ, §7) cho mọi nơi gọi — trước đây chỉ R
    `_dich_vu_cua_up` tự bỏ, nên `docker compose … up --wait nginx` lọt ở `_ly_do_up_cham_nginx` (Codex nợ --no-deps lượt
    3b K1, 08-12-2026). KHÔNG bỏ `…` SAU `up`: ở vị trí tên dịch vụ nó là tên KHÔNG đọc ra được ⇒ chạm MỌI dịch vụ
    (`up -d --wait backend …` phải đỏ). Lượt 3c bỏ `…` trên CẢ dòng và làm yếu đúng luật ấy (Codex rà 3c, 08-12-2026).
    """
    for m in re.finditer(r"\bdocker\s+compose\b", dong):
        # Phần sau toán tử shell là lệnh KHÁC (`… ps -q x) || { … }`).
        duoi = re.split(r"\s*(?:;|&&|\|\||\||\))\s*", dong[m.end():], maxsplit=1)[0]
        tu = duoi.split()
        i = 0
        while i < len(tu) and (tu[i].startswith("-") or tu[i] in ("...", "…")):
            i += 2 if tu[i] in _CO_COMPOSE_CO_GIA_TRI else 1
        if i < len(tu) and tu[i] == "up":
            return tu[i + 1:]
    return None


def _ten_service_trong_up(doi_so: list[str]) -> list[str]:
    """Các token ở VỊ TRÍ TÊN service của `up` (đã bỏ cờ và giá trị của cờ; bỏ dấu nháy bọc ngoài)."""
    vi_tri: list[str] = []
    i = 0
    while i < len(doi_so):
        t = doi_so[i]
        if t.startswith("-"):
            i += 2 if t in _CO_UP_CO_GIA_TRI else 1
            continue
        vi_tri.append(t.strip("'\""))  # lệnh bọc trong `ssh prod '…'`: token cuối mang dấu nháy
        i += 1
    return vi_tri


@functools.lru_cache(maxsize=None)
def _moi_service_compose() -> frozenset[str]:
    """MỌI service khai trong `docker-compose.yml` (kể cả service có profile) — MỘT nguồn cho câu hỏi "đây có phải tên
    service không". Có cache: mỗi lệnh trong tài liệu đi qua `_service_cua_up`, đừng đọc lại YAML cho từng lệnh."""
    return frozenset(_tai_compose(_COMPOSE).get("services", {}))


def _service_cua_up(doi_so: list[str], co_build: set[str], moi_service: frozenset[str] | set[str]) -> set[str]:
    """Service trong `co_build` mà `up` sẽ dựng. `up` không tên service = MỌI service.

    Fail-closed (nợ Codex K2 / K4 08-12): token ở vị trí tên mà KHÔNG phải service của Compose (`moi_service`) — biến
    (`"$DV"`, `${DV}`, `$(…)`), chỗ giữ (`{}` của `xargs -I{}`, `<dich-vu>`), hay gõ sai (`bakend`) — là tên KHÔNG đọc ra được ⇒
    coi như `up` chạm MỌI service trong `co_build`, không phải "không chạm gì". Tên tĩnh có thật nhưng ngoài `co_build`
    (`postgres`, `redis`) vẫn không chạm."""
    vi_tri = _ten_service_trong_up(doi_so)
    if not vi_tri or any(t not in moi_service for t in vi_tri):
        return set(co_build)
    return {t for t in vi_tri if t in co_build}


def _thieu_so_anh_quanh_no_build(
    lenh_cung_khoi: list[tuple[int, str]], so_up: int, service: str, doi_tag: bool = True
) -> list[str]:
    """Những phép so ảnh–marker CÒN THIẾU quanh một dòng `up … --no-build <service>`.

    `--no-build` bỏ bước build ⇒ thứ bảo đảm ảnh đúng là phép đo, ở CÙNG khối
    lệnh (đơn vị người trực chép ra chạy):
      * TRƯỚC `up`: image ID của container đang chạy (`docker inspect -f
        '{{.Image}}'` trên container mang tên service) so BẰNG với dòng của
        service ấy trong marker, và lệch thì DỪNG (`_la_lenh_chan`);
      * TRƯỚC `up`: image ID mà TAG Compose của service đang trỏ (`docker image
        inspect -f '{{.Id}}' qlts-<service>[:latest]`) so BẰNG với cùng dòng
        marker, lệch thì DỪNG. `up --no-build` tạo container từ TAG: một lượt
        deploy.sh dừng sau Step 4 build để lại container cũ KHỚP marker trong
        khi tag trỏ ảnh ứng viên chưa qua cổng — so container thôi thì lọt
        (Codex rà mã L1b lượt 2). `doi_tag=False` chỉ cho ngoại lệ hẹp
        `_NGOAI_LE_KHONG_SO_TAG`;
      * SAU `up`: image ID của container VỪA tạo (biến gán SAU `up`, không dùng
        lại số đo cũ) so BẰNG với cùng dòng marker, lệch thì DỪNG.
    """
    bien_marker: set[str] = set()
    anh_truoc: set[str] = set()
    anh_sau: set[str] = set()
    anh_tag: set[str] = set()
    for so, dong in lenh_cung_khoi:
        m = _GAN_ANH_CONTAINER.match(dong)
        if m and service in m.group("dich"):
            (anh_truoc if so < so_up else anh_sau).add(m.group("bien"))
            continue
        m = _GAN_ANH_TAG.match(dong)
        if m and so < so_up and _la_tag_compose(m.group("dich"), service):
            anh_tag.add(m.group("bien"))
            continue
        m = _GAN_TU_LENH.match(dong)
        if (
            m
            and so < so_up
            and "marker" in m.group("than").lower()
            and re.search(r"[\"']" + re.escape(service) + r"[\"']", m.group("than"))
        ):
            bien_marker.add(m.group("bien"))

    def _co_so(truoc_up: bool, bien_anh: set[str]) -> bool:
        for so, dong in lenh_cung_khoi:
            if (so < so_up) != truoc_up or not _la_lenh_chan(dong):
                continue
            for m in _SO_BANG_HAI_BIEN.finditer(dong.split("||", 1)[0]):
                cap = {m.group("a"), m.group("b")}
                if cap & bien_marker and cap & bien_anh and not cap <= bien_marker:
                    return True
        return False

    thieu = []
    if not _co_so(True, anh_truoc):
        thieu.append(
            "TRƯỚC `up`: so image ID container đang chạy với marker, lệch ⇒ dừng"
        )
    if doi_tag and not _co_so(True, anh_tag):
        thieu.append(
            f"TRƯỚC `up`: so image ID của TAG qlts-{service}:latest (`docker image inspect"
            " -f '{{.Id}}'`) với marker, lệch ⇒ dừng"
        )
    if not _co_so(False, anh_sau):
        thieu.append("SAU `up`: so image ID container vừa tạo với marker, lệch ⇒ dừng")
    return thieu


# KHÔNG có ngoại lệ build (lượt L1b, owner Q2 06-12 theo Codex lượt 1): lệnh `up` MFA pha B — trước
# đây xanh nhờ một ngoại lệ nguyên văn — nay dùng `--no-build` + so ảnh–marker TRƯỚC / SAU cho cả ba
# dịch vụ, tức đi qua nhánh `--no-build` của chính guard này. Guard xanh nhờ lệnh đúng, không nhờ ngoại lệ.
#
# Ngoại lệ HẸP cho RIÊNG vế "so TAG trước `up`" (Codex rà mã L1b lượt 2) — (lệnh `up` NGUYÊN VĂN đã gộp
# khoảng trắng, service); mỗi cặp phải gặp ĐÚNG MỘT lần (chết ⇒ dọn; chép lần hai ⇒ đỏ). Chỉ một cặp:
# bước 3 "đường B" của mục 6b — đang CẤM chạy trên production (R152); owner xếp việc thêm phép so tag
# cho nó là NỢ ngoài L1b. Hai vế so container trước / sau vẫn đòi đủ cho chính lệnh ấy.
_NGOAI_LE_KHONG_SO_TAG = frozenset({
    (
        "docker compose -f docker-compose.yml --env-file .env.production --profile production "
        "up -d --no-deps --no-build --wait celery-worker",
        "celery-worker",
    ),
})


def _gop_khoang_trang(dong: str) -> str:
    return re.sub(r"\s+", " ", dong).strip()


def test_deploy_guide_build_du_moi_anh_ma_up_se_dung():
    """Bốn service ứng dụng có ảnh RIÊNG — Compose đặt tên `<project>-<service>`.

    Không service nào khai `image:` chung, nên build mỗi `backend` rồi `up` cả
    ba là chạy worker phiên bản CŨ trên mã backend mới; ở nhánh rollback thì
    ngược lại — worker ở lại bản MỚI trên lược đồ CSDL vừa lùi. Cả hai đều là
    lệch âm thầm: không log, không healthcheck nào bắt được.

    Mọi cách viết `up` đều được soi (`_doi_so_lenh_up`). Hai nhánh:
      * KHÔNG có `--no-build` ⇒ mọi service có `build:` mà `up` dựng phải có
        trong lệnh build gần nhất phía trên (luật gốc);
      * CÓ `--no-build` ⇒ không đòi build (đường B của mục 6b cố ý không build:
        dựng lại cùng mã vẫn có thể ra image ID mới, lệch marker) nhưng ĐÒI phép
        so image ID với marker ngay trước VÀ ngay sau, cùng khối lệnh — đó là
        thứ thay cho bước build, bỏ nó thì `--no-build` chỉ còn là lối né ca.
    """
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    co_build = _service_co_build()
    assert {"backend", "celery-worker", "celery-beat", "frontend"} <= co_build, (
        f"model compose đã đổi (service có build: {sorted(co_build)}) — đếm lại "
        "trước khi tin guard này"
    )
    lenh = _lenh_ghep_trong_tai_lieu(_GUIDE)
    khoi_cua = _chi_so_khoi(_GUIDE)
    pham = []
    ngoai_le_tag_gap: list[tuple[str, str]] = []
    da_build: set[str] = set()
    so_up = 0
    for so, dong in lenh:
        if "docker compose" not in dong or "..." in dong:
            continue
        if " build " in dong:
            da_build = {
                t for t in re.split(r"\s+", dong.split(" build ", 1)[1]) if t in co_build
            }
            continue
        doi_so = _doi_so_lenh_up(dong)
        if doi_so is None:
            continue
        so_up += 1
        can = _service_cua_up(doi_so, co_build, _moi_service_compose())
        if "--no-build" in doi_so:
            cung_khoi = [(s, d) for s, d in lenh if khoi_cua.get(s) == khoi_cua.get(so)]
            for sv in sorted(can):
                cap = (_gop_khoang_trang(dong), sv)
                doi_tag = cap not in _NGOAI_LE_KHONG_SO_TAG
                if not doi_tag:
                    ngoai_le_tag_gap.append(cap)
                for ly_do in _thieu_so_anh_quanh_no_build(cung_khoi, so, sv, doi_tag):
                    pham.append(f"{so}: `up --no-build` dựng {sv} mà thiếu {ly_do}")
            continue
        thieu = can - da_build
        if thieu:
            pham.append(
                f"{so}: `up` dựng {sorted(thieu)} mà lệnh build ngay trước "
                f"đó chỉ có {sorted(da_build) or 'không gì'}"
            )
    assert so_up, "không thấy lệnh `up` nào trong guide — bộ đọc lệnh đã mù"
    assert sorted(ngoai_le_tag_gap) == sorted(_NGOAI_LE_KHONG_SO_TAG), (
        "ngoại lệ 'không so tag' phải gặp ĐÚNG MỘT lần mỗi cặp (chết ⇒ dọn; chép lần hai ⇒ đỏ): "
        f"{ngoai_le_tag_gap}"
    )
    assert not pham, (
        "hướng dẫn deploy tay dựng service bằng ảnh CŨ vì không build nó:\n  "
        + "\n  ".join(pham)
    )


# ---------------------------------------------------------------------------
# `build nginx` phải đứng TRƯỚC `nginx-apply.sh`
# ---------------------------------------------------------------------------
# `scripts/nginx-apply.sh` KHÔNG build. Service nginx ghim tag cố định
# `qlts-nginx:local`, nên `up -d` dùng lại ảnh đã có tag ấy mà không dựng lại.
# Cấu hình thì đi theo IMAGE (`nginx/Dockerfile` COPY `templates/`). Ba vế ấy
# cộng lại cho đúng một kết cục: cây `nginx/` khác ảnh đang chạy ⇒ candidate đo
# ảnh CŨ, `up -d` áp ảnh CŨ, và script in ra "cấu hình mới đã được áp".
#
# Đó là ca fail-OPEN, nên không healthcheck nào bắt. Thứ duy nhất chặn được là
# thứ tự lệnh trong tài liệu vận hành — mà trước guard này không ai canh nó.
#
# CỐ Ý loại `tests-e2e/nginx-packaging/README.md` khỏi phạm vi, cùng lý lẽ với
# `_SCRIPT_PRODUCTION`: nó chạy trên một stack CÔ LẬP (`-p qltsngx`) và phần
# lớn lời gọi `nginx-apply.sh` ở đó CỐ TÌNH nạp một cấu hình hỏng qua override
# `kn*.yml` để chứng minh cổng candidate từ chối. Bắt nó build trước mỗi ca là
# đòi dựng lại ảnh cho một đột biến không nằm trong cây — vừa thừa vừa sai
# nghĩa. Danh sách tường minh thì đọc được và cãi được; một luật áp bừa sẽ bị
# tắt đi hoặc bị lách bằng ngoại lệ rải rác.
_TAI_LIEU_CHAM_PRODUCTION = [
    "Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md",
    "Documents/PRODUCTION_DEPLOY_GUIDE.md",
]


def _chi_so_khoi(duong: Path) -> dict[int, int]:
    """Số hiệu dòng ➜ chỉ số khối ``` chứa nó.

    Cùng luật mở/đóng khối với `_dong_lenh_trong_tai_lieu` (ở đó khối được đếm
    ngầm): chỉ `lstrip().startswith("```")` mới lật trạng thái, nên fence nằm
    trong trích dẫn `> ```bash` KHÔNG tính — đúng như bộ đọc lệnh đang làm.

    Vì sao cần chỉ số khối: một khối ``` là đơn vị người trực CHÉP ra chạy.
    Cho phép `build` ở khối này phủ cho `apply` ở khối khác tức là giả định
    người ta chạy tuần tự cả tài liệu — giả định đó chính là chỗ hở.
    """
    ra: dict[int, int] = {}
    trong_khoi = False
    khoi = 0
    for so, dong in enumerate(_doc(duong).splitlines(), 1):
        if dong.lstrip().startswith("```"):
            if not trong_khoi:
                khoi += 1
            trong_khoi = not trong_khoi
            continue
        if trong_khoi:
            ra[so] = khoi
    return ra


_CHUOI_NHAY = re.compile(r"\"[^\"]*\"|'[^']*'")


def _bo_chuoi(dong: str) -> str:
    """Bỏ phần nằm trong nháy — chỉ giữ lại phần thật sự là LỆNH.

    CLAUDE.md §3 ghi đúng cái bẫy này: biểu thức khớp trúng **dòng thông báo**
    thay vì dòng lệnh. Đã vấp thật ở chính guard này: dòng
    `… || { echo "nginx/ còn tệp UNTRACKED sau git clean — DỪNG"; … }`
    làm `_GIT_VIET_LAI_CAY` tưởng vừa có một `git clean` chạy, nên nó xoá hiệu
    lực của cổng đứng ngay TRÊN nó và guard đỏ ở một tài liệu ĐÚNG.

    Chỉ dùng cho câu hỏi "dòng này CÓ PHẢI lệnh X không". KHÔNG dùng cho các mẫu
    cổng: `git diff --quiet "$PRE_SHA" -- nginx/` mất `"$PRE_SHA"` thì không còn
    phân biệt được với phép so `HEAD` — mà phân biệt ấy chính là hai luồng.
    """
    return _CHUOI_NHAY.sub(" ", dong)


# Lệnh git VIẾT LẠI CÂY LÀM VIỆC. Sau một trong số này, mọi lần build trước đó
# hết giá trị: ảnh `qlts-nginx:local` đang mang cấu hình của cây CŨ.
#
# LUÔN hỏi qua `_bo_chuoi` — xem lý do ở đó.
#
# Đây đúng là hình dạng của Step 5 phần rollback (`git checkout "$PRE_SHA" --
# nginx/` + `git clean -fd nginx/`), và nếu không có vế này thì lần build ở
# Step 1 sẽ "phủ" luôn cho Step 5 — đã đo: đột biến đổi `build nginx` của Step 5
# thành `build backend` KHÔNG bị bắt. `fetch`/`push`/`log`/`status` không đổi
# cây nên cố ý không nằm trong danh sách.
_GIT_VIET_LAI_CAY = re.compile(
    r"\bgit\s+(checkout|switch|clean|pull|reset|restore|stash|apply|merge|rebase|worktree)\b"
)


def _la_build_nginx(dong: str) -> bool:
    """Lệnh `docker compose ... build ... nginx`.

    Đòi `nginx` là MỘT THAM SỐ sau `build`, không phải chữ `nginx` ở bất kỳ đâu
    trong dòng: `... --env-file .env.production build backend` nằm cạnh một
    đường dẫn có chữ nginx vẫn phải bị coi là KHÔNG build nginx.
    """
    if not _co_lenh_compose(dong) or " build " not in dong:
        return False
    sau = re.split(r"\s+", dong.split(" build ", 1)[1].strip())
    return "nginx" in sau


# ---------------------------------------------------------------------------
# scripts/admission-freeze.sh: chạy THẬT trên một máy giả
# ---------------------------------------------------------------------------
_GAT_CAN = _GOC / "scripts" / "admission-freeze.sh"

# `docker`, `curl`, `git`, `flock`, `sync`, `nginx-apply.sh` và `nginx-anh-nen.sh` giả là cùng một tệp này. Script chạy trong môi trường trống, nên
# mọi cài đặt của ca kiểm nằm ở tệp `bien`. Mỗi container là một tệp trong `ct/`: dịch vụ, ảnh, trạng thái, giá trị cần gạt nó đang mang. Lời gọi từ
# ngoài tới lớp đứng giữa trước, rồi tới nginx, nginx không chặn mới tới backend, như trên máy chủ.
_MAY_GIA_CAN_GAT = r"""#!/usr/bin/env bash
. ./bien
ten="${0##*/}"; [ "$ten" != nginx-apply.sh ] || ten="nginx-apply ghim=${QLTS_NGINX_ANH_GHIM-vang}"
khoa=KHONG-GIU-KHOA; [ ! /proc/self/fd/9 -ef khoa ] || khoa=giu-khoa
[ -z "$KHOA_THAT" ] || ! "$KHOA_THAT" -n khoa true || khoa=KHONG-GIU-KHOA
co() { sed -n "s/^$1=//p" "${2:-.env.production}"; }
loc() { awk -v dv="$1" -v tt="$2" '$1 == dv && (tt == "" || $3 == tt) { f = FILENAME; sub("ct/", "", f); print f }' ct/*; }
dang() { awk -v dv="$1" '$1 == dv && $3 == "running" { print $4 }' ct/*; }
thay() { local c; for c in $(loc "$1"); do rm "ct/$c"; done; echo "$*" > "ct/$1-moi"; }
case "$ten" in docker | nginx-a*)
    cat > /dev/null  # `docker compose exec -T` thật đọc hết bàn phím
    IFS= read -rd '' cha < "/proc/$PPID/cmdline"; [[ "$cha" == *timeout* ]] || khoa=KHONG-CO-HAN ;;
esac
echo "$khoa $(co ADMISSION_FROZEN)/$(co NGINX_ADMISSION_FROZEN) $ten $*" >> goi
if [ -n "$TREO" ] && [[ "$ten $* " == *"$TREO"* ]]; then
    [[ "$ten $*" == *" up "* || "$ten" == nginx-a* ]] || { [ -z "$LI" ] || trap '' TERM; exec sleep 60; }
    (trap '' TERM INT; : > chau-da-li; exec sleep 60) &
    until [ -e chau-da-li ]; do sleep 0.1; done  # tín hiệu tới trước lúc ấy thì chưa có gì để dọn, ca kiểm đạt mà không thử gì
    [ -z "$TIN_HIEU" ] || kill "-$TIN_HIEU" "$QLTS_FREEZE_RUN"
    [ "$TIN_HIEU" = HUP ] && sleep 1 || { wait; exit 1; }  # HUP: không ai bảo bước này dừng, nó làm nốt việc của nó ở dưới
fi

backend() {
    [ -n "$(dang backend)" ] || return 1
    [ -z "$BACKEND_DAP" ] || { printf %s "$BACKEND_DAP"; [ "$BACKEND_DAP" != 000 ] || return 7; return 0; }
    if [ "$(dang backend)" = true ] && [[ ($1 != GET || -n $CHAN_CA_DOC) && $2 =~ $MAU_backend ]]; then printf %s503 "$THAN_backend"
    elif [[ $2 == */ ]]; then printf 307
    elif [ "$1" = GET ]; then printf '{"detail":"Not authenticated"}401'
    else printf '{"detail":"CSRF token missing"}403'
    fi
}
tu_ngoai() {
    local dap
    [ -z "$LOP_GIUA" ] || { printf %s "$LOP_GIUA"; [ "$LOP_GIUA" != 000 ] || return 7; return 0; }
    if [ "$(dang nginx)" = true ] && [[ ($1 != GET || -n $CHAN_CA_DOC) && $2 =~ $MAU_nginx ]]; then printf %s503 "$THAN_nginx"
    elif dap=$(backend "$1" "$2"); then printf %s "$dap"
    else printf '<h1>502 Bad Gateway</h1>502'
    fi
}
C="compose -f docker-compose.yml --env-file .env.production --profile production" dich="${!#}"
case "$ten $*" in
    "flock -n 9")
        [ -z "$LUOT_KHAC" ] || { QLTS_FREEZE_RUN="${QLTS_FREEZE_RUN}0" sleep 50 < /dev/null &> /dev/null 9>&- & echo $! > luot-khac; }
        [ -z "$KHOA_THAT" ] || exec "$KHOA_THAT" -n 9; exit "$KHOA_BAN" ;;
    "sync -- .env.production.part") case "$GHI" in do) exit 1 ;; giet) kill -9 "$QLTS_FREEZE_RUN" ;; esac ;;
    "git diff --quiet HEAD -- nginx/ docker-compose.yml") [ -z "$BI_SUA" ] ;;
    "git ls-files --others -- nginx/") printf %s "$NGOAI_GIT" ;;
    "git status --porcelain -- nginx/ docker-compose.yml") ;;
    "docker ps -aq --filter label=com.docker.compose.project=qlts --filter label=com.docker.compose.oneoff=False --filter label=com.docker.compose.service="*)
        loc "${dich##*=}" ;;
    "docker inspect -f {{.Image}} "*) shift 3; for c; do awk '{ print $2 }' "ct/$c" || exit 1; done ;;
    "docker image inspect -f {{.Id}} qlts-backend:latest") [ -n "$TAG" ] && echo "$TAG" ;;
    "docker $C ps -aq --status created backend nginx") loc backend created; loc nginx created ;;
    "docker rm "*) shift; for c; do [[ $(< "ct/$c") != *" running "* ]] && rm "ct/$c" || { echo "không gỡ được container đang chạy" >&2; exit 1; }; done ;;
    "docker $C up -d --no-deps --no-build --wait backend")
        [ -z "$(loc backend created)" ] || { echo "container qlts-backend-1 is not running" >&2; exit 1; }
        tep="${QLTS_ENV_FILE:-.env.production}"; [ -f "$tep" ] || { echo "env file $tep not found" >&2; exit 14; }
        case "$UP" in
            do-chua-thay) echo "lỗi dựng backend" >&2; exit 1 ;;
            khong-doi) exit 0 ;;
            doi-tag) TAG=sha256:nguoi-khac ;;
            giet-*) echo "backend $TAG created $(co ADMISSION_FROZEN)" > ct/backend-nua
                case "$UP" in *-da-dung) sed -i 's/ running / exited /' ct/backend-cu ;; *-da-go) rm ct/backend-cu ;; esac
                kill -9 "$QLTS_FREEZE_RUN"; exit 137 ;;
        esac
        [ "$UP" = chet ] && song=exited || song=running
        thay backend "$TAG" "$song" "$(co ADMISSION_FROZEN "$tep")"
        [ "$UP" != do-da-thay ] ;;
    "nginx-anh-nen.sh chuan-bi") [ -z "$MAT_MANG" ] && : > anh-nen ;;
    "nginx-apply ghim=sha256:nginx truong.test")
        [ -f anh-nen ] || { echo "không có ảnh nền để so" >&2; exit 1; }
        case "$APPLY" in do-chua-thay) echo "candidate bị từ chối" >&2; exit 1 ;; khong-doi) exit 0 ;; esac
        thay nginx sha256:nginx running "${NGINX_ADMISSION_FROZEN-$(co NGINX_ADMISSION_FROZEN)}"
        [ "$APPLY" != do-da-thay ] ;;
    "docker $C exec -T backend curl -s -m 20 -w %{http_code} -X "*" http://localhost:8000/"*)
        backend "${@: -2:1}" "${dich#http://localhost:8000}" || { echo "backend không trả lời" >&2; exit 1; } ;;
    "curl -s -m 20 -w %{http_code} -X "*" https://truong.test/"*) tu_ngoai "${@: -2:1}" "${dich#https://truong.test}" ;;
    *) echo "máy giả không biết lệnh này: $ten $*" >&2; exit 64 ;;
esac
"""
_ENV_CAN_GAT = """# ADMISSION_FROZEN=true là đóng
DOMAIN=truong.test
MAT_KHAU='bi-mat $(exit 1) `exit 1`'
ADMISSION_FROZEN=%s
QUEN_NHAY=hai bi-mat-hai
NGINX_ADMISSION_FROZEN=%s
CUOI=dong-cuoi-khong-xuong-dong"""
_CHIEU = {"on": ("true", "đóng"), "off": ("false", "mở")}
_PHA_NIEM = "QLTS_BUILD_NGINX_CAY_BAN=toi-chap-nhan-anh-khong-khop-commit"


def _dong_bang_that() -> dict[str, str]:
    """Mỗi tầng chặn đường nào và trả thân gì, đọc từ chính nguồn của tầng ấy: `MAU_…` là biểu thức đường dẫn, `THAN_…` là thân 503."""
    nginx = re.search(r"\n    location ~ (\S+) \{\n(?:(?!\n    \}).)*?\n            return 503 '(\{.*\})';", _doc(_TEMPLATE), re.S)
    ma = _doc(_GOC / "Backend_FastAPI" / "app" / "middleware" / "admission_freeze.py")
    duong = re.findall(r'"(/api/[^"]+)"', ma.split("\nFROZEN_PREFIXES: ", 1)[1].split("\n)\n", 1)[0])
    ma_loi = re.search(r'return JSONResponse\(.*?"code": "(\w+)"', ma, re.S)
    # `JSONResponse` viết JSON gọn, không có dấu cách sau `:` và `,`.
    than = json.dumps({"detail": "Admission intake is frozen", "code": ma_loi[1], "frozen_prefix": duong[0]}, separators=(",", ":"))
    return {"MAU_backend": f"^({'|'.join(duong)})(/.*)?$", "THAN_backend": than, "MAU_nginx": nginx[1], "THAN_nginx": nginx[2]}


class _MayCanGat:
    """Kho giả mang bản chép của script với khoá deploy là tệp `khoa`, cùng một máy chủ giả giữ nguyên trạng thái giữa hai lượt chạy. `dang`: giá trị cả
    hai container đang mang; `co`: hai cờ trong `.env.production`, backend trước; `env`: khuôn của tệp ấy."""

    def __init__(self, goc: Path, dang: str, co: str = "", env: str = _ENV_CAN_GAT) -> None:
        self.goc, self.env, self.goi = goc, goc / ".env.production", []
        ma = _doc(_GAT_CAN)
        assert ma.count("/run/lock/qlts-deploy.lock") == 2, "không thay hết được đường dẫn khoá deploy"
        cu = tuple(co.split()) if co else (dang, dang)
        tep = {"khoa": "", "docker-compose.yml": "", ".env.production": env % cu if "%s" in env else env,
               "ct/backend-cu": f"backend sha256:backend running {dang}\n", "ct/nginx-cu": f"nginx sha256:nginx running {dang}\n",
               "scripts/admission-freeze.sh": ma.replace("/run/lock/qlts-deploy.lock", "khoa")}
        tep |= dict.fromkeys(("bin/docker", "bin/curl", "bin/git", "bin/flock", "bin/sync", "scripts/nginx-apply.sh", "scripts/nginx-anh-nen.sh"), _MAY_GIA_CAN_GAT)
        for ten, chu in tep.items():
            (goc / ten).parent.mkdir(exist_ok=True)
            (goc / ten).write_text(chu, encoding="utf-8", newline="\n")
            (goc / ten).chmod(0o640 if ten == ".env.production" else 0o755)
        self.dong_khac = self._dong_khac()

    def dat_han(self, **han: int) -> None:
        """Rút hạn giờ của script, để ca kiểm khỏi phải đợi."""
        tep = self.goc / "scripts" / "admission-freeze.sh"
        ma = tep.read_text(encoding="utf-8")
        for ten, giay in han.items():
            ma, so = re.subn(rf"(?m)^{ten}=\d+", f"{ten}={giay}", ma)
            assert so == 1, f"script có {so} dòng đặt {ten}"
        tep.write_text(ma, encoding="utf-8", newline="\n")

    def _dong_khac(self) -> bytes:
        return re.sub(rb"(?m)^((?:NGINX_)?ADMISSION_FROZEN=).*$", rb"\1", self.env.read_bytes())

    def trang_thai(self) -> dict[str, bytes]:
        """Mọi thứ một lượt "CHƯA đổi gì" không được chạm tới."""
        return {str(p.relative_to(self.goc)): p.read_bytes() for p in (self.env, *sorted((self.goc / "ct").iterdir()))}

    def gat(self, *tham_so: str, cua_so: str = "", noi_in: str = "", **bien: str) -> subprocess.CompletedProcess:
        """Một lượt chạy; `cua_so`: cửa sổ lệnh đã làm gì trước đó, `noi_in`: chuyển hướng gõ sau lệnh. `self.goi`: các lệnh đã chạy, mỗi dòng kèm có
        giữ khoá không và hai cờ lúc ấy."""
        dat = dict.fromkeys(("KHOA_THAT", "BI_SUA", "NGOAI_GIT", "GHI", "UP", "APPLY", "MAT_MANG", "CHAN_CA_DOC", "BACKEND_DAP", "LOP_GIUA",
                             "TREO", "LI", "TIN_HIEU", "LUOT_KHAC"), "")
        dat |= {"KHOA_BAN": "0", "TAG": "sha256:backend", **_dong_bang_that(), **bien}
        (self.goc / "bien").write_text("".join(f"{k}={shlex.quote(v)}\n" for k, v in dat.items()), encoding="utf-8", newline="\n")
        (self.goc / "goi").write_text("", encoding="utf-8")
        # `umask 077`: `cp` không kèm `-p` lúc ấy ra một tệp có quyền khác tệp thật.
        lenh = (f'PATH="$PWD/bin:$PATH"\numask 077\n{cua_so}\nbash scripts/admission-freeze.sh {" ".join(tham_so)} {noi_in}\nrc=$?\n'
                'read -r dan_san; [[ "$dan_san" == lenh-dan-san* ]] || echo "đã nuốt lệnh dán sẵn sau nó" >&2\n'
                '[ /proc/self/fd/9 -ef khoa ] && echo "cửa sổ còn giữ khoá" || echo "cửa sổ không giữ khoá"\nexit "$rc"\n')
        kq = subprocess.run([_BASH, "-c", lenh], cwd=str(self.goc), input="lenh-dan-san\n", capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
        self.goi = (self.goc / "goi").read_text(encoding="utf-8").splitlines()
        assert "máy giả không biết" not in kq.stderr and "đã nuốt lệnh dán sẵn" not in kq.stderr, kq.stderr
        assert "bi-mat" not in kq.stdout + kq.stderr, "đã in một dòng của .env.production ra màn hình"
        assert self._dong_khac() == self.dong_khac, "đã làm đổi dòng khác của .env.production"
        assert os.name != "posix" or self.env.stat().st_mode & 0o777 == 0o640, "đã đổi quyền của .env.production"
        return kq

    def dat(self, kq: subprocess.CompletedProcess, lenh: str) -> None:
        gia_tri, chieu = _CHIEU[lenh]
        ra = kq.stdout.splitlines()
        assert kq.returncode == 0 and ra[-2] == f"ĐẠT: cả backend lẫn nginx đều đang {chieu}", kq.stdout + kq.stderr
        assert len([d for d in ra if ", phải " in d]) == 12, kq.stdout
        assert re.findall(rb"(?m)^(?:NGINX_)?ADMISSION_FROZEN=(.*)$", self.env.read_bytes()) == [gia_tri.encode()] * 2
        assert not (self.goc / ".env.production.part").exists(), "còn để lại một bản sao của .env.production"
        assert {_doc(p).split()[3] for p in (self.goc / "ct").iterdir()} == {gia_tri}, "còn container mang cờ cũ"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("cua_so", [
    pytest.param("", id="cua-so-moi"),
    pytest.param("exec 9>> khoa", id="cua-so-dang-giu-khoa"),
    pytest.param("export ADMISSION_FROZEN=khac NGINX_ADMISSION_FROZEN=khac QLTS_ENV_FILE=khong-co", id="cua-so-con-bien-cu"),
])
@pytest.mark.parametrize("lenh, dang, co", [
    pytest.param("on", "false", "false false", id="dong-bang"),
    pytest.param("off", "true", "true true", id="mo-bang"),
    pytest.param("on", "true", "true true", id="chay-lai-khi-da-dong"),
    pytest.param("on", "false", "true false", id="hai-co-dang-lech"),
])
def test_can_gat_chi_doi_hai_co_khi_da_giu_khoa_roi_do_dat_ca_hai_tang(tmp_path, lenh, dang, co, cua_so):
    """Đổi cờ ngoài khoá đúng lúc một lượt deploy đang chạy thì backend theo cờ mới, còn nginx theo cờ cũ mà lượt ấy đã nạp. Biến còn sót trong cửa sổ
    lệnh cũng làm lệch y như thế, vì nó thắng cả `--env-file`."""
    may = _MayCanGat(tmp_path, dang, co)
    kq = may.gat(lenh, cua_so=cua_so)
    may.dat(kq, lenh)
    assert kq.stdout.splitlines()[-1] == ("cửa sổ còn giữ khoá" if "9>>" in cua_so else "cửa sổ không giữ khoá")
    assert may.goi[0].endswith(" flock -n 9") and all(d.startswith("giu-khoa ") for d in may.goi), (
        "có lệnh chạy ngoài khoá, hay lệnh Docker không có hạn:\n" + "\n".join(may.goi))
    truoc, moi = co.replace(" ", "/"), "/".join([_CHIEU[lenh][0]] * 2)
    doi = 1 + next(i for i, d in enumerate(may.goi) if " sync -- " in d)
    assert [d.split()[1] for d in may.goi] == [truoc] * doi + [moi] * (len(may.goi) - doi), "cờ đổi sai lúc:\n" + "\n".join(may.goi)
    assert not [d for d in may.goi[:doi] if " up " in d or " rm " in d or " nginx-a" in d], "đã đụng tới container trước khi đổi cờ:\n" + "\n".join(may.goi)


@pytest.mark.skipif(shutil.which("flock") is None, reason="cần `flock` thật")
@pytest.mark.parametrize("cua_so", ["", "exec 9>> khoa; flock -n 9"], ids=["cua-so-moi", "cua-so-dang-giu-khoa"])
def test_can_gat_giu_khoa_that_suot_luot(tmp_path, cua_so):
    may = _MayCanGat(tmp_path, "false")
    may.dat(may.gat("on", cua_so=cua_so, KHOA_THAT=shutil.which("flock")), "on")
    assert all(d.startswith("giu-khoa ") for d in may.goi if " flock " not in d), "lượt khác lấy được khoá giữa chừng:\n" + "\n".join(may.goi)


_THIEU_CO_NGINX = _ENV_CAN_GAT.replace("\nNGINX_ADMISSION_FROZEN=%s", "").replace("%s", "false")
_HAI_CO = "phải có đúng MỘT dòng ADMISSION_FROZEN="


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("tham_so, bien, tep, loi", [
    pytest.param(("on",), {"KHOA_BAN": "1"}, {}, "Khoá deploy đang bận", id="khoa-ban"),
    pytest.param(("off",), {"BI_SUA": "1"}, {}, "cây bẩn ở nginx/ hoặc docker-compose.yml", id="nginx-bi-sua"),
    pytest.param(("on",), {"NGOAI_GIT": "nginx/templates/la.template"}, {}, "nginx/ còn tệp ngoài git", id="nginx-co-tep-ngoai-git"),
    pytest.param(("on",), {"TAG": "sha256:ung-vien"}, {}, "KHÔNG phải ảnh backend đang chạy", id="tag-la-anh-ung-vien"),
    pytest.param(("on",), {"TAG": "sha256:ban-moi", "BI_SUA": "1"}, {}, 'theo mục "Đang ở bản cũ" của RUNBOOK §6.1b', id="vua-lui-theo-8-1"),
    pytest.param(("on",), {"TAG": ""}, {}, "không đọc được tag qlts-backend:latest", id="mat-tag"),
    pytest.param(("on",), {}, {"ct/nginx-cu": None}, "không đọc được ảnh của nginx", id="khong-co-container-nginx"),
    pytest.param(("on",), {}, {"ct/nginx-nua": "nginx sha256:khac created false\n"}, "hai container nginx mang hai ảnh khác nhau", id="hai-anh-nginx"),
    pytest.param(("on",), {}, {".env.production": _THIEU_CO_NGINX}, "đúng MỘT dòng NGINX_ADMISSION_FROZEN=", id="thieu-dong-co"),
    pytest.param(("on",), {}, {".env.production": _ENV_CAN_GAT % ("false", "false") + "\nADMISSION_FROZEN=false"}, _HAI_CO, id="thua-dong-co"),
    pytest.param(("on",), {}, {".env.production": _ENV_CAN_GAT % ("false", "false") + "\nexport ADMISSION_FROZEN=false"}, _HAI_CO, id="thua-dong-co-export"),
    pytest.param(("on",), {}, {".env.production": _ENV_CAN_GAT.replace("\nADM", "\nexport ADM") % ("false", "false")}, _HAI_CO, id="chi-co-dong-export"),
    pytest.param(("on",), {}, {".env.production": _ENV_CAN_GAT.replace("DOMAIN=", "TEN_KHAC=") % ("false", "false")}, "thiếu DOMAIN", id="thieu-domain"),
    pytest.param(("on",), {"GHI": "do"}, {}, "không ghi được bản sửa của .env.production", id="het-dia"),
    pytest.param((), {}, {}, "cách dùng:", id="quen-tham-so"),
    pytest.param(("ON",), {}, {}, "cách dùng:", id="go-sai-tham-so"),
    pytest.param(("on", "off"), {}, {}, "cách dùng:", id="thua-tham-so"),
])
def test_can_gat_dung_khi_chua_doi_gi(tmp_path, tham_so, bien, tep, loi):
    may = _MayCanGat(tmp_path, "false")
    for ten, chu in tep.items():
        (tmp_path / ten).write_text(chu, encoding="utf-8", newline="\n") if chu else (tmp_path / ten).unlink()
    may.dong_khac, truoc = may._dong_khac(), may.trang_thai()
    if "KHOA_BAN" in bien:
        (tmp_path / ".env.production.part").write_text("của lượt đang giữ khoá", encoding="utf-8")
    kq = may.gat(*tham_so, **bien)
    assert kq.returncode == 1 and loi in kq.stdout + kq.stderr and "ĐẠT" not in kq.stdout, kq.stdout + kq.stderr
    assert may.trang_thai() == truoc and "CHƯA XONG" not in kq.stderr, "đã nói dừng mà vẫn đổi:\n" + "\n".join(may.goi)
    assert (tmp_path / ".env.production.part").exists() == ("KHOA_BAN" in bien), "để lại bản sao của .env.production, hoặc xoá bản của lượt khác"
    if "KHOA_BAN" in bien:
        assert may.goi == ["giu-khoa false/false flock -n 9"], f"khoá bận mà vẫn làm tiếp: {may.goi}"
    elif "cách dùng" not in loi:
        assert kq.stderr.splitlines()[-1] == "Lượt này CHƯA đổi gì.", kq.stderr


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("pha_niem, bien, qua", [
    pytest.param(_PHA_NIEM, {}, True, id="cay-ban"),
    pytest.param(_PHA_NIEM, {"KHOA_BAN": "1"}, False, id="khoa-ban"),
    pytest.param(_PHA_NIEM, {"TAG": "sha256:ung-vien"}, False, id="tag-la-anh-ung-vien"),
    pytest.param("QLTS_BUILD_NGINX_CAY_BAN=1", {}, False, id="gia-tri-khac"),
])
def test_can_gat_pha_niem_chi_bo_qua_cong_cay_sach(tmp_path, pha_niem, bien, qua):
    may = _MayCanGat(tmp_path, "false")
    truoc = may.trang_thai()
    kq = may.gat("on", cua_so=f"export {pha_niem}", BI_SUA="1", NGOAI_GIT="nginx/la", **bien)
    if qua:
        may.dat(kq, "on")
        assert "BREAK-GLASS" in kq.stdout, kq.stdout
    else:
        assert kq.returncode == 1 and may.trang_thai() == truoc, kq.stdout + kq.stderr


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("lenh, bien, backend, nginx", [
    pytest.param("on", {"UP": "do-chua-thay"}, "mở", "mở", id="backend-do-chua-thay"),
    pytest.param("on", {"UP": "do-da-thay"}, "đóng", "mở", id="backend-do-da-thay"),
    pytest.param("off", {"UP": "do-chua-thay"}, "đóng", "đóng", id="mo-bang-backend-do-chua-thay"),
    pytest.param("off", {"UP": "do-da-thay"}, "mở", "đóng", id="mo-bang-backend-do-da-thay"),
    pytest.param("on", {"MAT_MANG": "1"}, "đóng", "mở", id="khong-keo-duoc-anh-nen"),
    pytest.param("on", {"APPLY": "do-chua-thay"}, "đóng", "mở", id="nginx-tu-choi"),
    pytest.param("on", {"APPLY": "do-da-thay"}, "đóng", "đóng", id="nginx-do-da-thay"),
    pytest.param("off", {"APPLY": "do-chua-thay"}, "mở", "đóng", id="mo-bang-nginx-tu-choi"),
])
def test_can_gat_dut_giua_chung_thi_noi_dang_o_dau_va_chay_lai_la_xong(tmp_path, lenh, bien, backend, nginx):
    """Backend dựng lại hỏng mà vẫn áp nginx thì từ ngoài thấy 503, người trực tưởng cả hai tầng đã đóng."""
    may = _MayCanGat(tmp_path, "true" if lenh == "off" else "false")
    kq = may.gat(lenh, **bien)
    assert kq.returncode == 1 and "ĐẠT" not in kq.stdout and ", phải " not in kq.stdout, kq.stdout + kq.stderr
    assert bool([d for d in may.goi if " nginx-a" in d]) == ("UP" not in bien), may.goi
    assert f"CHƯA XONG: hai cờ trong .env.production đang là {_CHIEU[lenh][0]}.\n" in kq.stderr, kq.stderr
    cau = kq.stderr.splitlines()[-1]
    assert f": backend {backend}, nginx {nginx}. " in cau and cau.endswith(f": bash scripts/admission-freeze.sh {lenh}"), kq.stderr
    may.dat(may.gat(lenh), lenh)


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("lenh", ["on", "off"])
def test_can_gat_tag_anh_bi_doi_ngay_truoc_luc_dung_lai_thi_khong_bao_dat(tmp_path, lenh):
    """Phép so tag đứng trước lệnh dựng. Ai đổi tag vào giữa hai lệnh ấy thì backend lên bằng ảnh chưa ai duyệt, mà cả sáu đầu dò vẫn đạt."""
    may = _MayCanGat(tmp_path, "true" if lenh == "off" else "false")
    kq = may.gat(lenh, UP="doi-tag")
    assert kq.returncode == 1 and "ĐẠT" not in kq.stdout and "KHÔNG mang ảnh lúc đầu lượt" in kq.stderr, kq.stdout + kq.stderr
    assert not [d for d in may.goi if " nginx-a" in d], may.goi
    may.dat(may.gat(lenh, TAG="sha256:nguoi-khac"), lenh)


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("bien", [{"GHI": "giet"}, {"UP": "giet-cu-con-chay"}, {"UP": "giet-cu-da-dung"}, {"UP": "giet-cu-da-go"}],
                         ids=["dang-ghi-tep-env", "backend-cu-con-chay", "backend-cu-da-dung", "backend-cu-da-go"])
@pytest.mark.parametrize("lenh", ["on", "off"])
def test_can_gat_bi_giet_giua_chung_thi_chay_lai_van_xong(tmp_path, lenh, bien):
    """Máy khởi động lại, hay cửa sổ bị đóng: không câu nào kịp in ra. `up` bị giết để lại một container tạo mà chưa chạy, Compose 5.8.1 giữ nó rồi báo đỏ
    mãi."""
    may = _MayCanGat(tmp_path, "true" if lenh == "off" else "false")
    kq = may.gat(lenh, **bien)
    assert kq.returncode not in (0, 1) and "ĐẠT" not in kq.stdout and not kq.stderr.count("CHƯA"), "tiền đề: lượt đầu bị giết\n" + kq.stdout + kq.stderr
    may.dat(may.gat(lenh), lenh)


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("bien, noi, cau_cuoi", [
    pytest.param({"TREO": "docker ps -aq --filter"}, "không đọc được ảnh của nginx", "Lượt này CHƯA đổi gì.", id="hoi-container"),
    pytest.param({"TREO": "docker image inspect"}, "không đọc được tag qlts-backend:latest", "Lượt này CHƯA đổi gì.", id="hoi-tag"),
    pytest.param({"TREO": "docker image inspect", "LI": "1"}, "không đọc được tag qlts-backend:latest", "Lượt này CHƯA đổi gì.", id="li-voi-term"),
    pytest.param({"TREO": " ps -aq --status created"}, "không hỏi được Docker có container nào tạo dở", ": backend mở, nginx mở. ",
                 id="hoi-container-tao-do"),
    pytest.param({"TREO": " exec -T backend", "APPLY": "do-chua-thay"}, "nginx không áp được cần gạt",
                 ": backend không rõ (không trả lời), nginx không rõ (HTTP 503). ", id="hoi-backend"),
])
def test_can_gat_docker_khong_tra_loi_thi_tu_dung_va_noi_dang_o_dau(tmp_path, bien, noi, cau_cuoi):
    """Docker treo mà script đứng im theo nó thì khoá không nhả, chạy lại cũng đứng im, đúng lúc cần đóng gấp."""
    may = _MayCanGat(tmp_path, "false")
    may.dat_han(DOCKER_LIMIT=2)
    truoc = may.trang_thai()
    kq = may.gat("on", **bien)
    cuoi = kq.stderr.splitlines()[-1]
    assert kq.returncode == 1 and noi in kq.stderr and cau_cuoi in cuoi, kq.stdout + kq.stderr
    if "CHƯA đổi gì" in cau_cuoi:
        assert may.trang_thai() == truoc and "systemctl status docker" in kq.stderr, kq.stderr
    may.dat(may.gat("on"), "on")


@pytest.mark.skipif(shutil.which("flock") is None, reason="cần `flock` thật")
@pytest.mark.parametrize("treo, backend", [(" up -d ", "mở"), ("nginx-apply ", "đóng")], ids=["dung-lai-backend", "ap-nginx"])
@pytest.mark.parametrize("tin_hieu, ma, cau", [
    pytest.param("", 1, "Quá 3 giây mà chưa xong, đã dừng: ", id="het-han"),
    pytest.param("INT", 130, "Đang dừng bước đang chạy", id="ctrl-c"),
    pytest.param("TERM", 130, "Đang dừng bước đang chạy", id="lenh-kill"),
])
def test_can_gat_buoc_bi_treo_thi_dung_han_no_nha_khoa_roi_chay_lai_la_xong(tmp_path, tin_hieu, ma, cau, treo, backend):
    """Bước treo ở đây có một tiến trình cháu lì với TERM và còn giữ khoá, như Compose 5.3.1 bị ngắt lúc đang vẽ tiến độ."""
    may, flock = _MayCanGat(tmp_path, "false"), shutil.which("flock")
    may.dat_han(STEP_LIMIT=500 if tin_hieu else 3, STEP_GRACE=3)
    kq = may.gat("on", TREO=treo, KHOA_THAT=flock, TIN_HIEU=tin_hieu)
    assert subprocess.run([flock, "-n", str(tmp_path / "khoa"), "true"]).returncode == 0, "script đã thoát mà bước của nó còn giữ khoá"
    assert kq.returncode == ma and "ĐẠT" not in kq.stdout and cau in kq.stderr, kq.stdout + kq.stderr
    assert f": backend {backend}, nginx mở. " in kq.stderr.splitlines()[-1], kq.stderr
    may.dat(may.gat("on", KHOA_THAT=flock), "on")


@pytest.mark.skipif(shutil.which("flock") is None, reason="cần `flock` thật")
def test_can_gat_ctrl_c_giet_ca_tee_thi_van_dung_han_buoc_dang_chay(tmp_path):
    """Gạt cần có `| tee` ở sau: Ctrl-C giết cả `tee`, nên câu báo đầu tiên của script không còn ai đọc. Chết ở đúng câu ấy là bỏ lại bước đang chạy."""
    may, flock = _MayCanGat(tmp_path, "false"), shutil.which("flock")
    may.dat_han(STEP_LIMIT=500, STEP_GRACE=3)
    kq = may.gat("on", noi_in="> >(true) 2>&1", TREO=" up -d ", KHOA_THAT=flock, TIN_HIEU="INT")
    assert subprocess.run([flock, "-n", str(tmp_path / "khoa"), "true"]).returncode == 0, "script đã thoát mà bước của nó còn giữ khoá"
    assert kq.returncode == 130, kq.returncode
    may.dat(may.gat("on", KHOA_THAT=flock), "on")


@pytest.mark.skipif(shutil.which("flock") is None, reason="cần `flock` thật")
@pytest.mark.parametrize("treo, nginx", [(" up -d ", "mở"), ("nginx-apply ", "đóng")], ids=["dung-lai-backend", "ap-nginx"])
def test_can_gat_rot_mang_thi_lam_not_buoc_dang_chay_roi_nha_khoa(tmp_path, treo, nginx):
    """Rớt mạng thì không còn ai ngồi đó để chạy lại ngay: ngắt giữa lúc thay container là backend nằm im tới lúc có người vào. Bước ấy phải chạy xong,
    còn tiến trình cháu lì với TERM mà nó bỏ sót thì không được ở lại giữ khoá."""
    may, flock = _MayCanGat(tmp_path, "false"), shutil.which("flock")
    kq = may.gat("on", TREO=treo, KHOA_THAT=flock, TIN_HIEU="HUP")
    assert subprocess.run([flock, "-n", str(tmp_path / "khoa"), "true"]).returncode == 0, "script đã thoát mà bước của nó còn giữ khoá"
    assert kq.returncode == 129 and f": backend đóng, nginx {nginx}. " in kq.stderr.splitlines()[-1], f"bước đang chạy bị ngắt ngang:\n{kq.stdout}{kq.stderr}"
    may.dat(may.gat("on", KHOA_THAT=flock), "on")


@_bo_qua_neu_khong_chay_duoc_bash
def test_can_gat_khong_giet_tien_trinh_cua_luot_khac(tmp_path):
    """Mỗi bước xong là dọn mọi tiến trình mang số của lượt này. Số ấy nằm gọn trong số của một lượt khác (123 và 1230) thì cũng không được khớp."""
    may = _MayCanGat(tmp_path, "false")
    may.dat(may.gat("on", LUOT_KHAC="1"), "on")
    assert subprocess.run([_BASH, "-c", 'kill "$(< luot-khac)"'], cwd=str(tmp_path)).returncode == 0, "đã giết tiến trình của một lượt khác"


_HTTP_KHONG_RO = "nginx: POST /api/admissions -> không rõ (HTTP %s), phải mở"


@_bo_qua_neu_khong_chay_duoc_bash
@pytest.mark.parametrize("lenh, bien, dong_sai", [
    pytest.param("on", {"UP": "khong-doi"}, {"backend: POST /api/admissions -> mở, phải đóng"}, id="chi-nginx-dong"),
    pytest.param("on", {"APPLY": "khong-doi"}, {"nginx: POST /api/admissions -> mở, phải đóng"}, id="chi-backend-dong"),
    pytest.param("off", {"UP": "khong-doi"}, {"backend: POST /api/admissions -> đóng, phải mở"}, id="mo-bang-backend-con-dong"),
    pytest.param("off", {"APPLY": "khong-doi"}, {"nginx: POST /api/admissions -> đóng, phải mở"}, id="mo-bang-nginx-con-dong"),
    pytest.param("on", {"MAU_backend": "^/api/admissions"},
                 {"backend: POST /api/v2/admissions/1/choices -> mở, phải đóng", "backend: POST /api/v2/admin/rounds/1/extend -> mở, phải đóng"},
                 id="backend-chi-dong-v1"),
    pytest.param("on", {"MAU_nginx": "^/api/(v2/)?admissions"}, {"nginx: POST /api/v2/admin/rounds/1/extend -> mở, phải đóng"},
                 id="nginx-sot-mot-tien-to"),
    pytest.param("on", {"MAU_nginx": "^/api/"},
                 {"nginx: POST /api/v2/admin/casbin/reload -> đóng, phải mở", "nginx: POST /api/payments -> đóng, phải mở"}, id="nginx-dong-qua-tay"),
    pytest.param("on", {"CHAN_CA_DOC": "1"},
                 {"backend: GET /api/admissions -> đóng, phải mở", "nginx: GET /api/admissions -> đóng, phải mở"}, id="chan-ca-doc"),
    pytest.param("on", {"UP": "chet"}, {"backend: POST /api/admissions -> không rõ (không trả lời), phải đóng",
                                        "nginx: GET /api/admissions -> không rõ (HTTP 502), phải mở"}, id="backend-chet"),
    pytest.param("off", {"UP": "chet"}, {"backend: POST /api/admissions -> không rõ (không trả lời), phải mở", _HTTP_KHONG_RO % 502},
                 id="mo-bang-backend-chet"),
    pytest.param("off", {"LOP_GIUA": "<h1>503 Service Temporarily Unavailable</h1>503"}, {_HTTP_KHONG_RO % 503}, id="503-khong-phai-cua-can-gat"),
    pytest.param("off", {"LOP_GIUA": "<h1>301 Moved Permanently</h1>301"}, {_HTTP_KHONG_RO % 301}, id="lop-giua-chuyen-huong"),
    pytest.param("off", {"LOP_GIUA": "<h1>403 Forbidden</h1>403"}, {_HTTP_KHONG_RO % 403}, id="lop-giua-chan"),
    pytest.param("off", {"LOP_GIUA": '{"detail":"Blocked"}403'}, {_HTTP_KHONG_RO % 403}, id="lop-giua-tra-cung-ma-voi-backend"),
    pytest.param("on", {"BACKEND_DAP": '{"detail":"Redis is unavailable"}503'},
                 {"backend: POST /api/admissions -> không rõ (HTTP 503), phải đóng", "nginx: GET /api/admissions -> không rõ (HTTP 503), phải mở"},
                 id="backend-503-vi-ly-do-khac"),
    pytest.param("off", {"LOP_GIUA": "000", "BACKEND_DAP": "000"},
                 {"backend: POST /api/admissions -> không rõ (HTTP 000), phải mở", _HTTP_KHONG_RO % "000"}, id="ca-hai-khong-noi-duoc"),
])
def test_can_gat_mot_tang_khong_dung_thi_khong_bao_dat(tmp_path, lenh, bien, dong_sai):
    """Hai tầng cùng trả 503 nên một tầng đóng che được tầng kia, còn mã 3xx, 4xx thì một lớp đứng giữa cũng trả được. Mọi lệnh áp ở đây đều trả 0: chỉ
    phép đo mới thấy tầng nào sai."""
    kq = _MayCanGat(tmp_path, "true" if lenh == "off" else "false").gat(lenh, **bien)
    ra = kq.stdout.splitlines()
    assert kq.returncode == 1 and "ĐẠT" not in kq.stdout and "DỪNG: có dòng khác với điều phải có" in kq.stderr, kq.stdout + kq.stderr
    assert dong_sai <= set(ra), f"không chỉ ra đúng tầng sai: {dong_sai - set(ra)}\n{kq.stdout}"
    sai = {d for d in ra if (m := re.fullmatch(r"(?:backend|nginx): .* -> (.*), phải (.*)", d)) and m[1] != m[2]}
    assert {d.split(":")[0] for d in sai} == {d.split(":")[0] for d in dong_sai}, f"báo sai cả tầng đang đúng:\n{kq.stdout}"


def test_than_loi_cua_backend_khong_doi_theo_lan_goi():
    """Cần gạt chỉ nói nginx `mở` khi từ ngoài nhận về đúng từng byte lời đáp của backend. Thêm mã lượt gọi hay giờ vào thân lỗi thì hai lần gọi không bao giờ
    trùng nhau, và cần gạt không bao giờ báo xong."""
    def cac_than(nut: ast.AST) -> list[ast.Dict]:
        return [k.value for n in ast.walk(nut) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "JSONResponse"
                for k in n.keywords if k.arg == "content"]

    csrf, xu_ly = (ast.parse(_doc(_GOC / "Backend_FastAPI" / "app" / "middleware" / ten)) for ten in ("csrf.py", "exception_handlers.py"))
    # Chưa đăng nhập thì mọi POST của script dừng ở lớp chống giả mạo yêu cầu, còn GET thì nhận 401 dựng từ HTTPException.
    assert len(cac_than(csrf)) == 5 and all(isinstance(v, ast.Constant) for c in cac_than(csrf) for v in c.values), "thân lỗi của csrf.py phải là hằng"
    ham = next(n for n in ast.walk(xu_ly) if isinstance(n, ast.AsyncFunctionDef) and n.name == "http_exception_handler")
    assert [[k.value for k in c.keys] for c in cac_than(ham)] == [["detail", "error_code"]], "thân của HTTPException có thêm trường"


def _dong_lay_khoa(van_ban: str) -> list[str]:
    return [d.strip() for d in van_ban.splitlines() if "exec 9>>/run/lock/qlts-deploy.lock" in d]


def test_so_van_hanh_gat_can_bang_dung_mot_lenh():
    """Khối lệnh dài chép vào cửa sổ là chỗ lỗi cứ mọc lại: biến chỉ sống trong cửa sổ ấy, và tệp cờ bị sửa tay ngoài khoá."""
    so = _doc(_RUNBOOK)
    muc = {ten: so.split(f"\n### {ten}. ", 1)[1].split("\n### ", 1)[0] for ten in ("6.1", "6.1b", "7.2")}
    lenh = {ten: [d for _, _, d in _lenh_trong_khoi(chu) if "admission-freeze.sh" in d] for ten, chu in muc.items()}
    ghi_chu = {d.split(" #")[0].strip() for d in lenh["6.1b"]}
    assert ghi_chu == {"bash scripts/admission-freeze.sh on", "bash scripts/admission-freeze.sh off"}, lenh["6.1b"]
    for gio, chieu, ket in (("T+0:15", "on", "đóng"), ("T+4:45", "off", "mở")):
        buoc = muc["7.2"].split(f"\n{gio} ", 1)[1].split("\nT+", 1)[0]
        assert f"\n           bash scripts/admission-freeze.sh {chieu}\n" in buoc and f'"ĐẠT: cả backend lẫn nginx đều đang {ket}"' in buoc, buoc
        assert "docker" not in buoc and "nginx-apply" not in buoc, f"{gio}: còn chép khối lệnh cũ\n{buoc}"
    for ten, chu in muc.items():
        assert not re.search(r"ADMISSION_FROZEN=(true|false)", chu), f"§{ten} còn bảo sửa tay cờ đóng băng"
    o_7_2, cua_script = _dong_lay_khoa(muc["7.2"]), _dong_lay_khoa(_doc(_GAT_CAN))
    assert len(o_7_2) == len(cua_script) == 1, f"T+3:15 và script, mỗi nơi lấy khoá đúng một lần: {o_7_2} {cua_script}"
    khac = set(_dong_lay_khoa(so)) - set(cua_script)
    assert not khac, f"mọi nơi trong sổ phải lấy khoá bằng đúng dòng của script: {khac}"


def test_so_van_hanh_chi_sua_tep_env_sau_khi_da_giu_khoa():
    """Một lượt deploy đang chạy đã nạp tệp ấy cho nginx từ trước, còn backend nó dựng thì đọc tệp vừa sửa: hai tầng lên với hai giá
    trị khác nhau."""
    so = _doc(_RUNBOOK)
    xoay_khoa = so.split("\n**Xoay khoá**", 1)[1].split("\n**Hậu kiểm**", 1)[0]
    dung_lai = so.split("\nT+3:15 ", 1)[1].split("\nT+", 1)[0]
    for muc, sua in ((xoay_khoa, "mv .env.production.tmp .env.production"), (dung_lai, "RUN_CASBIN_LOAD_ON_STARTUP=true")):
        assert len(_dong_lay_khoa(muc)) == 1 and muc.index("exec 9>>") < muc.index(sua), muc


def test_muc_6_1b_nhac_dung_loi_script_in_ra():
    """Câu trong sổ khác câu script in ra thì người trực dò không thấy, đúng lúc cần nhất."""
    muc = _doc(_RUNBOOK).split("\n### 6.1b. ", 1)[1].split("\n**Vì sao các lệnh quen thuộc", 1)[0]
    cau = re.findall(r"`([^`]+)`", muc.split("**Đọc kết quả:**", 1)[1])
    may = _doc(_GAT_CAN).replace("$WANT", "đóng") + _doc(_GOC / "scripts" / "nginx-apply.sh")
    ngoai = {"build nginx", "deploy.sh", "nginx/", "export", "docker image rm <tag>", "qlts-nginx:truoc-ghim-<giờ>", "to-new", "to-old", _PHA_NIEM,
             "fuser -v /run/lock/qlts-deploy.lock"}
    assert ngoai <= set(cau) and "qlts-nginx:truoc-ghim-" in may, cau
    la = {c for c in set(cau) - ngoai if c not in may}
    assert not la, f"sổ nhắc những câu không script nào in ra: {la}"
    chi_sang = re.search(r'theo mục \\"(.+?)\\" của RUNBOOK §6.1b', may)
    assert chi_sang and f"\n**{chi_sang[1]}** " in muc, "script chỉ sang một mục không có trong sổ"
    han = {ten: int(giay) for ten, giay in re.findall(r"(?m)^(\w+_(?:LIMIT|GRACE))=(\d+)", _doc(_GAT_CAN))}
    # Một lượt đo hỏi Docker một câu (thêm 5 giây từ TERM tới KILL), rồi hỏi từ ngoài một câu tối đa 20 giây.
    do = int(re.search(r"Đang đo từng tầng, tối đa (\d+) giây", may)[1])
    assert do >= han["DOCKER_LIMIT"] + 5 + 20
    # Rớt mạng thì khoá chỉ nhả sau khi bước đang chạy tới hạn của nó, bị giết hẳn, rồi đo thêm một lượt: sổ làm tròn lên.
    rot_mang = -(-(han["STEP_LIMIT"] + han["STEP_GRACE"] + do) // 60)
    phut = [han["DOCKER_LIMIT"] // 60, han["STEP_LIMIT"] // 60, rot_mang, rot_mang]
    assert [int(so) for so in re.findall(r"(\d+) phút", muc)] == phut, "số phút trong sổ khác hạn của script"
    assert len(set(cau) - ngoai) >= 6, cau


def test_moi_loi_goi_nginx_apply_deu_co_build_nginx_dung_truoc():
    """Bỏ `build nginx` = áp ảnh CŨ mà vẫn báo ĐẠT.

    Một lần build được coi là còn hiệu lực cho tới khi gặp MỘT trong hai mốc:
      * hết khối ``` — khối là đơn vị người trực chép ra chạy, nên cho build ở
        khối này phủ cho apply ở khối khác là giả định người ta chạy tuần tự cả
        tài liệu, mà đó chính là chỗ hở;
      * một lệnh git viết lại cây làm việc (`_GIT_VIET_LAI_CAY`) — sau nó, ảnh
        đang có mang cấu hình của cây CŨ.

    Trong phần rollback, hai lời gọi ở Step 5b và Step 7 được lần build ở Step 5
    phủ. Ca này chỉ đọc chữ, không biết người trực có nhảy thẳng vào hai bước ấy
    từ một cửa sổ mới hay không: `test_doi_ban_8_1_*` chạy thật chúng để canh.
    """
    assert set(_TAI_LIEU_CHAM_PRODUCTION) <= set(_TAI_LIEU_VAN_HANH), (
        "_TAI_LIEU_CHAM_PRODUCTION đã trôi khỏi _TAI_LIEU_VAN_HANH — một tên bị "
        "đổi/xoá ở một danh sách mà không ở danh sách kia"
    )
    pham = []
    da_soi = 0
    for ten in _TAI_LIEU_CHAM_PRODUCTION:
        d = _GOC / ten
        if not d.is_file():
            continue
        if "scripts/nginx-apply.sh" not in _doc(d):
            continue
        khoi_cua = _chi_so_khoi(d)
        da_build: set[int] = set()
        thay_apply = 0
        for so, dong in _lenh_ghep_trong_tai_lieu(d):
            khoi = khoi_cua.get(so)
            if _GIT_VIET_LAI_CAY.search(_bo_chuoi(dong)):
                da_build.clear()
            if _la_build_nginx(dong):
                da_build.add(khoi)
            if "scripts/nginx-apply.sh" not in dong:
                continue
            thay_apply += 1
            if khoi not in da_build:
                pham.append(
                    f"{ten}:{so}: `nginx-apply.sh` chạy mà chưa có "
                    f"`docker compose ... build nginx` nào còn hiệu lực đứng "
                    f"trước (cùng khối ```, sau mốc git gần nhất) — "
                    f"{dong.strip()[:70]}"
                )
        # §11: cổng phải NHÌN THẤY thứ nó canh. Văn bản có lời gọi mà bộ đọc
        # lệnh không thấy dòng nào nghĩa là lệnh đã rơi ra ngoài khối ```, hoặc
        # bị ngắt dòng kiểu mà bộ nối không hiểu — guard xanh vô nghĩa.
        assert thay_apply, (
            f"{ten}: văn bản có `scripts/nginx-apply.sh` mà bộ đọc lệnh không "
            "thấy lời gọi nào — guard đang canh hụt, không phải tài liệu đã sạch"
        )
        da_soi += 1
    assert da_soi == len(_TAI_LIEU_CHAM_PRODUCTION), (
        f"chỉ soi được {da_soi}/{len(_TAI_LIEU_CHAM_PRODUCTION)} tài liệu chạm "
        "production — một tên trong _TAI_LIEU_CHAM_PRODUCTION đã bị đổi/xoá, "
        "hoặc lời gọi `nginx-apply.sh` đã biến mất khỏi tệp; guard đang canh hụt"
    )
    assert not pham, (
        "lời gọi `nginx-apply.sh` không có `build nginx` đứng trước: apply sẽ "
        "dựng candidate từ ảnh CŨ, đo ảnh CŨ, áp ảnh CŨ và báo ĐẠT:\n  "
        + "\n  ".join(pham)
    )


# ---------------------------------------------------------------------------
# RUNBOOK §8.5: chạy THẬT scripts/rollback-keep-data.sh trên một máy chủ giả
# ---------------------------------------------------------------------------
# Ba câu hỏi: script báo `HOÀN TẤT` thì máy có ở TRỌN một bản không, dừng dở ở đâu thì chạy lại có về được không, và kho có còn
# nguyên từng byte không. Kho git là thật (hai commit); docker, curl và bốn script con là bản giả, giữ trạng thái máy trong tệp.
# `flock` là bản giả, trừ các ca về khoá. Kết luận đọc từ trạng thái ấy, không từ dòng chữ script in ra.
_NAM_DICH_VU = ("backend", "celery-beat", "celery-worker", "frontend", "nginx")
_HAI_CSDL = ("postgres", "redis")
# Đường dẫn máy chủ mà script ghi cứng ⇒ chỗ thay trong thư mục tạm.
_DUONG_MAY_CHU = {"/opt/qlts-ops/rollback": "ops", "/run/lock/qlts-deploy.lock": "khoa"}
# Mã ảnh ⇒ tên đọc được. `cu`, `moi` là hai bản, `sau` là bản mà HEAD đã sang; `dung-lai` là CHÍNH bản mới được dựng thêm lần nữa: cùng
# nội dung, khác mã; `script-dung` là ảnh do script tự dựng, nội dung là của thư mục nó đưa cho lệnh dựng.
_ANH_8_5 = {"sha256:" + hashlib.sha256(f"{ban}-{s}".encode()).hexdigest(): f"{ban}-{s}"
            for ban in ("cu", "moi", "sau", "dung-lai", "script-dung") for s in _NAM_DICH_VU}
_MA_ANH_8_5 = {ten: ma for ma, ten in _ANH_8_5.items()}
# Tên tag đúng khuôn deploy.sh đặt: script đọc giờ trong tên để biết lượt nào sau. Lượt sau có mã commit đứng TRƯỚC theo thứ tự chữ.
_TAG_LUI = "pre-bbbbbbbb-from-aaaaaaaa-20260101T210000Z"
_TAG_LUOT_SAU = "pre-0ccccccc-from-bbbbbbbb-20260102T210000Z"
_TAG_SAU_CUNG = "pre-0ccccccc-from-bbbbbbbb-20990102T210000Z"  # sau cả lượt đổi bản nào ca kiểm vừa chạy
# Lời báo đạt mà script con THẬT in ra giữa chừng, khi cả lượt đổi bản còn chưa xong. Bản giả in đúng như thế.
_LOI_DAT_GIUA_CHUNG = {
    "rollback-preflight.sh": "ĐẠT — tài sản rollback sẵn sàng.",
    "rollback-up.sh": "ĐẠT — bốn dịch vụ chạy ảnh tag $TAG.",
    "nginx-verify.sh": "ĐẠT — nginx đang phục vụ thật qua TLS/SNI, cả backend lẫn frontend.",
}

_DAU_LENH_GIA = r"""#!/usr/bin/env bash
GOC="@GOC@"; MAY="$GOC/may"; MARKER="$GOC/ops/last-deploy.marker"
# Dòng nhật ký kèm tên mọi biến mang giá trị `sot-lai`, tức biến lẽ ra không được tới tay script con.
ghi() { echo "$1$(env | sed -n 's/^\([A-Z_]*\)=sot-lai$/ SÓT:\1/p' | tr -d '\n')" >> "$GOC/lenh.log"; echo "$QLTS_KEEP_DATA_RUN" >> "$GOC/dau.log"; }
# hong <chỗ>: tệp cùng tên trong `hong/` ghi cách hỏng. `chet` = SIGKILL cả script, lệnh canh giờ lẫn lệnh con, như mất
# điện: không trap nào chạy. `treo` = script con đợi một lệnh Docker không xong; được bảo dừng thì lệnh ấy dừng, rồi script con
# dọn dẹp hơn một giây mới thoát. `cham` = để yên thì ba giây nữa tự xong. `li` = không chịu dừng. `chau-li` = script con chịu
# dừng, còn lệnh Docker nó gọi thì không. `chau-li-nhom-rieng` = như thế, mà lệnh Docker ấy chạy dưới một `timeout` nữa, như
# trong `rollback-up.sh`.
hong() {
    case "$(cat "$GOC/hong/$1" 2>/dev/null)" in
        chet) kill -9 "$(cat "$MAY/pid")" "$PPID" "$$" ;;
        treo) trap 'sleep 0.5; sleep 0.5; sleep 0.5; : > "$MAY/da-don-dep"; exit 1' TERM; sleep 300; exit 1 ;;
        cham) sleep 3; : > "$MAY/tu-xong" ;;
        li) trap '' TERM; sleep 300; exit 1 ;;
        chau-li) (trap '' TERM; exec -a docker sleep 300); exit 1 ;;
        chau-li-nhom-rieng) timeout 299 "$BASH" -c 'trap "" TERM; exec -a docker sleep 300'; exit 1 ;;
        do) echo "giả: $1 đỏ" >&2; exit 1 ;;
    esac
}
cot() { awk -F'\t' -v s="$1" -v n="$2" '$1 == s {print $n}' "$3"; }
anh() { awk -v t="$1" '$2 == t {print $1}' "$MAY/ten-anh"; }
cac_dich_vu() { awk -F'\t' '/^#/ || !NF {next} {print $1}' "$QLTS_ROLLBACK_MANIFEST"; }
# noi_dung <thư mục nginx/>: phần của nó đi vào ảnh. `may/noi-dung/<tên ảnh>` ghi phần ấy của từng ảnh nginx.
noi_dung() { (cd "$1" && find . -type f ! -name Dockerfile | LC_ALL=C sort | while read -r t; do echo "$t $(cat "$t")"; done); }
# Compose đọc tệp của nó ở thư mục đang đứng và lấy tên thư mục ấy làm tên cụm. Tệp phải là của bản mới (`ban-moi`, nằm cạnh bản kê
# của tag) dù đang về bản nào.
dung_cum() {
    [ "$(cat docker-compose.yml)" = "$(cat ../ban-moi 2>/dev/null)" ] && [ "${PWD##*/}" = repo ] || { echo "giả: sai tệp Compose hoặc sai cụm, ở $PWD" >&2; exit 1; }
}
# Ảnh không còn tag nào trỏ tới và không container nào dùng thì Docker gỡ ngay, không đợi ai dọn.
go_anh_het_ten() {
    local ma
    while read -r ma; do
        ! grep -qF " $ma" "$MAY/tag" "$MAY"/{backend,celery-beat,celery-worker,frontend,nginx} || echo "$ma"
    done < "$MAY/anh" > "$MAY/anh.con"
    mv "$MAY/anh.con" "$MAY/anh"
}
# Compose tạo container mới, dừng rồi bỏ container cũ, sau cùng mới khởi động cái mới. Bị ngắt giữa chừng thì cái mới nằm
# lại, chưa chạy (tên dịch vụ của nó ở `may/do-dang`), và lần sau Compose 5.8.1 giữ nó, không khởi động rồi báo đỏ.
tao_container() {
    ! grep -qx "$1" "$MAY/do-dang" || { echo "container $1 has no healthcheck configured" >&2; exit 1; }
    echo "$1" >> "$MAY/do-dang"
    sed -i 's/^[a-z]* /exited /' "$MAY/$1"
    hong "tao-$1"
    sed -i "/^$1\$/d" "$MAY/do-dang"
}
"""
_SCRIPT_GIA_8_5 = {
    "rollback-preflight.sh": r"""ghi preflight
hong preflight
dung_cum
[ "$QLTS_ROLLBACK_LOCAL_ONLY" = 1 ] || exit 1
git cat-file -e "$(cot '# git-rev' 2 "$QLTS_ROLLBACK_MANIFEST")^{commit}" || exit 1
for s in $(cac_dich_vu); do
    anh=$(cot "$s" 3 "$QLTS_ROLLBACK_MANIFEST")
    grep -qxF "qlts-$s:$QLTS_ROLLBACK_TAG $anh" "$MAY/tag" && grep -qxF "$anh" "$MAY/anh" || { echo "giả: mất ảnh $s" >&2; exit 1; }
done
echo "@DAT rollback-preflight.sh@"
""",
    # Marker theo đúng hợp đồng của script thật: đỏ trước khi thay container thì còn nguyên, từ lúc thay thì mọi lối ra chưa
    # ghi xong đều đổi tên nó, còn bị SIGKILL thì nó nằm lại với tên bản trước. Ghi được thì marker mới ĐÈ thẳng lên nó.
    "rollback-up.sh": r"""ghi "rollback-up $*"
ke_hoach="rollback_plan_$QLTS_ROLLBACK_TAG.txt"
if [ "$1" = plan ]; then
    hong dang-lap
    [ ! -e "$ke_hoach" ] && [ ! -e "$ke_hoach.sha256" ] || exit 1
    sha256sum < "$QLTS_ROLLBACK_MANIFEST" > "$ke_hoach"
    hong plan
    sha256sum < "$ke_hoach" | awk '{print $1}' > "$ke_hoach.sha256"
    exit 0
fi
[ "$(sha256sum < "$ke_hoach" | awk '{print $1}')" = "$(cat "$ke_hoach.sha256")" ] || exit 1
[ "$(cat "$ke_hoach")" = "$(sha256sum < "$QLTS_ROLLBACK_MANIFEST")" ] || exit 1
dung_cum
lan=-2; [ "$(grep -c '^rollback-up apply' "$GOC/lenh.log")" != 1 ] || lan=""
hong "truoc-up$lan"
# Thiếu `--no-deps` thì Compose đi theo `depends_on` tới CSDL, và dựng lại nó khi tệp Compose khai khác.
[ "$2" = --no-deps ] || echo "running dung-lai" | tee "$MAY/postgres" > "$MAY/redis"
! grep -q '^exited ' "$MAY/postgres" "$MAY/redis" || { echo "giả: backend không nối được CSDL" >&2; exit 1; }
trap '[ ! -e "$MARKER" ] || mv "$MARKER" "$MARKER.stale-$(date -u +%Y%m%dT%H%M%SZ)-$$"' EXIT
# Biến của backend theo luật gộp của Compose: tệp lùi bản THẬT của kho thắng `.env.production`.
co=$(awk '/^  [a-z-]+:$/ {s = $1} s == "backend:" && $1 == "RUN_MIGRATIONS_ON_STARTUP:" {gsub(/"/, "", $2); print $2}' docker-compose.rollback.yml)
[ -n "$co" ] || co=$(sed -n 's/^RUN_MIGRATIONS_ON_STARTUP=//p' .env.production)
for s in backend celery-beat celery-worker frontend; do
    dich="running $(cot "$s" 3 "$QLTS_ROLLBACK_MANIFEST")"
    # Compose dựng lại container khi ảnh HOẶC biến môi trường khác. `may/co` là cờ nướng trong container backend.
    lech_co=""
    [ "$s" != backend ] || [ "$(cat "$MAY/co")" = "$co" ] || [ -e "$GOC/hong/co-khong-doi" ] || lech_co=1
    if [ "$(cat "$MAY/$s")" != "$dich" ] || [ -n "$lech_co" ]; then
        rm -f "$MAY/nginx-biet-dia-chi"
        tao_container "$s"
        echo "$dich" > "$MAY/$s"
        go_anh_het_ten
        [ "$s" != backend ] || echo "$co" > "$MAY/co"
        # Bản cũ không biết mốc lược đồ mới: cờ chưa tắt thì nó dừng ngay lúc khởi động.
        if [ "$dich" = "running $(anh cu-backend)" ] && { [ -e "$GOC/hong/ban-cu" ] || [ "$co" != false ]; }; then
            sed -i 's/^running /restarting /' "$MAY/$s"
            exit 1
        fi
    fi
    hong "thay-$s$lan"
done
TAG=$QLTS_ROLLBACK_TAG
echo "@DAT rollback-up.sh@"
for s in $(cac_dich_vu); do
    [ "$(cat "$MAY/$s")" = "running $(cot "$s" 3 "$QLTS_ROLLBACK_MANIFEST")" ] || { echo "marker CHƯA ghi" >&2; exit 0; }
done
hong "ghi-marker$lan"
[ ! -e "$GOC/hong/marker-chua-ghi" ] || exit 0
trap - EXIT
{
    printf '# marker-version\t2\n# deployed-sha\t%s\n# deployed-at\t%s\n# asset-skipped\tgia\n' \
        "$(cot '# git-rev' 2 "$QLTS_ROLLBACK_MANIFEST")" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    for s in $(cac_dich_vu); do printf '%s\t%s\tcid-%s\n' "$s" "$(cot "$s" 3 "$QLTS_ROLLBACK_MANIFEST")" "$s"; done
} > "$MARKER.tam"
mv -T -- "$MARKER.tam" "$MARKER"
""",
    # Kéo về ảnh nền mà `nginx/Dockerfile` được chỉ khai ở `FROM`.
    "nginx-anh-nen.sh": r"""ghi "nginx-anh-nen $1${QLTS_NGINX_NEN_NGAN_SACH:+ toi-da-$QLTS_NGINX_NEN_NGAN_SACH}"
hong anh-nen
nen=$(sed -n 's/^FROM //p' "${QLTS_NGINX_DOCKERFILE:-$(dirname "$0")/../nginx/Dockerfile}")
hong "keo-$nen"
echo "$nen" >> "$MAY/anh-nen"
""",
    # Như script thật: ảnh được so từng tệp một, cả hai chiều, và chiều ngược cần ảnh nền. Áp thì so với `nginx/` đứng cạnh thư mục
    # `scripts/` chứa nó; `--so-anh` thì so với thư mục được đưa, 10 là LỆCH. Hỏng một phép so: `so-anh-<tên ảnh>`.
    # Chạy sẵn đúng ảnh thì nginx không được dựng lại, nên nó giữ nguyên địa chỉ đã biết và phép đo cuối đỏ.
    "nginx-apply.sh": r"""so_anh() {
    [ -f "$MAY/noi-dung/$1" ] || return 1
    noi_dung "$2" > "$MAY/nguon-so"
    ! grep -vxFf "$MAY/noi-dung/$1" "$MAY/nguon-so" || return 10
    grep -qxF "$(sed -n 's/^FROM //p' "$2/Dockerfile")" "$MAY/anh-nen" || { echo "G1: thiếu ảnh nền" >&2; return 3; }
    ! grep -vxFf "$MAY/nguon-so" "$MAY/noi-dung/$1" || return 10
}
ten_anh() { awk -v m="$1" '$1 == m {print $2}' "$MAY/ten-anh"; }
if [ "$1" = --so-anh ]; then
    ten=$(ten_anh "$2"); ghi "so-anh-nginx $ten"
    hong "so-anh-$ten"
    grep -qxF "$2" "$MAY/anh" || exit 1
    so_anh "$ten" "$3"; exit
fi
ghi "nginx-apply $1 ghim=$(ten_anh "$QLTS_NGINX_ANH_GHIM")"
hong nginx-truoc
dung_cum
so_anh "$(ten_anh "$QLTS_NGINX_ANH_GHIM")" "$(cd "$(dirname "$0")/.." && pwd)/nginx" || { echo "G1: ảnh không khớp cây nguồn, hoặc không so được" >&2; exit 1; }
echo "@DAT nginx-verify.sh@"
if [ "$(cat "$MAY/nginx")" != "running $QLTS_NGINX_ANH_GHIM" ]; then
    tao_container nginx
    echo "running $QLTS_NGINX_ANH_GHIM" > "$MAY/nginx"
    go_anh_het_ten
    : > "$MAY/nginx-biet-dia-chi"
fi
hong nginx-sau
[ -e "$MAY/nginx-biet-dia-chi" ]
""",
}
_LENH_GIA_8_5 = {
    "flock": '[ ! -e "$GOC/hong/khoa" ]\n',
    # Liệt kê ai giữ khoá thì lần nào cũng dính một lệnh con ngắn, tới lúc script nhìn tới thì nó đã thoát.
    "find": r"""(PATH="${PATH#*:}"; find "$@"); rc=$?
case "$1" in /proc/*) [ "$#" -le 3 ] || echo /proc/999999999/fd/9 ;; esac
exit "$rc"
""",
    "git": 'case " $* " in *" archive "*) hong lay-nginx; hong "lay-nginx-$2" ;; *" show "*) hong lay-compose ;; *" grep "*) hong doc-migration ;; esac; exec "@GIT@" "$@"\n',
    # Chạy trong container postgres giả. `may/moc`: bảng alembic_version, mỗi mốc một dòng.
    "psql": r"""case "$*" in
    "-X -A -t -U nguoi-dung -d kho-du-lieu -c SELECT 1") echo 1 ;;
    "-X -A -t -U nguoi-dung -d kho-du-lieu -c SELECT version_num FROM alembic_version WHERE (SELECT count(*) FROM pg_constraint WHERE confrelid <> 0) > (SELECT count(*) FROM pg_stat_user_tables)")
        hong doc-moc; cat "$MAY/moc" ;;
    *) echo "psql giả không biết: $*" >&2; exit 2 ;;
esac
""",
    # Chỉ dùng cho bản kê của bản mới.
    "sync": "hong ghi-ban-ke\n",
    # Trả lời theo TỪNG trang. `dut-…`: đã gửi mã 200 rồi đứt khi đang tải: curl vẫn in 200 nhưng thoát 18.
    "curl": r"""case "$*" in
    *"--resolve nginx-test.local:443:127.0.0.1 https://nginx-test.local/"*) ;;
    *) printf 000; exit 6 ;;
esac
trang="${!#}"; trang="${trang##*/}"
# moc <lúc>: script đã hỏi các dịch vụ chạy liền được bao lâu, và nay tới đúng lúc ấy. Dịch vụ ghi trong `doi-luc-<lúc>` khởi động lại (`running`)
# hay chết hẳn (`exited`); chỗ hỏng ghi trong `hong-luc-<lúc>` (tên tệp ở `hong/`, rồi nội dung của nó) bắt đầu có từ đây.
moc() {
    [ -s "$MAY/da-do" ] || return 0
    ! read -r s ket 2>/dev/null < "$GOC/hong/doi-luc-$1" || sed -i "s/^running/$ket/" "$MAY/$s"
    ! read -r s ket 2>/dev/null < "$GOC/hong/hong-luc-$1" || printf %s "$ket" > "$GOC/hong/$s"
}
[ "$trang" != detailed ] || moc truoc-ung-dung
[ ! -e "$GOC/hong/dut-$trang" ] || { printf 200; exit 18; }
grep -q '^running ' "$MAY/nginx" || { printf 000; exit 7; }
if [ -e "$GOC/hong/502-$trang" ] || [ ! -e "$MAY/nginx-biet-dia-chi" ]; then printf 502; exit; fi
# Ở trang này ứng dụng tự hỏi ba phần nó cần. `mat-mang-…`: container vẫn chạy, hỏi ngay trong nó vẫn trả lời, mà ứng dụng không tới được.
# `tre-celery-worker`: còn mấy lần nữa nó trả lời chậm quá.
if [ "$trang" = detailed ]; then
    than='{"api":{"status":"up"}' ma=200
    read -r tre 2>/dev/null < "$GOC/hong/tre-celery-worker" && [ "$tre" -gt 0 ] && echo $((tre - 1)) > "$GOC/hong/tre-celery-worker" || tre=0
    for s in postgres:database redis:redis_cache celery-worker:celery_broker; do
        tt=up
        if ! grep -q '^running ' "$MAY/${s%:*}" || [ -e "$GOC/hong/mat-mang-${s%:*}" ] || [ -e "$GOC/hong/khong-khoe-${s%:*}" ]; then tt=down; fi
        case "$s $tre$than" in celery*' 0'*'"redis_cache":{"status":"up"}'*) ;; celery*) tt=down ;; esac
        [ "$tt" = up ] || ma=503
        than+=",\"${s#*:}\":{\"status\":\"$tt\"}"
    done
    printf '%s}%s' "$than" "$ma"
    moc sau-ung-dung
    exit 0
fi
printf 200
[ "$trang" != login ] || moc sau-do-trang # trang cuối của phép đo trang web
""",
    # `compose rm -f` (bỏ MỌI container không chạy) và `State.Health` không còn ai gọi; giữ lại để ca về container đã dừng, về CSDL thôi trả
    # lời đỏ vì đúng lý do khi có người đưa chúng trở về.
    "docker": r"""cuoi="${!#}"
D="compose -f docker-compose.yml --env-file .env.production --profile production"
case "$*" in "compose -f docker-compose.yml build nginx") ;; compose*) dung_cum ;; esac # lệnh đầu dựng riêng ảnh nginx, có tệp Compose của nó
case "$*" in
    # Hỏi nhiều dịch vụ một lúc thì Compose không hứa trả theo đúng thứ tự đã hỏi.
    "$D ps -q "*) for s in "${@:10}"; do ! grep -qE '^(running|restarting) ' "$MAY/$s" || echo "cid-$s"; done | tac ;;
    "$D ps -aq --status created "*)
        hong hoi-tao-do
        for s in "${@:12}"; do ! grep -qx "$s" "$MAY/do-dang" || echo "tam-$s"; done ;;
    "$D ps -aq postgres")
        hong docker
        [ ! -e "$GOC/hong/sai-cum" ] || exit 0
        grep -q '^khong-co' "$MAY/postgres" || echo cid-postgres
        [ ! -e "$MAY/mot-lan-postgres" ] || echo mot-lan-postgres ;;
    # Như Compose thật: `--no-recreate` giữ container đang có, còn thiếu cái nào thì vẫn tạo cái ấy; `--wait` đỏ khi có cái không khoẻ.
    "$D up -d --no-recreate --no-build --wait "* | "$D up -d --no-build --wait "*)
        for s in postgres redis; do
            [[ "$* " == *" $s "* ]] || continue
            case "$(cat "$MAY/$s") $*" in
                khong-co*) echo "running tao-moi" > "$MAY/$s" ;;
                *--no-recreate*) sed -i 's/^exited/running/' "$MAY/$s" ;;
                *) echo "running dung-lai" > "$MAY/$s" ;;
            esac
            [ ! -e "$GOC/hong/khong-khoe-$s" ] || { echo "container $s is unhealthy" >&2; exit 1; }
        done ;;
    # Đang chạy thì không làm gì. Vừa bật thì chưa trả lời được ngay.
    "start cid-postgres" | "start cid-redis")
        s="${cuoi#cid-}"; hong "bat-$s"
        ! grep -q '^exited ' "$MAY/$s" || { sed -i 's/^exited/running/' "$MAY/$s"; : > "$MAY/vua-bat-$s"; } ;;
    "inspect -f {{.State.Status}} cid-"*) awk '{print $1}' "$MAY/${cuoi#cid-}" ;;
    # Docker chưa kịp biết là nó đã thôi trả lời.
    "inspect -f {{.State.Health.Status}} cid-"*) if grep -q '^running ' "$MAY/${cuoi#cid-}"; then echo healthy; else echo unhealthy; fi ;;
    # `khong-khoe-<CSDL>`: rỗng là không trả lời, có chữ là đáp đúng chữ ấy rồi vẫn thoát 0, như redis đang nạp dữ liệu. Biến của tài khoản
    # và tên CSDL chỉ có trong container.
    "$D exec -T redis redis-cli ping" | "$D exec -T postgres sh -c "*)
        s="${10}"
        if [ -s "$MAY/da-do" ] && read -r khac ket 2>/dev/null < "$GOC/hong/doi-luc-hoi-csdl"; then sed -i "s/^running/$ket/" "$MAY/$khac"; fi
        ! rm "$MAY/vua-bat-$s" 2>/dev/null && [ "$(cat "$MAY/$s")" = "running goc" ] || { echo "giả: $s chưa chạy" >&2; exit 1; }
        [ ! -e "$GOC/hong/khong-khoe-$s" ] || { cat "$GOC/hong/khong-khoe-$s"; [ -s "$GOC/hong/khong-khoe-$s" ]; exit; }
        if [ "$s" = redis ]; then echo PONG; else POSTGRES_USER=nguoi-dung POSTGRES_DB=kho-du-lieu bash "${@:12}"; fi ;;
    # Như Compose thật: `ps -a` kể cả container của lệnh chạy một lần.
    "$D ps -aq "*) grep -q '^khong-co' "$MAY/$cuoi" || echo "cid-$cuoi"; [ "$cuoi" != backend ] || [ ! -s "$MAY/mot-lan" ] || echo mot-lan ;;
    "ps -q "* | "ps -aq "* | "ps --format={{.Names}}: {{.Command}}, {{.RunningFor}} "*)
        s="${cuoi##*=}"
        case "$*" in *oneoff=True*) hong hoi-mot-lan ;; *) hong "hoi-container-$s" ;; esac
        if [[ "$*" != *oneoff=True* ]]; then
            grep -qE '^(running|restarting) ' "$MAY/$s" && echo "cid-$s"
            [ "$2" = -q ] || { grep -q '^exited ' "$MAY/$s" && echo "cid-$s"; grep -qx "$s" "$MAY/do-dang" && echo "tam-$s"; }
        fi
        if [[ "$*" != *oneoff=False* ]] && [ "$s" = backend ] && [ -s "$MAY/mot-lan" ]; then
            # Docker cắt cột lệnh còn 20 ký tự, trừ khi có --no-trunc.
            lenh="/app/docker-entrypoint.sh bash"; [[ "$*" == *" --no-trunc "* ]] || lenh="${lenh:0:19}…"
            case "$2" in --format=*) ten="dcg-mig-gia: \"$lenh\", 3 minutes ago" ;; *) ten=mot-lan ;; esac
            [ "$2" != -aq ] && ! grep -q running "$MAY/mot-lan" || echo "$ten"
        fi
        [[ "$*" == *oneoff=False* ]] || [ "$s" != postgres ] || [ ! -e "$MAY/mot-lan-postgres" ] || echo mot-lan-postgres
        [ ! -s "$MAY/cum-khac" ] || [[ "$*" == *"compose.project=repo "* ]] || echo "khac-$s"
        exit 0 ;;
    'inspect -f {{index .Config.Labels "com.docker.compose.project"}} '*-postgres) hong ten-cum; echo repo ;;
    "$D rm -f "*)
        for s in "${@:10}"; do
            sed -i "/^$s\$/d" "$MAY/do-dang"
            grep -qE '^(running|restarting) ' "$MAY/$s" || echo khong-co > "$MAY/$s"
        done ;;
    "rm tam-"*) hong bo-tao-do; for s in "${@:2}"; do sed -i "/^${s#tam-}\$/d" "$MAY/do-dang"; done ;;
    "inspect -f {{.State.Status}} {{.Image}} "*)
        for c in "${@:4}"; do
            case "$c" in cid-*) cat "$MAY/${c#cid-}" ;; tam-*) echo "created sha256:moi-tao" ;; mot-lan) echo "$(cat "$MAY/$c") sha256:mot-lan" ;; *) echo "running sha256:khac" ;; esac
        done ;;
    # Lúc khởi động là lúc tệp trạng thái của nó đổi lần cuối; `may/da-do` ghi lần khởi động nào đã được hỏi tới, và hỏi lúc mấy giờ.
    # `chet-lap-…`: hỏi lúc nào cũng vừa được dựng lên, mà Docker thì ngần ấy giây sau mới trả lời. `khoi-dong-lai-luc-doi` ghi hai dịch
    # vụ: cái sau khởi động lại đúng lúc được hỏi tới lần đầu nên phải đợi nó, rồi trong lúc đợi tới lượt cái trước.
    'inspect -f {{index .Config.Labels "com.docker.compose.service"}} {{.State.Status}} {{.State.StartedAt}} cid-'* \
        | "inspect -f {{.State.Status}} {{.State.StartedAt}} cid-"*)
        if read -r truoc sau lan 2>/dev/null < "$GOC/hong/khoi-dong-lai-luc-doi" && [[ " $* " == *" cid-$sau "* ]]; then
            if [ -z "$lan" ]; then touch "$MAY/$sau"; echo "$truoc $sau 2" > "$GOC/hong/khoi-dong-lai-luc-doi"
            else touch "$MAY/$truoc"; rm "$GOC/hong/khoi-dong-lai-luc-doi"; fi
        fi
        for c in "${@:4}"; do
            s="${c#cid-}"; read -r tinh_trang _ < "$MAY/$s"; luc=$(stat -c %Y "$MAY/$s")
            [ ! -e "$GOC/hong/chet-lap-$s" ] || luc=$(($(date +%s) - 1))
            echo "$s $luc $(date +%s)" >> "$MAY/da-do"
            [[ "$3" != *Labels* ]] || printf '%s ' "$s"
            echo "$tinh_trang $(date -u -d "@$luc" +%Y-%m-%dT%H:%M:%S.%NZ)"
        done
        sleep "$(cat "$GOC"/hong/chet-lap-* 2>/dev/null || echo 0)" ;;
    "inspect -f {{.Image}} cid-"*) awk '{print $2}' "$MAY/${cuoi#cid-}" ;;
    "inspect -f {{range .Config.Env}}{{println .}}{{end}} cid-backend")
        printf 'PATH=/bin\nRUN_MIGRATIONS_ON_STARTUP=%s\nTZ=UTC\n' "$(cat "$MAY/co")" ;;
    # Tên ảnh, thư mục nguồn: đọc trong tệp Compose được đưa cho lệnh, như Compose thật. Dựng xong mới gắn tên.
    "compose -f "*" build nginx")
        ghi "compose build nginx"; hong dung-nginx
        noi_dung "$(dirname "$3")/$(sed -n 's/^ *build: *//p' "$3")" > "$MAY/noi-dung/script-dung-nginx"
        ma=$(anh script-dung-nginx); ten=$(sed -n 's/^ *image: *//p' "$3")
        echo "$ma" >> "$MAY/anh"; sed -i "\|^$ten |d" "$MAY/tag"; echo "$ten $ma" >> "$MAY/tag"; go_anh_het_ten ;;
    "image inspect -f {{.Id}} "*) awk -v t="$cuoi" '$1 == t {print $2; co = 1} END {exit !co}' "$MAY/tag" ;;
    "image inspect "*) hong hoi-anh; grep -qxF "$cuoi" "$MAY/anh" ;;
    "tag "*) hong gan-tag; grep -qxF "$2" "$MAY/anh" || exit 1; sed -i "\|^$3 |d" "$MAY/tag"; echo "$3 $2" >> "$MAY/tag"; go_anh_het_ten ;;
    "restart -t 10 cid-nginx") ghi "docker restart cid-nginx"; touch "$MAY/nginx"; : > "$MAY/nginx-biet-dia-chi" ;;
    *) echo "docker giả không biết lệnh này: $*" >&2; exit 64 ;;
esac
""",
}


def _git_8_5(repo: Path, *lenh: str) -> str:
    kq = subprocess.run(
        ["git", "-c", "user.name=ca-kiem", "-c", "user.email=ca-kiem@example.invalid", "-c", "commit.gpgsign=false", *lenh],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert kq.returncode == 0, f"git {' '.join(lenh)}: {kq.stderr}"
    return kq.stdout.strip()


def _ghi_tep(tep: Path, noi_dung: str) -> None:
    tep.parent.mkdir(parents=True, exist_ok=True)
    tep.write_text(noi_dung, encoding="utf-8", newline="\n")


class _MayGia:
    """Máy chủ giả đang chạy trọn bản MỚI, còn đủ ảnh hai bản, kho ở bản mới. Bản mới đổi ảnh nền nginx, sửa `nginx/nginx.conf` và
    THÊM một tệp trong `nginx/`; ảnh nền của bản cũ thì đã bị dọn khỏi máy. `chung_nginx`: bản mới không đụng `nginx/`, nên hai bản
    dùng chung một ảnh nginx. Mỗi bản thêm một migration, tên là `moc_<bản>`; `cha_moi`: cách tệp migration của bản mới viết cha nó.
    Một mốc đời trước có tên chứa trọn tên mốc của bản mới, như `hdts20261103b` với `hdts20261103` của kho thật."""

    def __init__(self, goc: Path, khoa_that: bool = False, chung_nginx: bool = False, cha_moi: str = '"moc_cu"', **han: int):
        self.goc, self.repo, self.goi = goc, goc / "repo", []
        self.cay_rieng = goc / "ops" / _TAG_LUI / "repo"  # script chạy ở đây: cạnh bản kê của tag, trùng tên thư mục của kho
        self.sha: dict[str, str] = {}
        cay_moi = {"Dockerfile": "FROM nen-moi\n", "nginx.conf": "moi", "templates/chi-ban-moi.template": "moi"}
        cay = {"cu": cay_moi if chung_nginx else {"Dockerfile": "FROM nen-cu\n", "nginx.conf": "cu"}, "moi": cay_moi}
        self.anh = {ban: {s: f"{ban}-{s}" for s in _NAM_DICH_VU} for ban in ("cu", "moi", "sau", "dung-lai")}
        if chung_nginx:
            self.anh["cu"]["nginx"] = "moi-nginx"
        cay_sau = {"nginx.conf": "sau", "templates/chi-ban-moi.template": "moi", "templates/chi-ban-sau.template": "sau"}
        for ban, noi_dung in {**cay, "dung-lai": cay_moi, "sau": cay_sau}.items():
            _ghi_tep(goc / "may" / "noi-dung" / f"{ban}-nginx",
                     "".join(f"./{ten} {nd}\n" for ten, nd in sorted(noi_dung.items()) if ten != "Dockerfile"))
        for ban in ("cu", "moi"):
            for ten, noi_dung in {".gitignore": "nginx-test.env\n", "docker-compose.rollback.yml": _doc(_ROLLBACK),
                                  "docker-compose.yml": ban, **{f"nginx/{t}": nd for t, nd in cay[ban].items()}}.items():
                _ghi_tep(self.repo / ten, noi_dung)
            self.them_migration(ban, {"cu": '("moc_goc", "moc_moi_b")', "moi": cha_moi}[ban])
            if ban == "cu":
                _git_8_5(self.repo, "init", "-q")
            _git_8_5(self.repo, "add", "-A")
            _git_8_5(self.repo, "commit", "-q", "-m", ban)
            self.sha[ban] = _git_8_5(self.repo, "rev-parse", "HEAD")
        self.env = self.repo / ".env.production"
        _ghi_tep(self.env, "RUN_MIGRATIONS_ON_STARTUP=true\nDOMAIN=nginx-test.local\n")
        _ghi_tep(goc / "may" / "tag", "")
        self.ban_ke = self.tag_lui(_TAG_LUI)
        _ghi_tep(goc / "may" / "ten-anh", "".join(f"{ma} {ten}\n" for ma, ten in _ANH_8_5.items()))
        self.dat_kho_anh("cu", "moi")
        _ghi_tep(goc / "may" / "anh-nen", "nen-moi\n")
        _ghi_tep(goc / "may" / "nginx-biet-dia-chi", "")
        _ghi_tep(goc / "may" / "do-dang", "")
        _ghi_tep(goc / "may" / "mot-lan", "")  # container của một lệnh `compose run` backend: rỗng là không có
        _ghi_tep(goc / "may" / "cum-khac", "")  # một cụm Compose khác trên cùng máy, trùng tên dịch vụ: rỗng là không có
        for s in _HAI_CSDL:
            _ghi_tep(goc / "may" / s, "running goc\n")  # `goc`: chính container của máy, chưa ai dựng lại hay tạo cái khác thay nó
        self.dat_moc("moc_moi")
        self.dat_container("moi", *_NAM_DICH_VU)
        self.dat_co("true")
        self.marker = self.ghi_marker("moi")
        (goc / "hong").mkdir()

        self.dat_script(**han)
        git_that = Path(shutil.which("git") or "git").as_posix()
        lenh_gia = {ten: than for ten, than in _LENH_GIA_8_5.items() if not (khoa_that and ten == "flock")}
        for thu_muc, bo in ((self.repo / "scripts", _SCRIPT_GIA_8_5), (goc / "bin", lenh_gia)):
            for ten, than in bo.items():
                ma = (_DAU_LENH_GIA + than).replace("@GOC@", goc.as_posix()).replace("@GIT@", git_that)
                ma = re.sub(r"@DAT ([\w.-]+)@", lambda m: _LOI_DAT_GIUA_CHUNG[m[1]], ma)
                _ghi_tep(thu_muc / ten, ma)
                (thu_muc / ten).chmod(0o755)
        # Đặt PATH TRONG bash: Git Bash trên Windows tự chèn git / curl thật lên trước PATH truyền từ ngoài vào. `exec` giữ
        # nguyên PID nên `may/pid` là PID của script.
        _ghi_tep(goc / "chay.sh", f'PATH="$(cd "{(goc / "bin").as_posix()}" && pwd):$PATH"\n'
                                  f'echo "$$" > "{(goc / "may" / "pid").as_posix()}"\n'
                                  f'exec bash "{self.repo.as_posix()}/scripts/rollback-keep-data.sh" "$@"\n')

    def dat_script(self, **han: int) -> None:
        """Chép script thật vào máy giả. `han`: hạn giờ (giây) thay cho hằng cùng tên, để ca kiểm không phải đợi 15 phút. Ca nào không
        nói tới STEADY thì không đợi dịch vụ chạy liền, không nói tới READY_LIMIT thì chỉ hỏi ứng dụng một lần."""
        script = _doc(_GOC / "scripts" / "rollback-keep-data.sh")
        for that, gia in _DUONG_MAY_CHU.items():
            assert that in script, f"script không còn nhắc {that} — phép đổi đường dẫn của ca này đã mù"
            script = script.replace(that, (self.goc / gia).as_posix())
        self.steady = han.get("STEADY", 0)
        for ten, giay in {"STEADY": 0, "READY_LIMIT": 0, **han}.items():
            script, so = re.subn(rf"(?m)^{ten}=\d+", f"{ten}={giay}", script)
            assert so == 1, f"script có {so} dòng đặt {ten}"
        _ghi_tep(self.repo / "scripts" / "rollback-keep-data.sh", script)

    def tag_lui(self, ten: str, cu: str = "cu", moi: str = "moi") -> Path:
        """Tài sản mà deploy.sh Step 3b để lại khi đưa bản `moi` lên thay bản `cu`: năm tag và bản kê."""
        for s in _NAM_DICH_VU:
            self.gan_tag(f"qlts-{s}:{ten}", cu, s)
        ban_ke = self.goc / "ops" / ten / f"rollback_manifest_{ten}.txt"
        _ghi_tep(ban_ke, f"# git-rev\t{self.sha[cu]}\n# target-rev\t{self.sha[moi]}\n" + "".join(
            f"{s}\tcid-cu\t{self.ma_anh(cu, s)}\tqlts-{s}:{ten}\tPENDING_DIGEST\n" for s in _NAM_DICH_VU))
        _ghi_tep(ban_ke.parent / "ban-moi", moi)
        return ban_ke

    def gan_tag(self, tag: str, ban: str, dich_vu: str) -> None:
        with (self.goc / "may" / "tag").open("a", encoding="utf-8", newline="\n") as tep:
            tep.write(f"{tag} {self.ma_anh(ban, dich_vu)}\n")

    def anh_cua_tag(self, tag: str) -> list[str]:
        return [_ANH_8_5[ma] for ten, ma in (dong.split() for dong in _doc(self.goc / "may" / "tag").splitlines()) if ten == tag]

    def them_migration(self, ban: str, cha: str) -> None:
        _ghi_tep(self.repo / "Backend_FastAPI" / "alembic" / "versions" / f"moc_{ban}.py",
                 f'revision: str = "moc_{ban}"\ndown_revision: Union[str, Sequence[str], None] = {cha}\nbranch_labels = None\n')

    def dat_moc(self, *moc: str) -> None:
        """Mốc lược đồ CSDL đang ở. Khôi phục CSDL từ bản sao là đưa nó về mốc của bản cũ."""
        _ghi_tep(self.goc / "may" / "moc", "".join(f"{m}\n" for m in moc))

    def head_sang_ban_sau(self) -> None:
        """Lượt deploy bản kế tiếp bị từ chối ở một cổng: container còn nguyên, còn HEAD thì deploy.yml đã đưa sang bản ấy."""
        for ten in ("docker-compose.yml", "nginx/nginx.conf", "nginx/templates/chi-ban-sau.template"):
            _ghi_tep(self.repo / ten, "sau")
        self.them_migration("sau", '"moc_moi"')
        _git_8_5(self.repo, "add", "docker-compose.yml", "nginx", "Backend_FastAPI")
        _git_8_5(self.repo, "commit", "-q", "-m", "sau")
        self.sha["sau"] = _git_8_5(self.repo, "rev-parse", "HEAD")

    def go_anh(self, ban: str, *dich_vu: str) -> None:
        """Ảnh biến khỏi máy, dù còn container hay tag nhắc tới nó."""
        kho = self.goc / "may" / "anh"
        bo = {self.ma_anh(ban, s) for s in dich_vu}
        _ghi_tep(kho, "".join(f"{ma}\n" for ma in _doc(kho).split() if ma not in bo))

    def ma_anh(self, ban: str, dich_vu: str) -> str:
        return _MA_ANH_8_5[self.anh[ban][dich_vu]]

    def dat_kho_anh(self, *ban: str) -> None:
        _ghi_tep(self.goc / "may" / "anh", "".join(f"{self.ma_anh(b, s)}\n" for b in ban for s in _NAM_DICH_VU))

    def dat_container(self, ban: str, *dich_vu: str, trang_thai: str = "running") -> None:
        for s in dich_vu:
            _ghi_tep(self.goc / "may" / s, f"{trang_thai} {self.ma_anh(ban, s)}\n")

    def dat_co(self, gia_tri: str) -> None:
        """Cờ migration nướng trong container backend đang chạy."""
        _ghi_tep(self.goc / "may" / "co", f"{gia_tri}\n")

    def ghi_marker(self, ban: str) -> Path:
        tep = self.goc / "ops" / "last-deploy.marker"
        _ghi_tep(tep, f"# marker-version\t2\n# deployed-sha\t{self.sha['moi' if ban == 'dung-lai' else ban]}\n"
                      "# deployed-at\t2026-01-01T21:00:00Z\n# asset-tag\tpre-gia\n"
                      + "".join(f"{s}\t{self.ma_anh(ban, s)}\tcid-{s}\n" for s in _NAM_DICH_VU))
        return tep

    def hong(self, cho: str, cach: str = "") -> None:
        _ghi_tep(self.goc / "hong" / cho, cach)

    def het_hong(self) -> None:
        for tep in (self.goc / "hong").iterdir():
            tep.unlink()

    def kho(self) -> dict:
        """Mọi tệp trong kho, kể cả index của git: nội dung, giờ sửa, quyền."""
        tep = [t for t in self.repo.rglob("*") if t.is_file() and ".git" not in t.relative_to(self.repo).parts]
        tep += [t for t in (self.repo / ".git").glob("index*")]
        return {t.relative_to(self.repo).as_posix(): (t.read_bytes(), t.stat().st_mtime_ns, t.stat().st_mode) for t in tep}

    def chay(self, *lenh: str, **cua_so: str) -> subprocess.CompletedProcess:
        """`cua_so`: biến còn sót trong cửa sổ lệnh. Chuỗi lệnh đổi được máy mà lượt này gọi nằm ở `self.goi`. Lượt nào cũng phải để
        kho nguyên như trước khi chạy, kể cả lượt đỏ hay bị giết giữa chừng."""
        nhat_ky, kho = self.goc / "lenh.log", self.kho()
        nhat_ky.write_text("", encoding="utf-8")
        _ghi_tep(self.goc / "may" / "da-do", "")
        kq = subprocess.run(
            [_BASH, (self.goc / "chay.sh").as_posix(), *lenh], cwd=str(self.goc), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, env={**os.environ, "QLTS_ROLLBACK_TAG": _TAG_LUI, **cua_so})
        self.goi = nhat_ky.read_text(encoding="utf-8").splitlines()
        sau = self.kho()
        khac = sorted(t for t in {*kho, *sau} if kho.get(t) != sau.get(t))
        assert not khac, f"đã đụng vào tệp của kho: {khac}\n{_ra(kq)}"
        return kq

    def chay_trong_cua_so(self, lenh: str, qua_tee: bool = False) -> tuple[subprocess.Popen, int]:
        """Chạy như người trực gõ trong một cửa sổ lệnh thật (pty), để Ctrl-C và rớt mạng tới đúng tiến trình mà hệ điều hành
        chọn. Trả tiến trình và đầu phía bàn phím: ghi `\\x03` là Ctrl-C, đóng nó là rớt mạng. `qua_tee`: gõ kèm `2>&1 | tee …`."""
        import fcntl
        import pty
        import termios

        ban_phim, cua_so = pty.openpty()
        tien_trinh = subprocess.Popen(
            [_BASH, "-c", 'bash chay.sh "$0" 2>&1 | tee nhat-ky' if qua_tee else 'exec bash chay.sh "$0"', lenh],
            cwd=str(self.goc), stdin=cua_so, stdout=cua_so, stderr=cua_so,
            start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
            env={**os.environ, "QLTS_ROLLBACK_TAG": _TAG_LUI})
        os.close(cua_so)
        return tien_trinh, ban_phim

    def khoa_ranh(self) -> bool:
        return subprocess.run(["flock", "-n", str(self.goc / "khoa"), "true"], timeout=10).returncode == 0

    def trang_thai(self) -> dict:
        return {
            "container": {s: re.sub(r"sha256:\w+", lambda m: _ANH_8_5[m[0]], _doc(self.goc / "may" / s).strip()) for s in _NAM_DICH_VU},
            "co_trong_backend": _doc(self.goc / "may" / "co").strip(),
            "marker": re.findall(r"^# deployed-sha\t(.*)$", _doc(self.marker), re.M) if self.marker.is_file() else None,
            "web": (self.goc / "may" / "nginx-biet-dia-chi").is_file(),
            "do_dang": _doc(self.goc / "may" / "do-dang").split(),
            "csdl": {s: _doc(self.goc / "may" / s).strip() for s in _HAI_CSDL},
        }

    def chua_thay_chay_lien(self) -> list[str]:
        """Dịch vụ mà lượt vừa chạy chưa hề thấy LẦN KHỞI ĐỘNG HIỆN TẠI của nó chạy liền đủ STEADY giây."""
        da_do = [dong.split() for dong in _doc(self.goc / "may" / "da-do").splitlines()]
        da_thay = {(s, int(luc_len)) for s, luc_len, luc_hoi in da_do if int(luc_hoi) - int(luc_len) >= self.steady}
        return [s for s in (*_NAM_DICH_VU, *_HAI_CSDL) if (s, int((self.goc / "may" / s).stat().st_mtime)) not in da_thay]

    def tron_ban(self, ban: str) -> dict:
        """Trạng thái phải thấy khi máy ở TRỌN một bản. Backend bản mới mang cờ nào cũng được: lược đồ đã ở mốc của nó."""
        return {
            "container": {s: f"running {self.anh[ban][s]}" for s in _NAM_DICH_VU},
            "co_trong_backend": "false" if ban == "cu" else _doc(self.goc / "may" / "co").strip(),
            "marker": [self.sha[ban]],
            "web": True,
            "do_dang": [],
            "csdl": dict.fromkeys(_HAI_CSDL, "running goc"),
        }


_BAN_CUA_LENH = {"to-old": "cu", "to-new": "moi"}


def _ra(kq: subprocess.CompletedProcess) -> str:
    return f"rc={kq.returncode}\n{kq.stdout}\n{kq.stderr}"


def _phai_dat(may: _MayGia, lenh: str, ban: str = "", **cua_so: str) -> subprocess.CompletedProcess:
    """Chạy `to-old` / `to-new`: thoát 0, báo HOÀN TẤT, máy ở TRỌN bản ấy, và đã thấy năm dịch vụ cùng hai CSDL chạy liền đủ lâu.
    `ban`: bản phải tới khi dùng tag khác."""
    ban = ban or _BAN_CUA_LENH[lenh]
    kq = may.chay(lenh, **cua_so)
    assert kq.returncode == 0 and kq.stdout.endswith(f"HOÀN TẤT: trang web đang chạy trọn bản {may.sha[ban]}\n"), _ra(kq)
    assert may.trang_thai() == may.tron_ban(ban), _ra(kq)
    chua_thay = may.chua_thay_chay_lien()
    assert not chua_thay, f"báo xong mà chưa thấy {chua_thay} chạy liền đủ {may.steady} giây từ lần khởi động lại gần nhất:\n{_ra(kq)}"
    return kq


def _phai_dung_khi_chua_doi_gi(may: _MayGia, vi: str, *lenh: str, **cua_so: str) -> subprocess.CompletedProcess:
    dau = may.goc / "ops" / "last-switch"
    truoc, luot_truoc = may.trang_thai(), dau.is_file() and _doc(dau)
    kq = may.chay(*lenh, **cua_so)
    assert kq.returncode != 0 and vi in kq.stderr and "Lượt này CHƯA đổi gì." in kq.stderr, _ra(kq)
    assert may.trang_thai() == truoc, f"báo CHƯA đổi gì mà máy đã đổi:\n{_ra(kq)}"
    assert (dau.is_file() and _doc(dau)) == luot_truoc, f"lượt bị từ chối mà vẫn thành lượt gần nhất:\n{_ra(kq)}"
    assert not [g for g in may.goi if "apply" in g or "restart" in g], may.goi
    return kq


_can_bash_va_git = pytest.mark.skipif(
    _BASH is None or shutil.which("sha256sum") is None or shutil.which("git") is None,
    reason="cần bash, `sha256sum` và git thật để thi hành scripts/rollback-keep-data.sh",
)


def test_doi_ban_chu_bao_xong_khong_trung_loi_script_con_nao():
    """Người trực tìm đúng MỘT chữ để biết đã xong, trong khi script con in `ĐẠT` ngay giữa chừng."""
    for ten in ("rollback-preflight.sh", "rollback-up.sh", "nginx-apply.sh", "nginx-verify.sh", "nginx-anh-nen.sh"):
        than = _doc(_GOC / "scripts" / ten)
        assert "HOÀN TẤT" not in than, ten
        assert _LOI_DAT_GIUA_CHUNG.get(ten, "") in than, f"bản giả của {ten} không còn nói đúng lời bản thật"


@_can_bash_va_git
@pytest.mark.parametrize("chung_nginx", [False, True], ids=["hai-anh-nginx", "chung-anh-nginx"])
def test_doi_ban_ve_tron_ban_cu_roi_ve_tron_ban_moi(tmp_path, chung_nginx):
    may = _MayGia(tmp_path, chung_nginx=chung_nginx)
    for lenh, ban in _BAN_CUA_LENH.items():
        _phai_dat(may, lenh)
        # Ảnh nền nginx phải có trước khi thay ứng dụng: thiếu mà tới bước nginx mới biết thì trang web đã mất. nginx được khởi
        # động lại ngay sau khi ứng dụng đổi địa chỉ, không đợi tới bước nginx. Rời bản mới thì so cả ảnh nginx của nó trước khi giữ.
        assert may.goi == ["nginx-anh-nen chuan-bi toi-da-60", "so-anh-nginx moi-nginx"] * (lenh == "to-old") + [
            "preflight", "rollback-up plan", "nginx-anh-nen chuan-bi", f"so-anh-nginx {may.anh[ban]['nginx']}",
            "rollback-up apply --no-deps", "docker restart cid-nginx",
            f"nginx-apply nginx-test.local ghim={may.anh[ban]['nginx']}", "rollback-up apply --no-deps"]
        _phai_dat(may, lenh)
        assert may.goi == [], "máy đã ở đúng bản ấy thì chạy lại không được đụng container nào"


# Mỗi biến đổi được cách script con chạy: tệp compose / tệp env khác, cụm khác, ảnh nginx khác, thư mục tài sản khác.
_BIEN_CHEN_NGANG = ("QLTS_COMPOSE_EXTRA", "QLTS_COMPOSE_ENV_FILE", "QLTS_ENV_FILE", "COMPOSE_PROJECT_NAME", "GIT_DIR",
                    "QLTS_NGINX_ANH_GHIM", "QLTS_NGINX_DOCKERFILE", "QLTS_ROLLBACK_OPS_DIR", "RUN_MIGRATIONS_ON_STARTUP")
_BIEN_CUA_SCRIPT = ("ACTION", "OPS", "MARKER", "OLD_TAG", "OLD_MANIFEST", "APP_SERVICES", "OLD_SHA", "NEW_SHA", "NEW_TAG", "NEW_MANIFEST")


@_can_bash_va_git
@pytest.mark.parametrize("cua_so, env_them", [
    # Biến đánh dấu của chính script cũng còn sót được, từ một lượt chạy tay để gỡ lỗi.
    pytest.param({**dict.fromkeys(_BIEN_CHEN_NGANG, "sot-lai"), "QLTS_KEEP_DATA_RUN": "1-1"}, "", id="cua-so-lenh-con-bien-cu"),
    pytest.param({}, "".join(f"{b}=sot-lai\n" for b in (*_BIEN_CHEN_NGANG[:-1], *_BIEN_CUA_SCRIPT)), id="tep-env-trung-ten-bien"),
    # Compose nhận giá trị có dấu cách không bọc nháy, bash thì báo lỗi ở đúng dòng ấy; `$CHUA_DAT` thì làm `set -u` dừng.
    pytest.param({}, "TEN_HIEN_THI=Phòng Tuyển sinh\nLAY_TU=$CHUA_DAT\n", id="tep-env-co-dong-bash-bao-loi"),
])
def test_doi_ban_khong_de_bien_la_toi_tay_script_con(tmp_path, cua_so, env_them):
    may = _MayGia(tmp_path)
    _ghi_tep(may.env, _doc(may.env) + env_them)
    kq = may.chay("to-old", **cua_so)
    assert kq.returncode == 0 and len(may.goi) == 10, f"{may.goi}\n{_ra(kq)}"
    assert not [g for g in may.goi if "SÓT:" in g], may.goi


_CHO_DUNG_DO = [
    pytest.param("tao-backend", "chet", False, id="tat-may-khi-backend-moi-tao-chua-chay"),
    pytest.param("tao-nginx", "chet", False, id="tat-may-khi-nginx-moi-tao-chua-chay"),
    pytest.param("thay-backend", "chet", False, id="tat-may-khi-moi-thay-backend"),
    pytest.param("thay-backend", "do", False, id="do-khi-moi-thay-backend"),
    pytest.param("thay-frontend", "chet", False, id="tat-may-khi-vua-thay-xong-ung-dung"),
    pytest.param("nginx-truoc", "do", False, id="do-truoc-khi-thay-nginx"),
    pytest.param("nginx-sau", "chet", False, id="tat-may-khi-vua-thay-nginx"),
    pytest.param("ghi-marker-2", "do", False, id="do-khi-ghi-marker"),
    pytest.param("marker-chua-ghi", "", False, id="ghi-marker-tra-0-ma-khong-ghi"),
    *(pytest.param(f"{loi}-{trang}", "", False, id=f"trang-{trang}-{loi}") for loi in ("502", "dut") for trang in ("health", "login")),
    # Hai bản chung một ảnh nginx: ngay lần `apply` đầu cả năm ảnh đã khớp bản đích, marker của bản đang rời bị ghi đè.
    pytest.param("ghi-marker", "chet", True, id="chung-anh-nginx-tat-may-khi-sap-de-marker"),
    pytest.param("nginx-truoc", "do", True, id="chung-anh-nginx-do-khi-marker-da-bi-de"),
    pytest.param("502-login", "", True, id="chung-anh-nginx-trang-login-502"),
]


@_can_bash_va_git
@pytest.mark.parametrize("tiep", ["to-old", "to-new"])
@pytest.mark.parametrize("dang_lam", ["to-old", "to-new"])
@pytest.mark.parametrize("cho, cach, chung_nginx", _CHO_DUNG_DO)
def test_doi_ban_dung_do_o_dau_cung_chay_lai_duoc_ve_tron_mot_ban(tmp_path, cho, cach, chung_nginx, dang_lam, tiep):
    may = _MayGia(tmp_path, chung_nginx=chung_nginx)
    if dang_lam == "to-new":
        _phai_dat(may, "to-old")
    may.hong(cho, cach)
    kq = may.chay(dang_lam)
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout, f"chưa xong mà báo xong:\n{_ra(kq)}"
    assert cach.startswith("chet") or "CHƯA XONG" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, tiep)


@_can_bash_va_git
def test_doi_ban_marker_giu_ma_container_cu_van_la_tron_ban(tmp_path):
    """Gạt cần đóng băng tuyển sinh là dựng lại backend bằng chính ảnh ấy: marker giữ mã container cũ. Step 3b của deploy.sh vẫn
    nhận marker ấy (test_deploy_startup_gates.py, bảng `_MARKER_DOI_CHIEU`), nên ở đây cũng không được từ chối."""
    may = _MayGia(tmp_path)
    _ghi_tep(may.marker, _doc(may.marker).replace("\tcid-backend\n", "\tcid-da-bi-thay\n"))
    _phai_dat(may, "to-new")
    assert may.goi == [], may.goi


@_can_bash_va_git
@pytest.mark.parametrize("cho, cach", [
    *((cho, "treo") for cho in ("preflight", "dang-lap", "anh-nen", "so-anh-cu-nginx", "truoc-up", "thay-frontend", "nginx-truoc", "truoc-up-2")),
    ("dung-nginx", "treo"), ("thay-frontend", "li")])
def test_doi_ban_buoc_nao_treo_cung_tu_dung_roi_chay_lai_duoc(tmp_path, cho, cach):
    may = _MayGia(tmp_path, STEP_LIMIT=3, STEP_GRACE=2)
    may.hong(cho, cach)
    if cho == "dung-nginx":
        may.go_anh("moi", "nginx")
    kq = may.chay("to-old")
    assert kq.returncode != 0 and "Quá 3 giây mà chưa xong" in kq.stderr and "HOÀN TẤT" not in kq.stdout, _ra(kq)
    may.het_hong()
    may.dat_script()
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_docker_khong_tra_loi_thi_noi_dung_ten_benh(tmp_path):
    """Khác hẳn "sai cụm": người trực phải đi xem dịch vụ Docker, không phải đi tìm biến môi trường."""
    may = _MayGia(tmp_path, DOCKER_LIMIT=1)
    may.hong("docker", "treo")
    kq = _phai_dung_khi_chua_doi_gi(may, "không trả lời trong 1 giây", "to-old")
    assert "không thấy container postgres" not in kq.stderr, _ra(kq)


def test_doi_ban_moi_lenh_docker_va_script_con_deu_co_han():
    """Một lệnh không có hạn là đủ để khoá kẹt mãi: nó treo, script bị giết, và không lượt nào sau đó chạy được."""
    dong = [d.strip() for d in _doc(_GOC / "scripts" / "rollback-keep-data.sh").splitlines()]
    dong = [d for d in dong if d and not d.startswith("#")]
    assert 'docker() { timeout -k 5 "$DOCKER_LIMIT" docker "$@" < /dev/null; }' in dong, "không còn hàm canh giờ che lệnh docker"
    assert not [d for d in dong if re.search(r"\b(command|env|exec|timeout)\b[^|;&]*\bdocker\b", d) and not d.startswith("docker() {")]
    con = [d for d in dong if re.search(r"\bbash \S*scripts/", d) and "cách dùng" not in d]
    assert len(con) == 9 and all(re.search(r"\bstep bash \S*scripts/", d) for d in con), con


_can_khoa_that = pytest.mark.skipif(
    sys.platform != "linux" or _BASH is None or shutil.which("flock") is None or shutil.which("ps") is None,
    reason="cần `flock` thật và /proc của Linux",
)


def _doi(dieu_kien, giay: float) -> None:
    het = time.monotonic() + giay
    while not dieu_kien():
        assert time.monotonic() < het, f"đợi {giay} giây mà chưa xong"
        time.sleep(0.1)


def _doc_het(fd: int) -> str:
    ra = b""
    with contextlib.suppress(OSError):  # không còn tiến trình nào ở đầu kia thì Linux trả EIO
        while khuc := os.read(fd, 65536):
            ra += khuc
    os.close(fd)
    return ra.decode("utf-8", "replace")


def _dang_giu_khoa(may: _MayGia) -> list[list[str]]:
    """Dòng lệnh của từng tiến trình đang mở tệp khoá."""
    ra = []
    for fd in Path("/proc").glob("[0-9]*/fd/*"):
        with contextlib.suppress(OSError):  # tiến trình thoát trong lúc đang đọc
            if os.readlink(fd) == str(may.goc / "khoa"):
                ra.append((fd.parent.parent / "cmdline").read_text(encoding="utf-8").split("\0"))
    return ra


def _chay_toi_luc_treo(may: _MayGia, cach: str = "treo", qua_tee: bool = False) -> tuple[subprocess.Popen, int]:
    """`to-old` treo ở chỗ vừa thay backend, còn giữ khoá. Đợi thấy chính lệnh `sleep 300` ấy: gửi tín hiệu sớm hơn thì nó chưa kịp
    thành "không chịu dừng"."""
    may.hong("thay-backend", cach)
    tien_trinh, ban_phim = may.chay_trong_cua_so("to-old", qua_tee)
    ngu = "3" if cach == "cham" else "300"
    _doi(lambda: [ngu] in [lenh[1:2] for lenh in _dang_giu_khoa(may)], 40)
    return tien_trinh, ban_phim


@_can_khoa_that
@pytest.mark.parametrize("cach, rot_mang", [
    ("cham", False), ("treo", False), ("treo", True), ("li", False), ("chau-li", False), ("chau-li-nhom-rieng", False)],
    ids=["dang-lam-do", "treo", "treo-rot-mang", "khong-chiu-dung", "docker-khong-chiu-dung", "docker-khong-chiu-dung-nhom-rieng"])
def test_doi_ban_script_chet_ma_buoc_cuoi_con_giu_khoa_thi_luot_sau_tu_don_roi_di_tiep(tmp_path, cach, rot_mang):
    """Chỉ script chết; bước cuối của nó còn giữ khoá qua fd 9. Đang làm dở thì đợi, treo thì bảo dừng, không chịu dừng thì giết;
    và chỉ đụng tới tiến trình của lượt đã chết."""
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50, STEP_GRACE=6)
    luot_truoc, ban_phim = _chay_toi_luc_treo(may, cach)
    dau = _doc(tmp_path / "dau.log").splitlines()[-1]
    assert dau.startswith(f"{luot_truoc.pid}-"), dau
    if rot_mang:
        os.close(ban_phim)
    else:
        luot_truoc.kill()
    assert luot_truoc.wait(10) == -(signal.SIGHUP if rot_mang else signal.SIGKILL)
    may.het_hong()
    # Ba người ngoài: không mang dấu nào; một lượt SAU được cấp lại đúng số PID của lượt đã chết; dấu chỉ trùng phần đầu.
    khac_dau = [{}, {"QLTS_KEEP_DATA_RUN": f"{luot_truoc.pid}-1"}, {"QLTS_KEEP_DATA_RUN": f"{dau}0"}]
    nguoi_ngoai = [subprocess.Popen(["timeout", "90", "sleep", "90"], env={**os.environ, **bien}) for bien in khac_dau]
    try:
        kq = _phai_dat(may, "to-new")
        song = [p.poll() is None for p in nguoi_ngoai]
    finally:
        for p in nguoi_ngoai:
            p.terminate()
            p.wait(10)
    assert re.search(r"^ *\d+ +[\d:]+ timeout .* bash scripts/rollback-up\.sh apply --no-deps$", kq.stderr, re.M), _ra(kq)
    assert song == [True, True, True], "dừng nhầm tiến trình không thuộc lượt đã chết"
    dau_vet = {ten for ten in ("tu-xong", "da-don-dep") if (tmp_path / "may" / ten).exists()}
    assert dau_vet == {"cham": {"tu-xong"}, "treo": {"da-don-dep"}}.get(cach, set()), _ra(kq)
    if not rot_mang:
        os.close(ban_phim)


@_can_bash_va_git
def test_doi_ban_moi_luot_mang_mot_dau_rieng(tmp_path):
    """PID được cấp lại, nên riêng nó chưa nhận ra được một lượt."""
    may = _MayGia(tmp_path)
    dau = []
    for lenh in ("to-old", "to-new"):
        _phai_dat(may, lenh)
        (mot_dau,) = set(_doc(tmp_path / "dau.log").splitlines())
        dau.append(re.fullmatch(rf"{_doc(tmp_path / 'may' / 'pid').strip()}-(\d{{16,}})", mot_dau))
        (tmp_path / "dau.log").unlink()
    assert all(dau) and dau[0][1] != dau[1][1], dau


@_can_khoa_that
def test_doi_ban_da_dung_buoc_cua_luot_truoc_roi_do_thi_khong_noi_la_chua_doi_gi(tmp_path):
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50, STEP_GRACE=1)
    luot_truoc, ban_phim = _chay_toi_luc_treo(may, "chau-li")
    luot_truoc.kill()
    luot_truoc.wait(10)
    may.hong("sai-cum")
    kq = may.chay("to-new")
    os.close(ban_phim)
    assert kq.returncode != 0 and "không thấy container postgres" in kq.stderr and may.khoa_ranh(), _ra(kq)
    assert "CHƯA XONG: máy có thể đang ở giữa hai bản" in kq.stderr, _ra(kq)


@_can_khoa_that
def test_doi_ban_quen_export_tag_thi_khong_dung_buoc_dang_chay_cua_luot_truoc(tmp_path):
    """Rớt mạng rồi mở cửa sổ mới: gõ lại lệnh mà quên export. Bước cuối của lượt trước có thể đang tự làm xong, đừng cắt ngang nó."""
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50, STEP_GRACE=1)
    luot_truoc, ban_phim = _chay_toi_luc_treo(may)
    luot_truoc.kill()
    luot_truoc.wait(10)
    truoc = _dang_giu_khoa(may)
    _phai_dung_khi_chua_doi_gi(may, "chưa export QLTS_ROLLBACK_TAG", "to-old", QLTS_ROLLBACK_TAG="")
    con_nguyen = truoc and _dang_giu_khoa(may) == truoc
    may.het_hong()
    _phai_dat(may, "to-old")
    os.close(ban_phim)
    assert con_nguyen, "đã đụng tới bước còn chạy của lượt trước"


@_can_khoa_that
def test_doi_ban_khong_gui_tin_hieu_theo_so_tien_trinh_da_cu(tmp_path):
    """Giữa lúc liệt kê và lúc gửi, tiến trình thoát và số của nó được cấp cho một lệnh khác."""
    ham = re.search(r"^signal_run\(\) \{\n.*?^\}\n", _doc(_GOC / "scripts" / "rollback-keep-data.sh"), re.M | re.S)
    assert ham, "script không còn hàm signal_run"
    with subprocess.Popen(["sleep", "60"]) as nguoi_la:
        _ghi_tep(tmp_path / "gui.sh", f"""set -euo pipefail
{ham[0]}
grep() {{ if [ "$1" = -lszxE ]; then echo /proc/{nguoi_la.pid}/environ; else command grep "$@"; fi; }}
signal_run 999999999-1 KILL
echo da-gui
""")
        kq = subprocess.run([_BASH, (tmp_path / "gui.sh").as_posix()], capture_output=True, text=True, timeout=30)
        time.sleep(0.5)
        song = nguoi_la.poll() is None
        nguoi_la.kill()
    assert kq.stdout == "da-gui\n" and song, _ra(kq)


@_can_khoa_that
@pytest.mark.parametrize("chau", ["chau-li", "chau-li-nhom-rieng"])
@pytest.mark.parametrize("cach", ["ctrl-c", "het-han"])
def test_doi_ban_lenh_docker_khong_chiu_dung_ma_script_con_song_thi_no_tu_don(tmp_path, cach, chau):
    """Dấu nhắc đã trở lại thì không còn gì của lượt ấy giữ khoá, kể cả lệnh nằm trong một nhóm tiến trình riêng."""
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50 if cach == "ctrl-c" else 3, STEP_GRACE=5)
    dang_chay, ban_phim = _chay_toi_luc_treo(may, chau)
    if cach == "ctrl-c":
        os.write(ban_phim, b"\x03")
    assert dang_chay.wait(15) == (130 if cach == "ctrl-c" else 1)
    _doi(may.khoa_ranh, 2)
    assert "CHƯA XONG" in _doc_het(ban_phim)
    may.het_hong()
    may.dat_script()
    _phai_dat(may, "to-old")


@_can_khoa_that
@pytest.mark.parametrize("cach", ["ctrl-c", "kill-script"])
def test_doi_ban_dang_chay_thi_luot_khac_phai_cho_con_ctrl_c_thi_dung_ngay(tmp_path, cach):
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50, STEP_GRACE=5)
    dang_chay, ban_phim = _chay_toi_luc_treo(may)
    kq = _phai_dung_khi_chua_doi_gi(may, "một lượt đổi bản khác đang chạy", "to-new")
    assert "kill" not in kq.stderr, f"xui giết một lượt đang chạy:\n{_ra(kq)}"
    if cach == "ctrl-c":
        os.write(ban_phim, b"\x03")
    else:
        dang_chay.terminate()
    assert dang_chay.wait(15) == 130
    assert may.khoa_ranh(), "script đã thoát mà bước cuối của nó còn giữ khoá"
    assert may.trang_thai()["marker"] is None, "script con bị dừng hẳn khi chưa kịp vô hiệu marker cũ"
    assert "CHƯA XONG" in _doc_het(ban_phim)
    may.het_hong()
    _phai_dat(may, "to-old")


@_can_khoa_that
def test_doi_ban_ctrl_c_khi_dau_ra_qua_tee_van_dung_han_buoc_dang_chay(tmp_path):
    """Ctrl-C giết cả `tee`, nên câu báo đầu tiên của script ghi vào một ống đã vỡ. Chết ở đó thì dấu nhắc trở lại trong khi bước đang
    chạy còn đổi container. Script con cũng ghi vào ống ấy nên có thể chết trước khi kịp đổi tên marker, như lúc tắt máy."""
    may = _MayGia(tmp_path, khoa_that=True, STEP_LIMIT=50, STEP_GRACE=5)
    dang_chay, ban_phim = _chay_toi_luc_treo(may, qua_tee=True)
    # Ctrl-C tới cả hai cùng lúc, bên nào chết trước là may rủi: cho `tee` chết hẳn trước, là ca khó.
    tee = ["-s", str(dang_chay.pid), "-x", "tee"]
    subprocess.run(["pkill", "-KILL", *tee], check=True)
    _doi(lambda: subprocess.run(["pgrep", *tee], capture_output=True).returncode == 1, 10)
    os.write(ban_phim, b"\x03")
    dang_chay.wait(15)
    assert may.khoa_ranh(), "dấu nhắc đã trở lại mà bước đang chạy còn giữ khoá"
    os.close(ban_phim)
    may.het_hong()
    _phai_dat(may, "to-old")


@_can_khoa_that
def test_doi_ban_khoa_do_lenh_khac_giu_thi_chi_bao_cho(tmp_path):
    """Lượt deploy cũng có tiến trình `timeout`. Coi nó là bước cuối của một lượt đã chết thì script tự cắt ngang một lượt deploy."""
    may = _MayGia(tmp_path, khoa_that=True, STEP_GRACE=1)
    with subprocess.Popen(["flock", str(tmp_path / "khoa"), "timeout", "50", "sleep", "50"], start_new_session=True) as deploy:
        _doi(lambda: not may.khoa_ranh(), 10)
        kq = _phai_dung_khi_chua_doi_gi(may, "đang có lượt deploy hoặc một lệnh vận hành khác", "to-old")
        con_song = deploy.poll() is None and not may.khoa_ranh()
        os.killpg(deploy.pid, signal.SIGKILL)
        subprocess.run(["pkill", "-KILL", "-s", str(deploy.pid)], check=False)
    assert "timeout 50 sleep 50" in kq.stderr and "kill" not in kq.stderr and con_song, _ra(kq)


@_can_khoa_that
def test_doi_ban_chinh_cua_so_lenh_dang_giu_khoa_thi_noi_cach_nha(tmp_path):
    """Đã gõ dòng giữ khoá của §8.1 rồi đổi ý sang §8.5: bảo chờ thì chờ mãi."""
    _MayGia(tmp_path, khoa_that=True)
    kq = subprocess.run(
        [_BASH, "-c", 'exec 9>> khoa && flock -n 9; bash chay.sh to-old; echo "lan-1=$?"; exec 9>&-; bash chay.sh to-old; echo "lan-2=$?"'],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120, env={**os.environ, "QLTS_ROLLBACK_TAG": _TAG_LUI})
    assert re.findall(r"^lan-\d=\d+$", kq.stdout, re.M) == ["lan-1=1", "lan-2=0"], _ra(kq)
    assert "chính cửa sổ lệnh này đang giữ khoá" in kq.stderr and "`exec 9>&-`" in kq.stderr and "Chờ nó xong" not in kq.stderr, _ra(kq)


@_can_bash_va_git
def test_doi_ban_dung_ban_ma_trang_web_hong_thi_sua_chu_khong_bao_dat(tmp_path):
    """Marker và năm ảnh đều đúng, nhưng nginx còn giữ địa chỉ cũ nên người dùng gặp 502."""
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    (tmp_path / "may" / "nginx-biet-dia-chi").unlink()
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_backend_ban_cu_chua_tat_migration_thi_dung_lai_no(tmp_path):
    """Lượt deploy bản mới đỏ sau bước migration: năm container và marker còn nguyên bản cũ, trang web vào được, nhưng lược đồ đã
    mới và cờ nướng trong backend là `true`. Lần khởi động lại kế tiếp, vì bất cứ lý do gì, là nó dừng hẳn."""
    may = _MayGia(tmp_path)
    may.dat_container("cu", *_NAM_DICH_VU)
    may.ghi_marker("cu")
    assert may.trang_thai() == {**may.tron_ban("cu"), "co_trong_backend": "true"}, "tiền đề sai"
    may.hong("co-khong-doi")
    kq = may.chay("to-old")
    assert kq.returncode != 0 and "RUN_MIGRATIONS_ON_STARTUP chưa phải false" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("co", ["true", "false"])
def test_doi_ban_o_tron_ban_moi_thi_co_nao_cung_de_yen(tmp_path, co):
    """`false` là sau cold cutover hay sau một lượt `to-new`. Lược đồ đã ở mốc của bản mới, dựng lại backend chỉ làm mất trang web."""
    may = _MayGia(tmp_path)
    may.dat_co(co)
    _phai_dat(may, "to-new")
    assert may.goi == [] and _doc(tmp_path / "may" / "co").strip() == co, may.goi


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_da_o_tron_ban_van_bo_container_tao_do(tmp_path, lenh):
    """Tắt máy ngay sau khi Compose tạo container mới: bản đang chạy còn đủ, nên không có gì phải đổi. Để container ấy nằm
    lại thì lượt deploy sau đỏ."""
    may = _MayGia(tmp_path)
    if lenh == "to-old":
        _phai_dat(may, "to-old")
    truoc = may.trang_thai()["container"]
    _ghi_tep(tmp_path / "may" / "do-dang", "backend\nnginx\n")
    kq = may.chay(lenh)
    assert kq.returncode == 0 and may.goi == [], f"{may.goi}\n{_ra(kq)}"
    sau = may.trang_thai()
    assert sau["do_dang"] == [] and sau["container"] == truoc, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("cho, vi, con_lai", [
    pytest.param("truoc-up", "giả: truoc-up đỏ", [], id="bo-xong-roi-moi-do"),
    # `docker rm` nhận nhiều container: đỏ ở một cái thì cái khác có thể đã bị xoá.
    pytest.param("bo-tao-do", "không bỏ được container tạo dở", ["backend"], id="docker-tu-choi-xoa"),
])
def test_doi_ban_da_bo_container_tao_do_roi_do_thi_khong_noi_la_chua_doi_gi(tmp_path, cho, vi, con_lai):
    may = _MayGia(tmp_path)
    _ghi_tep(tmp_path / "may" / "do-dang", "backend\n")
    may.hong(cho, "do")
    kq = may.chay("to-old")
    assert kq.returncode != 0 and vi in kq.stderr and may.trang_thai()["do_dang"] == con_lai, _ra(kq)
    assert "CHƯA XONG" in kq.stderr and "CHƯA đổi gì" not in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_do_truoc_khi_thay_gi_thi_container_da_dung_con_nguyen(tmp_path):
    """Sau một migration đỏ, deploy.sh để ba dịch vụ NẰM DỪNG, và muốn đi tiếp thì nó đòi gặp lại đúng ba container ấy."""
    may = _MayGia(tmp_path)
    may.ghi_marker("cu")
    may.dat_container("cu", "frontend", "nginx")
    may.dat_container("cu", "backend", "celery-beat", "celery-worker", trang_thai="exited")
    may.hong("truoc-up", "do")
    truoc = may.trang_thai()["container"]
    kq = may.chay("to-old")
    assert kq.returncode != 0 and may.trang_thai()["container"] == truoc, _ra(kq)
    may.het_hong()
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_khong_con_container_nginx_nao_van_nhan_ra_cum(tmp_path, lenh):
    may = _MayGia(tmp_path)
    may.gan_tag("qlts-nginx:latest", "moi", "nginx")
    _ghi_tep(tmp_path / "may" / "nginx", "khong-co\n")
    _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_ban_cu_khong_len_noi_thi_ve_lai_duoc_ban_moi(tmp_path):
    may = _MayGia(tmp_path)
    may.hong("ban-cu")
    for _lan in range(2):
        kq = may.chay("to-old")
        assert kq.returncode != 0 and may.trang_thai()["container"]["backend"].startswith("restarting"), _ra(kq)
        assert "muốn ở bản mới thì chạy to-new. CSDL đã khôi phục theo §8.1 thì chỉ còn to-old." in kq.stderr, _ra(kq)
        assert "Không giữ được" not in kq.stderr, _ra(kq)
    _phai_dat(may, "to-new")


@_can_bash_va_git
def test_doi_ban_deploy_do_giua_chung_thi_chi_ve_duoc_ban_cu(tmp_path):
    """Bản mới chưa lên trọn lần nào: marker còn ghi bản cũ, backend đã là ảnh mới."""
    may = _MayGia(tmp_path)
    may.dat_container("cu", "celery-beat", "celery-worker", "frontend", "nginx")
    may.ghi_marker("cu")
    _phai_dung_khi_chua_doi_gi(may, f"chưa lần nào giữ được ảnh của bản mới {may.sha['moi']}", "to-new")
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_khong_giu_duoc_ban_moi_thi_bao_truoc_va_khong_xui_chay_to_new(tmp_path):
    """Lượt deploy thay xong cả năm container rồi mới đỏ: bản mới đang chạy, marker còn ghi bản cũ. Bản cũ lại không lên nổi."""
    may = _MayGia(tmp_path)
    may.ghi_marker("cu")
    may.hong("ban-cu")
    kq = may.chay("to-old")
    assert kq.returncode != 0 and "Không giữ được ảnh của bản mới" in kq.stderr, _ra(kq)
    assert "Từ đây chỉ chạy được to-old" in kq.stderr and "chạy to-new" not in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, "to-old")


_CSDL_KHONG_DAP = pytest.mark.parametrize("dich_vu, dap", [
    pytest.param("postgres", "", id="postgres-treo"), pytest.param("redis", "", id="redis-treo"),
    pytest.param("redis", "LOADING Redis is loading the dataset in memory", id="redis-dang-nap-du-lieu")])


@_can_bash_va_git
@pytest.mark.parametrize("truoc, lenh", [([], "to-old"), (["to-old"], "to-new"), ([], "to-new")], ids=["to-old", "to-new", "da-o-tron-ban"])
def test_doi_ban_csdl_dang_dung_thi_bat_lai_dung_container_ay(tmp_path, truoc, lenh):
    """`/health` không hỏi CSDL, nên năm dịch vụ ở trọn bản và trang web vào được chưa nói lên là CSDL đang chạy."""
    may = _MayGia(tmp_path, DB_LIMIT=30)
    for lenh_truoc in truoc:
        _phai_dat(may, lenh_truoc)
    for s in _HAI_CSDL:
        _ghi_tep(tmp_path / "may" / s, "exited goc\n")
    _phai_dat(may, lenh)


@_can_bash_va_git
@_CSDL_KHONG_DAP
def test_doi_ban_csdl_chay_ma_khong_tra_loi_duoc_thi_dung_khi_chua_doi_gi(tmp_path, dich_vu, dap):
    may = _MayGia(tmp_path, DB_LIMIT=2)
    may.hong(f"khong-khoe-{dich_vu}", dap)
    _phai_dung_khi_chua_doi_gi(may, f"đợi 2 giây mà {dich_vu} không trả lời được", "to-old")
    may.het_hong()
    may.dat_script()
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("lenh, dang_dung, cho, cach, vi, da_bat", [
    pytest.param("to-old", _HAI_CSDL, "doc-moc", "do", "không đọc được mốc lược đồ của CSDL", "postgres redis", id="ca-hai-roi-khong-doc-duoc-moc"),
    pytest.param("to-new", ["redis"], "doc-moc", "do", "không đọc được mốc lược đồ của CSDL", "redis", id="dang-o-tron-ban-chi-redis-dung"),
    pytest.param("to-old", ["postgres"], "khong-khoe-postgres", "", "postgres không trả lời được", "postgres", id="bat-roi-ma-khong-khoe"),
    pytest.param("to-old", _HAI_CSDL, "bat-redis", "do", "không bật lại được container redis", "postgres redis", id="bat-cai-sau-thi-do"),
])
def test_doi_ban_da_bat_lai_csdl_roi_moi_do_thi_cau_ket_noi_ro_dieu_ay(tmp_path, lenh, dang_dung, cho, cach, vi, da_bat):
    """Chưa đổi bản nào, nhưng máy không còn như trước lượt này: câu kết phải nói đủ cả hai, và đừng xui chạy `to-new` hay `to-old`."""
    may = _MayGia(tmp_path, DB_LIMIT=2 if cho == "khong-khoe-postgres" else 60)
    for s in dang_dung:
        _ghi_tep(tmp_path / "may" / s, "exited goc\n")
    may.hong(cho, cach)
    truoc = may.trang_thai()
    kq = may.chay(lenh)
    assert kq.returncode != 0 and vi in kq.stderr, _ra(kq)
    assert kq.stderr.endswith(f"\nLượt này CHƯA đổi bản nào, chỉ ra lệnh bật lại container đang dừng: {da_bat}.\n"), _ra(kq)
    assert "CHƯA đổi gì" not in kq.stderr and "CHƯA XONG" not in kq.stderr, _ra(kq)
    assert {**may.trang_thai(), "csdl": 0} == {**truoc, "csdl": 0}, _ra(kq)
    may.het_hong()
    may.dat_script()
    _phai_dat(may, lenh)


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_thieu_container_redis_thi_dung_som_va_in_lenh_tao_lai_no(tmp_path, lenh):
    may, redis = _MayGia(tmp_path), tmp_path / "may" / "redis"
    _ghi_tep(redis, "khong-co\n")
    kq = _phai_dung_khi_chua_doi_gi(may, "không có container redis", lenh)
    assert may.goi == [], f"phải biết trước các bước tốn thời gian: {may.goi}"
    tao_lai = re.search(r"(?m)^\(cd .* redis\)$", kq.stderr)
    assert tao_lai, _ra(kq)
    subprocess.run([_BASH, "-c", f'PATH="$(cd bin && pwd):$PATH"\n{tao_lai[0]}'], cwd=str(tmp_path), timeout=30, check=True)
    assert _doc(redis) == "running tao-moi\n", "chạy đúng lệnh vừa in ra mà vẫn chưa có container redis"
    _ghi_tep(redis, "running goc\n")  # người trực đã tạo: từ đây nó là container của máy
    _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_chi_con_container_postgres_cua_lenh_chay_mot_lan_thi_dung(tmp_path):
    """Nó cũng mang tên dịch vụ ấy, mà ứng dụng không nối tới nó. Đừng xúi tạo lại postgres: hai postgres cùng ghi một volume là hỏng CSDL."""
    may = _MayGia(tmp_path)
    _ghi_tep(tmp_path / "may" / "postgres", "khong-co\n")
    _ghi_tep(tmp_path / "may" / "mot-lan-postgres", "")
    kq = _phai_dung_khi_chua_doi_gi(may, "không có container postgres, chỉ có container của một lệnh chạy một lần", "to-old")
    assert may.goi == [] and "up -d" not in kq.stderr, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("cha", ['"moc_cu"', "'moc_cu'", '("moc_khac", "moc_cu")', '(\n    "moc_khac",\n    "moc_khac_2",\n    "moc_cu",\n)'],
                         ids=["nhay-kep", "nhay-don", "hai-cha", "ba-cha-moi-cha-mot-dong"])
def test_doi_ban_csdl_da_khoi_phuc_tu_ban_sao_cu_thi_khong_dua_ban_moi_len(tmp_path, cha):
    """§8.1 khôi phục CSDL xong rồi đứt: năm container còn nguyên bản mới, trang web vẫn trả lời. Về trọn bản cũ rồi cũng vậy, vì ảnh bản
    mới vẫn được giữ. Cả hai lúc, `to-new` là chạy mã mới trên lược đồ cũ."""
    may = _MayGia(tmp_path, cha_moi=cha)
    may.dat_moc("moc_cu")
    vi = f"CSDL đang ở mốc moc_cu, còn thiếu migration của bản {may.sha['moi']}. "
    _phai_dung_khi_chua_doi_gi(may, vi, "to-new")
    _phai_dat(may, "to-old")
    _phai_dung_khi_chua_doi_gi(may, vi, "to-new")


@_can_bash_va_git
@pytest.mark.parametrize("moc", [["moc_goc"], ["moc_la", "moc_goc"]], ids=["mot-moc", "hai-moc"])
def test_doi_ban_csdl_cu_hon_ca_ban_cu_thi_khong_ve_ban_cu(tmp_path, moc):
    may = _MayGia(tmp_path)
    may.dat_moc(*moc)
    _phai_dung_khi_chua_doi_gi(may, f"CSDL đang ở mốc {moc[-1]}, còn thiếu migration của bản {may.sha['cu']}. ", "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_migration_cua_luot_deploy_dut_con_chay_thi_cho_no_xong(tmp_path, lenh):
    """deploy.sh thoát rồi mà container alembic chạy tiếp: khoá đã nhả, ba dịch vụ còn dừng, lược đồ đang đổi dở."""
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    may.dat_container("cu", "backend", "celery-beat", "celery-worker", trang_thai="exited")
    _ghi_tep(tmp_path / "may" / "mot-lan", "running\n")
    kq = _phai_dung_khi_chua_doi_gi(may, 'backend còn lệnh chạy một lần: dcg-mig-gia: "/app/docker-entrypoint.sh bash", 3 minutes ago. ', lenh)
    assert "chờ nó xong rồi chạy lại, đừng giết nó" in kq.stderr, _ra(kq)
    _ghi_tep(tmp_path / "may" / "mot-lan", "exited\n")
    _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_marker_con_nguyen_ma_container_da_la_anh_kia_thi_khong_tin_marker(tmp_path):
    """Tắt máy ngay sau khi thay backend: marker chưa kịp bị vô hiệu, còn ghi bản mới, trang web lại vào được."""
    may = _MayGia(tmp_path)
    may.dat_container("cu", "backend")
    kq = _phai_dat(may, "to-new")
    assert may.goi, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("sua", [
    pytest.param(lambda s: s.replace("# marker-version\t2\n", ""), id="thieu-phien-ban"),
    pytest.param(lambda s: s.replace("# marker-version\t2\n", "# marker-version\t3\n"), id="phien-ban-la"),
    pytest.param(lambda s: s + re.search(r"(?m)^# deployed-sha\t.*\n", s)[0], id="hai-dong-sha"),
    pytest.param(lambda s: s + re.search(r"(?m)^backend\t.*\n", s)[0], id="hai-dong-backend"),
    pytest.param(lambda s: s + "postgres\tsha256:" + "a" * 64 + "\tcid\n", id="dich-vu-la"),
])
def test_doi_ban_marker_hong_khuon_thi_ghi_lai_chu_khong_bao_xong(tmp_path, sua):
    """Đủ SHA, đủ năm ảnh khớp container, chỉ khuôn là hỏng: báo xong thì lượt deploy bản đã sửa dừng ở Step 3b. Bảng đối chiếu với
    deploy.sh thật: test_deploy_startup_gates.py::test_marker_sha_cua_rollback_keep_data_cung_luat_voi_step_3b."""
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    _ghi_tep(may.marker, sua(_doc(may.marker)))
    _phai_dat(may, "to-old")
    assert may.goi and re.match(r"# marker-version\t2\n# deployed-sha\t\w+\n", _doc(may.marker)), _doc(may.marker)


# --- Hai bản của một tag, và giữ bản mới trước khi rời nó ---------------------------------------------------------------------
@_can_bash_va_git
@pytest.mark.parametrize("luc", ["truoc-khi-lui", "sau-khi-lui"])
def test_doi_ban_head_sang_ban_khac_van_ve_dung_hai_ban_cua_tag(tmp_path, luc):
    may = _MayGia(tmp_path)
    if luc == "truoc-khi-lui":
        may.head_sang_ban_sau()
    _phai_dat(may, "to-old")
    if luc == "sau-khi-lui":
        may.head_sang_ban_sau()
    _phai_dat(may, "to-new")
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_may_dang_o_ban_khac_hai_ban_cua_tag_thi_dung(tmp_path, lenh):
    """Người trực lấy nhầm tag của lượt deploy trước nữa. Đi tiếp thì bản đang chạy không được giữ lại, và nói `to-new` là về bản vừa
    rời thì sai."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    _ghi_tep(may.marker, _doc(may.marker).replace(may.sha["moi"], may.sha["sau"]))
    kq = _phai_dung_khi_chua_doi_gi(may, f"máy đang ở bản {may.sha['sau']}", lenh)
    assert f"pre-{may.sha['sau'][:8]}-from-" in kq.stderr, _ra(kq)


_BA_DICH_VU_GHI = ("backend", "celery-beat", "celery-worker")  # deploy.sh dừng ba dịch vụ này trước bước migration
# Dấu vết mà một lượt deploy đỏ để lại trên máy đang ở bản `ban`. Marker chỉ được ghi lại khi lượt ấy đạt.
_VET_BO_DO = {
    "do-o-migration": lambda m, ban: m.dat_container(ban, *_BA_DICH_VU_GHI, trang_thai="exited"),
    "chi-mot-dich-vu-bi-dung": lambda m, ban: m.dat_container(ban, "celery-worker", trang_thai="exited"),
    "container-moi-tao-chua-chay": lambda m, ban: _ghi_tep(m.goc / "may" / "do-dang", "frontend\n"),
    "mat-container": lambda m, ban: _ghi_tep(m.goc / "may" / "frontend", "khong-co\n"),
    "da-thay-backend": lambda m, ban: m.dat_container("dung-lai", "backend"),
    "da-thay-ca-nam": lambda m, ban: m.dat_container("dung-lai", *_NAM_DICH_VU),
    "marker-da-mat": lambda m, ban: m.marker.unlink(),
    "marker-hong-khuon": lambda m, ban: _ghi_tep(m.marker, _doc(m.marker).replace("# marker-version\t2\n", "")),
}


@_can_bash_va_git
@pytest.mark.parametrize("vet, lenh", [*((vet, "to-old") for vet in _VET_BO_DO), ("do-o-migration", "to-new")])
def test_doi_ban_luot_deploy_sau_bo_do_thi_chi_nhan_tag_cua_chinh_luot_ay(tmp_path, vet, lenh):
    """Dùng tag trước nó thì `to-old` lùi hai bản một lúc, còn `to-new` đưa lên một bản chưa chạy thử trên lược đồ mà lượt ấy đã đổi."""
    may = _MayGia(tmp_path)
    dang_chay = "moi"
    if lenh == "to-new":
        _phai_dat(may, "to-old")
        dang_chay = "cu"
    may.dat_kho_anh("cu", "moi", "dung-lai")
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_SAU_CUNG, dang_chay, "sau")
    os.utime(may.ban_ke)  # giờ sửa tệp không nói lên lượt nào sau: mỗi lượt đổi bản lại ghi vào thư mục của tag
    _VET_BO_DO[vet](may, dang_chay)
    _phai_dung_khi_chua_doi_gi(may, f"chỉ nhận tag của lượt gần nhất: {_TAG_SAU_CUNG}. ", lenh)
    _phai_dat(may, "to-old", dang_chay, QLTS_ROLLBACK_TAG=_TAG_SAU_CUNG)
    _phai_dat(may, lenh)


@_can_bash_va_git
@pytest.mark.parametrize("canh", [
    pytest.param(lambda m: None, id="dang-chay-tron"),
    pytest.param(lambda m: m.dat_container("moi", "backend", trang_thai="restarting"), id="backend-chet-lap"),
    pytest.param(lambda m: [m.dat_kho_anh("cu", "moi", "dung-lai"), m.dat_container("dung-lai", "nginx")], id="nginx-dung-lai-vi-gat-can"),
    pytest.param(lambda m: _ghi_tep(m.goc / "may" / "mot-lan", "exited\n"), id="con-container-cua-lenh-mot-lan-da-xong"),
    pytest.param(lambda m: _ghi_tep(m.goc / "may" / "cum-khac", "co\n"), id="may-con-cum-khac"),
])
def test_doi_ban_luot_deploy_sau_chua_dung_gi_toi_may_thi_tag_truoc_van_dung_duoc(tmp_path, canh):
    """Bản đang chạy hỏng, lượt deploy bản vá lại bị từ chối lúc dựng ảnh: vẫn phải lùi được ngay bằng tag của bản đang chạy."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_SAU_CUNG, "moi", "sau")
    canh(may)
    kq = _phai_dat(may, "to-old")
    assert f"Sau tag này còn lượt {_TAG_SAU_CUNG}: " in kq.stderr, "lượt sau ấy có thể đã chạy migration, người trực phải được nhắc"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
@pytest.mark.parametrize("vet", ["do-o-migration", "da-thay-ca-nam"])
def test_doi_ban_deploy_lai_dung_ban_dang_chay_ma_bo_do_thi_tag_truoc_van_dung_duoc(tmp_path, vet, lenh):
    """Tag của lượt deploy lại không dùng được, và lời từ chối nó chỉ sang tag của lượt đã đưa bản ấy lên. Tính nó là lượt gần nhất thì
    không còn tag nào dùng được."""
    may = _MayGia(tmp_path)
    may.dat_kho_anh("cu", "moi", "dung-lai")
    may.tag_lui("pre-bbbbbbbb-from-bbbbbbbb-20990102T210000Z", "moi", "moi")
    _VET_BO_DO[vet](may, "moi")
    kq = _phai_dat(may, lenh)
    assert "Sau tag này còn lượt" not in kq.stderr, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("dau", ["20990101T000000Z pre-0ccccccc-from-bbbbbbbb-20260102T210000Z\n", ""], ids=["ban-ke-da-bi-don", "tep-rong"])
def test_doi_ban_dau_cua_luot_doi_ban_truoc_khong_dung_duoc_thi_bo_qua(tmp_path, dau):
    """Đòi dùng một tag không còn trên máy thì không còn tag nào dùng được."""
    may = _MayGia(tmp_path)
    _ghi_tep(tmp_path / "ops" / "last-switch", dau)
    may.dat_container("moi", *_BA_DICH_VU_GHI, trang_thai="exited")
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_khong_ghi_duoc_luot_doi_ban_thi_dau_cua_luot_truoc_con_nguyen(tmp_path):
    """Hết đĩa đúng lúc ghi: mất dấu của lượt đang dở là lượt sau bị chỉ sang tag khác."""
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    dau = tmp_path / "ops" / "last-switch"
    _ghi_tep(dau, f"20260101T220000Z {_TAG_LUI}\n")
    may.hong("ghi-ban-ke", "do")
    _phai_dung_khi_chua_doi_gi(may, "không ghi được", "to-new")
    assert _doc(dau) == f"20260101T220000Z {_TAG_LUI}\n"


def _chay_lenh_cua_so(may, lenh: str, tag: str) -> int:
    """Chạy lệnh trích nguyên văn từ sổ, trong cửa sổ đang đặt QLTS_ROLLBACK_TAG=`tag`."""
    return subprocess.run([_BASH, "-c", lenh.replace("/opt/qlts-ops/rollback", (may.goc / "ops").as_posix())], timeout=30,
                          env={**os.environ, "QLTS_ROLLBACK_TAG": tag}).returncode


def _lenh_de_dau_cua_8_1() -> str:
    khoi = _doc(_RUNBOOK).split("\n### 8.1. ", 1)[1].split("\n# Step 3: Restore DB", 1)[0]
    lenh = re.findall(r"(?m)^echo .* > /opt/qlts-ops/rollback/last-switch$", khoi)
    assert len(lenh) == 1, "§8.1 phải để dấu cho §8.5 TRƯỚC khi khôi phục CSDL"
    return lenh[0]


def _step_3_cua_8_1() -> str:
    return "#" + _doc(_RUNBOOK).split("\n# Step 3: Restore DB", 1)[1].split("\n\n", 1)[0]


def _lenh_dau(khoi: str) -> str:
    return next(dong for dong in khoi.splitlines() if dong and not dong.startswith("#"))


def test_doi_ban_deploy_chi_dan_vao_8_1_o_buoc_tu_lay_khoa():
    """Vào §8.1 từ một bước ở giữa là thay container mà không giữ khoá. Chỉ Step 0 lấy khoá."""
    in_ra = [d.strip() for d in _doc(_DEPLOY).splitlines() if re.match(r"\s*(?:warn|error|log|cutover) ", d)]
    assert sum("§8.5" in d for d in in_ra) >= 3, "phép lọc câu in ra đã mù"
    dan = [buoc for d in in_ra for sau in d.split("§8.1")[1:] for buoc in re.findall(r"Step (\w+)", sau)[:1] or ["không nói bước nào"]]
    assert set(dan) == {"0"}, dan
    assert not [d for d in in_ra if "rollback-up.sh" in d], "rollback-up.sh không tự giữ khoá: đừng đưa thẳng lệnh ấy cho người trực"


def _step_0_cua_8_1() -> str:
    return "#" + _doc(_RUNBOOK).split("\n# Step 0: ", 1)[1].split("\n# Step 1", 1)[0]


def test_doi_ban_dong_lay_khoa_o_step_0_deploy_va_restore_db_la_mot():
    """`deploy.sh` đỏ ở migration thì người trực lấy khoá bằng dòng nó in ra, rồi chạy `restore-db.sh` ngay trong cửa sổ ấy. Ba nơi khác nhau
    là ở đâu đó giữa đường khoá bị nhả, hay không được giữ."""
    dong = _lenh_dau(_step_0_cua_8_1())
    assert dong.startswith("{ [ /proc/self/fd/9 -ef /run/lock/qlts-deploy.lock ] || exec 9>>/run/lock/qlts-deploy.lock; } && flock -n 9 || "), dong
    in_ra = [d.strip() for d in _doc(_DEPLOY).splitlines() if re.match(r"\s*warn .*flock -n 9 \|\|", d)]
    assert len(in_ra) == 1, in_ra
    cua_deploy = in_ra[0].removeprefix('warn "').removesuffix('"').strip().replace('\\"', '"').replace("$_KHOA_DEPLOY", "/run/lock/qlts-deploy.lock")
    assert [cua_deploy, *(d for d in _doc(_RESTORE_DB).splitlines() if "flock" in d)] == [dong, dong]


def _chay_khoi_step_0(goc: Path, dau: str = "", docker: str = "exit 0", khoa_ban: bool = False):
    """Chạy nguyên các lệnh của Step 0. `dau`: cửa sổ ấy đã làm gì với FD 9 trước đó."""
    _ghi_tep(goc / "khoa", "tệp khoá\n")
    _ghi_tep(goc / "tep-khac", "tệp khác\n")
    for ten, lenh in (("docker", docker), ("flock", f"exit {int(khoa_ban)}")):
        _ghi_tep(goc / "bin" / ten, f'#!/bin/bash\necho "{ten} $*" >> goi\n{lenh}\n')
        (goc / "bin" / ten).chmod(0o755)
    khoi = _step_0_cua_8_1().replace("/run/lock/qlts-deploy.lock", "khoa")
    return subprocess.run([_BASH, "-c", f'PATH="$PWD/bin:$PATH"\n{dau}\n{khoi}\n[ /proc/self/fd/9 -ef khoa ] && echo dung-tep-khoa\n'
                                        'read -r dong 2>/dev/null <&9; echo "doc: $dong"'],
                          cwd=str(goc), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)


@_can_bash_va_git
@pytest.mark.parametrize("dau, doc_duoc", [
    pytest.param("exec 9< khoa", "tệp khoá", id="dang-giu-khoa"),
    pytest.param("", "", id="chua-giu"),
    pytest.param("exec 9< tep-khac", "", id="fd-9-la-tep-khac"),
    # Tệp khoá bị xoá rồi tạo lại: bản đang mở không còn là tệp mà lượt khác sẽ khoá.
    pytest.param("exec 9< khoa; cp khoa khoa-moi; mv -f khoa-moi khoa", "", id="tep-khoa-da-bi-thay"),
])
def test_doi_ban_dong_lay_khoa_giu_nguyen_khoa_dang_co_con_lai_thi_mo_moi(tmp_path, dau, doc_duoc):
    """Mở lại tệp khoá là đóng bản đang giữ khoá: khoá nhả trong chốc lát, đủ cho một lượt khác chen vào. FD 9 ở đây mở để ĐỌC, nên bị mở
    lại bằng `>>` là thấy ngay: nó không đọc được nữa."""
    kq = _chay_khoi_step_0(tmp_path, dau)
    assert kq.returncode == 0 and "dung-tep-khoa" in kq.stdout and kq.stdout.splitlines()[-1] == f"doc: {doc_duoc}", _ra(kq)
    assert _doc(tmp_path / "goi").splitlines()[0] == "flock -n 9", "phải lấy khoá trước mọi phép đo"


@_can_bash_va_git
@pytest.mark.parametrize("docker, khoa_ban, loi", [
    pytest.param("echo dcg-mig-1: alembic upgrade head, 5 minutes ago", False, "dcg-mig-1: alembic upgrade head", id="migration-cua-luot-da-chet"),
    pytest.param("exit 1", False, "Không hỏi được Docker", id="docker-loi"),
    pytest.param("exit 0", True, "Khoá deploy đang bận", id="khoa-ban"),
])
def test_doi_ban_step_0_cua_8_1_dung_khi_chua_chac_khong_con_ai_dong_vao_csdl(tmp_path, docker, khoa_ban, loi):
    """Lượt deploy bị giết thì khoá nhả, còn lệnh alembic của nó vẫn chạy tiếp trong container riêng và đổi lược đồ sau lưng mọi phép đo."""
    kq = _chay_khoi_step_0(tmp_path, "", docker, khoa_ban)
    assert kq.returncode == 1 and loi in kq.stdout and "dung-tep-khoa" not in kq.stdout, _ra(kq)


# ---------------------------------------------------------------------------
# scripts/restore-db.sh: chạy THẬT trên một máy chủ giả có một CSDL giả
# ---------------------------------------------------------------------------
# Ba câu hỏi: có ghi nào mất mà người trực chưa được thấy không, script nói CSDL đang ra sao thì có đúng không, và mất cửa sổ ở đâu thì cửa
# sổ khác có hỏi lại được không. Kết luận đọc từ nội dung CSDL giả, không từ dòng chữ script in ra.
_RESTORE_DB = _GOC / "scripts" / "restore-db.sh"
_DUMP, _SQL = "prod_20260101_pre_cutover.dump", "backups/pre_deploy_20260101_220000.sql"
# CSDL lúc chụp bản sao, và CSDL đang có: bản mới đã thêm một bảng, một cột, sửa một dòng, thêm một dòng.
_CSDL_CU = {"alembic_version (version_num)": ["moc_cu"], "lead (id, ten, ghi_chu)": ["1\tAn\t\\N", "2\tBinh\tgoi lai"]}
_CSDL_MOI = {"alembic_version (version_num)": ["moc_moi"], "fee (id, lead_id)": ["7\t1"],
             "lead (id, ten, ghi_chu, gio_hen)": ["1\tAn\t\\N\t\\N", "2\tBinh\tda gap\t\\N", "3\tChi\t\\N\t8h"]}


def _ban_chup(csdl: dict[str, list[str]]) -> str:
    """Bản chụp dạng chữ, giữ mọi thứ mà script dựa vào: dòng COPY, dòng `\\.`, và mấy dòng cuối đúng khuôn pg_dump."""
    than = "".join(f"COPY public.{bang} FROM stdin;\n" + "".join(f"{dong}\n" for dong in cac_dong) + "\\.\n\n\n" for bang, cac_dong in csdl.items())
    return f"--\n-- PostgreSQL database dump\n--\n\n\\restrict cu\n\nSET lock_timeout = 0;\n\n{than}--\n-- PostgreSQL database dump complete\n--\n\n\\unrestrict cu\n\n"


def _doc_ban_chup(sql: str) -> dict[str, list[str]]:
    return {bang: sorted(than.splitlines()) for bang, than in re.findall(r"(?ms)^COPY public\.(.*?) FROM stdin;\n(.*?)^\\\.$", sql)}


# `gio` là đồng hồ giả, để giữ nguyên mọi hạn giờ của script mà ca vẫn chạy nhanh, và không tuỳ máy nhanh hay chậm. `docker` giả đang treo
# (mã 75) thì chỉ bị cắt ở hạn mà `timeout` nhận được, tính cả lúc nó lì với TERM; thiếu `-k` là chạy mãi.
# `phien` là phiên khôi phục còn chạy khi lệnh đã đỏ: còn bao nhiêu nhịp, rồi COMMIT, bị huỷ, một lượt khác (`khac`) ghi dấu của nó, hay
# Docker treo từ đó (`treo`). Mỗi câu SELECT là một nhịp, nên phiên ấy có thể hết đúng vào giữa hai câu.
_LENH_GIA_CSDL = {
    "bin/flock": '[ "$*" = "-n 9" ] && [ ! -e "$MAY/khoa-ban" ]',
    "bin/sleep": 'read -r g < "$MAY/gio"; echo $((g + $1)) > "$MAY/gio"',
    "bin/date": r"""read -r g < "$MAY/gio"
case "$1" in +%s) echo "$g" ;; +%s%N) echo "$g$RANDOM$RANDOM" ;; *) command -p date "$@" ;; esac""",
    "bin/timeout": r"""k=9999; [ "$1" != -k ] || { k=$2; shift 2; }
han=$1; shift; echo "$han $*" >> "$MAY/han"
CO_HAN=1 "$@"; rc=$?
[ "$rc" = 75 ] || exit "$rc"
read -r g < "$MAY/gio"; echo $((g + han + k)) > "$MAY/gio"; exit 137""",
    "bin/docker": r"""echo "$*" >> "$MAY/goi"
[ -n "$CO_HAN" ] || [[ " $* " == *" stop "* ]] || echo "$*" >> "$MAY/khong-han"
[ -f docker-compose.yml ] || { echo "docker-compose.yml: no such file or directory" >&2; exit 14; }
if [ -e "$MAY/treo" ]; then read -r g < "$MAY/gio"; echo "$g treo" >> "$MAY/hoi"; exit 75; fi
C="compose -f docker-compose.yml --env-file .env.production"
case "$*" in
    "$C ps -q postgres") [ -e "$MAY/tat" ] || echo cid-pg ;;
    'inspect -f {{index .Config.Labels "com.docker.compose.project"}} cid-pg') echo qlts ;;
    "ps --filter label=com.docker.compose.project=qlts --filter label=com.docker.compose.service="*" --format {{.Names}}")
        [ "$HONG" != "ps-${5##*=}" ] || exit 1
        [ ! -e "$MAY/chay/${5##*=}" ] || cat "$MAY/chay/${5##*=}" ;;
    "$C --profile production stop -t 60 "*) shift 10; for s in "$@"; do rm -f "$MAY/chay/$s"; done ;;
    "$C exec -T -e "*)
        if [ -e "$MAY/tat" ]; then read -r g < "$MAY/gio"; echo $((g + GIA_HOI)) > "$MAY/gio"; echo 'service "postgres" is not running' >&2; exit 1; fi
        shift 7
        while [ "$1" = -e ]; do export "$2"; shift 2; done
        [ "$1" = postgres ] || exit 64
        shift; PATH="$MAY/bin-pg:$PATH" POSTGRES_USER=qlts POSTGRES_DB=qlts_production exec "$@" ;;
    *) echo "docker giả không biết lệnh này: $*" >&2; exit 64 ;;
esac""",
    # Thứ tự dòng của mỗi bảng đảo lại sau từng lần chụp: pg_dump không hứa giữ thứ tự nào.
    "bin-pg/pg_dump": r"""[ "$PGUSER $*" = "qlts --clean --if-exists" ] || exit 64
cd "$MAY"; read -r n 2> /dev/null < lan-chup; echo $((n + 1)) > lan-chup
echo "\\restrict $RANDOM$RANDOM"
awk -v dao=$((n % 2)) '/^\\(un)?restrict / { next } /^COPY / { bang = 1; k = 0; print; next }
    bang && $0 == "\\." { for (i = 0; i < k; i++) print dong[dao ? k - 1 - i : i]; bang = 0 }
    bang { dong[k++] = $0; next } { print }' "csdl/$PGDATABASE/sql"
[ "$HONG" != chup ] || exit 1
[ "$HONG" != mat-cua-so ] || kill -9 0
[ "$HONG" != ghi-luc-do ] || grep -qsx lead khoa-bang || { sed -i '/^COPY public.lead /a 9\tXen\t\\N\t\\N' "csdl/$PGDATABASE/sql"; : > ghi-chen; }
# Lượt khôi phục vừa đọc bản sao, vừa đo xong CSDL: có người thay tệp bản sao, hay một phiên khác tạo thêm một bảng.
if [ -e da-giu ]; then
    case "$HONG" in
        thay-ban-sao) mv ban-sao-khac "$BAN_SAO" ;;
        them-bang) sed -i '1i COPY public.ghi_chu (id, noi_dung) FROM stdin;\n1\tXen\n\\.' "csdl/$PGDATABASE/sql" ;;
    esac
fi""",
    "bin-pg/pg_restore": r"""[ "$*" = "-f - --no-owner --no-acl" ] || exit 64
IFS= read -r dau; [ "$dau" = PGDMP ] || { echo "pg_restore: error: input file does not appear to be a valid archive" >&2; exit 1; }
read -r n 2> /dev/null < "$MAY/lan-doc"; echo $((n + 1)) > "$MAY/lan-doc"
cat; [ "$HONG" != "doc-$((n + 1))" ]""",
    "bin-pg/psql": r"""cd "$MAY"; D="csdl/$PGDATABASE"
[ -d "$D" ] || { echo "FATAL: database \"$PGDATABASE\" does not exist" >&2; exit 2; }
commit() { # câu cuối tới nơi trọn vẹn thì mới có gì đổi
    local cuoi dau; cuoi=$(tail -n 1 nhan)
    [[ "$cuoi" == *"COMMIT;"* ]] || return 0
    sed '0,/^DROP SCHEMA public CASCADE; CREATE SCHEMA public;$/d;$d' nhan > "$D/sql"
    [[ "$cuoi" != "COMMENT ON DATABASE \"$PGDATABASE\" IS '"*"'; COMMIT;" ]] || { dau=${cuoi#*IS \'}; printf %s "${dau%\'; COMMIT;}" > "$D/dau"; }
}
nhip() {
    [ -e phien ] || return 0
    local con ket; IFS=- read -r con ket < phien; echo "$((con - 1))-$ket" > phien
    [ "$con" = 1 ] || return 0
    rm phien
    case "$ket" in commit) commit ;; khac) printf restore-db-khac > "$D/dau" ;; treo) : > treo ;; esac
}
bam() { local x; x=$(printf %s "$1" | md5sum); echo "${x%% *}"; }
cac_bang() { sed -n 's/^COPY public\.\([^ ]*\) .*/\1/p' "$D/sql"; }
# Hai khối này phải đúng nguyên văn: đổi một chữ là có khi sót một bảng, nên coi như không có. Chúng làm được gì trên PostgreSQL thật thì
# test_deploy_van_tay_luoc_do_sql.py đo.
GIU="    PERFORM set_config('restore_db.seen', ARRAY(SELECT oid FROM pg_class)::text, true);
    FOR t IN SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p') LOOP
        EXECUTE 'LOCK TABLE ' || t || ' IN SHARE ROW EXCLUSIVE MODE';
    END LOOP;"
SO="DROP SCHEMA public CASCADE; CREATE SCHEMA public;
DO \$\$ DECLARE seen oid[] := current_setting('restore_db.seen'); BEGIN
    IF EXISTS (SELECT FROM pg_locks WHERE pid = pg_backend_pid() AND mode = 'AccessExclusiveLock' AND relation <> ALL (seen)) THEN
        RAISE EXCEPTION '"
DAU="md5(coalesce(shobj_description(oid, 'pg_database'), ''))" CSDL="FROM pg_database WHERE datname = current_database()"
case "$PGUSER $*" in
    "qlts -X -q -v ON_ERROR_STOP=1")
        rm -f da-giu khong-giu; trap 'read -r g < gio; echo "$g" > luc-xong; rm -f khoa-bang' EXIT
        mo=
        while IFS= read -r dong && [[ "$dong" != "SET application_name = '"* ]]; do mo+="$dong"$'\n'; done
        [ "$HONG" != bi-giu ] || { : > khong-giu; echo "ERROR:  canceling statement due to lock timeout" >&2; exit 3; }
        [[ "$PGAPPNAME" == restore-db-* ]] || { : > khong-giu; echo "lượt khác không nhận ra được phiên tên '$PGAPPNAME'" >&2; exit 64; }
        [[ "$mo" != *"lock_timeout"*"BEGIN;"*"$GIU"* ]] || cac_bang > khoa-bang
        dong=${dong#*\'}; echo "$PGAPPNAME ${dong%\';}" > da-giu
        dong=${mo#*idle_in_transaction_session_timeout = \'}; echo "${dong%%s\'*} phien-giu-bang" >> han
        cat > nhan
        if [[ "$(< nhan)" == *"$SO"* ]] && cac_bang | grep -qvxFf khoa-bang; then echo "ERROR:  có bảng vừa được tạo" >&2; exit 3; fi
        [[ "$mo" == *"BEGIN;"* ]] || ! grep -q "^DROP SCHEMA" nhan || : > "$D/sql"  # không có giao dịch thì gỡ là mất ngay
        case "$HONG" in
            sql) exit 3 ;;
            tat-truoc-commit | treo) : > "${HONG%%-*}"; exit 1 ;;
            phien-*) echo "${HONG#phien-}" > phien; exit 1 ;;
        esac
        commit
        case "$HONG" in mat-ket-noi) exit 1 ;; tat) : > tat; exit 1 ;; esac ;;
    "qlts -X -A -t -v ON_ERROR_STOP=1 -c "*)
        read -r g < gio; echo "$g $*" >> hoi; echo $((g + GIA_HOI)) > gio
        shift 5
        for cau in "$@"; do
            case "$cau" in
                -c) continue ;;
                "SELECT current_database()") echo "$PGDATABASE" ;;
                "SELECT 'dang-chay' FROM pg_stat_activity WHERE application_name LIKE 'restore-db-%' LIMIT 1") [ ! -e phien ] || echo dang-chay ;;
                "SELECT 'locked' FROM pg_stat_activity WHERE application_name = '"*"'")
                    for _ in {1..200}; do [ ! -e da-giu ] && [ ! -e khong-giu ] || break; command -p sleep 0.05; done
                    [ -e da-giu ] || : > khong-giu
                    read -r ten giu 2> /dev/null < da-giu; [[ "$cau" != *"= '$giu'" || "$giu" != "$ten"-* ]] || echo locked ;;
                "SELECT $DAU $CSDL") [ "$HONG" != dau-cu ] || exit 1; bam "$(cat "$D/dau")" ;;
                "SELECT CASE $DAU WHEN md5('"*"') THEN 'xong' WHEN '"*"' THEN 'nguyen' ELSE 'luot-khac' END $CSDL")
                    moi="${cau#*WHEN md5(\'}" cu="${cau#*THEN \'xong\' WHEN \'}"
                    case "$(bam "$(cat "$D/dau")")" in "$(bam "${moi%%\'*}")") echo xong ;; "${cu%%\'*}") echo nguyen ;; *) echo luot-khac ;; esac ;;
                "SELECT CASE string_agg(version_num, ','"*") WHEN '"*"' THEN 'xong' ELSE 'luot-khac' END FROM alembic_version")
                    moc="${cau#*WHEN \'}"; moc="${moc%%\'*}"; [[ "$cau" == *" ORDER BY version_num COLLATE \"C\") WHEN "* ]] && xep=sort || xep=cat
                    dang_co=$(sed -n '/^COPY public.alembic_version /,/^\\\.$/p' "$D/sql" | sed '1d;$d' | "$xep" | paste -sd , -)
                    [ "$dang_co" = "$moc" ] && echo xong || echo luot-khac ;;
                *) echo "psql giả không hiểu câu này: $cau" >&2; exit 64 ;;
            esac
            nhip
        done ;;
    *) echo "psql giả không biết lệnh này: $PGUSER $*" >&2; exit 64 ;;
esac""",
}


class _MayCsdl:
    """Script chạy nguyên văn, chỉ hai đường dẫn ghi cứng của máy chủ được thay. Mỗi lần `go` là một cửa sổ lệnh mới."""

    def __init__(self, goc: Path, ban_sao: str = _DUMP):
        self.goc, self.ban_sao = goc, ban_sao
        script = _doc(_RESTORE_DB)
        for that, gia in _DUONG_MAY_CHU.items():
            assert that in script, that
            script = script.replace(that, (goc / gia).as_posix())
        _ghi_tep(goc / "scripts" / "restore-db.sh", script)
        for ten, lenh in _LENH_GIA_CSDL.items():
            _ghi_tep(goc / ten, f"#!/usr/bin/env bash\n{lenh}\n")
            (goc / ten).chmod(0o755)
        # Có sẵn từ trước: dấu của lượt deploy đỏ dẫn tới đây, và dấu của Step 2b.
        for ten, than in (("docker-compose.yml", ""), ("gio", "1000\n"), ("cho-khac/x", ""), ("backups/deploy_truoc.trang-thai", ""), ("ops/last-switch", "")):
            _ghi_tep(goc / ten, than)
        for csdl in ("qlts_production", "qlts_staging"):
            self.dat_csdl(_CSDL_MOI, csdl)
            _ghi_tep(goc / "csdl" / csdl / "dau", "")
        self.dat_ban_sao(_CSDL_CU)

    def dat_csdl(self, bang: dict, csdl: str = "qlts_production") -> None:
        _ghi_tep(self.goc / "csdl" / csdl / "sql", _ban_chup(bang))

    def dat_ban_sao(self, bang: dict) -> None:
        _ghi_tep(self.goc / self.ban_sao, ("PGDMP\n" if self.ban_sao.endswith(".dump") else "") + _ban_chup(bang))

    def csdl(self, ten: str = "qlts_production") -> dict[str, list[str]]:
        return _doc_ban_chup(_doc(self.goc / "csdl" / ten / "sql"))

    def chay_dich_vu(self, dich_vu: str, *ten: str) -> None:
        _ghi_tep(self.goc / "chay" / dich_vu, "".join(f"{t}\n" for t in ten))

    def go(self, lenh: str, hong: str = "", gia_hoi: int = 1, **bien) -> subprocess.CompletedProcess:
        return subprocess.run([_BASH, "-c", f'export MAY="$PWD" PATH="$PWD/bin:$PATH"\n{lenh}'], cwd=str(self.goc), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, start_new_session=True,
                              env={**os.environ, "HONG": hong, "GIA_HOI": str(gia_hoi), "BAN_SAO": self.ban_sao, **bien})

    def doi_soat(self, csdl: str = "") -> str:
        """Chạy `check`, trả về đúng dòng lệnh khôi phục mà nó in ra."""
        kq = self.go(f"bash scripts/restore-db.sh check {self.ban_sao} {csdl}")
        assert kq.returncode == 0, _ra(kq)
        return kq.stdout.splitlines()[-1]

    def status(self) -> str:
        """Hỏi từ một cửa sổ khác, đứng ở thư mục khác."""
        return _ket_khoi_phuc(self.go("cd cho-khac && bash ../scripts/restore-db.sh status"))


# "luot-khac" dặn quay về Step 0 thì người trực đi vòng tròn: Step 0 lại bảo hỏi `status`, và nó lại trả lời y như thế.
_LOI_DAN_KHOI_PHUC = {
    "xong": "", "nguyen": "từ Step 0 của RUNBOOK §8.1", "chua-biet": "bash scripts/restore-db.sh status",
    "luot-khac": "hỏi người đã chạy lượt kia. Vẫn phải lùi thì làm lại từ Step 1 của RUNBOOK §8.1"}
_LOI_KET_KHOI_PHUC = {
    "xong": "KHÔI PHỤC XONG", "nguyen": "KHÔI PHỤC ĐỎ, CSDL còn nguyên như trước", "chua-biet": "CHƯA BIẾT đã khôi phục hay chưa",
    "luot-khac": "CSDL KHÔNG phải của lượt này", "chua-doi-gi": "CHƯA ĐỔI GÌ", "chua-bat-dau": "CHƯA BẮT ĐẦU"}


def _ket_khoi_phuc(kq) -> str:
    """Script kết luận gì. Chỉ `xong` mới được thoát 0."""
    ket = [k for k, loi in _LOI_KET_KHOI_PHUC.items() if loi in kq.stdout + kq.stderr]
    assert len(ket) == 1 and (kq.returncode == 0) == (ket == ["xong"]), _ra(kq)
    return ket[0]


@_can_bash_va_git
def test_khoi_phuc_check_ke_tung_bang_se_mat_ma_khong_in_dong_nao(tmp_path):
    """Người trực quyết định theo bảng kê này: sót một bảng là mất nó im lặng. Màn hình và nhật ký thì không được có dữ liệu cá nhân."""
    may = _MayCsdl(tmp_path)
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}")
    mat, _, quay_lai = kq.stdout.partition("SẼ QUAY LẠI")
    dem = [{bang: int(so) for so, bang in re.findall(r"(?m)^ *(\d+) (public\.\S+)$", doan)} for doan in (mat, quay_lai)]
    assert dem == [{"public.alembic_version": 1, "public.fee": 1, "public.lead": 2, "public.lead.gio_hen": 1},
                   {"public.alembic_version": 1, "public.lead": 1}], _ra(kq)
    assert not re.search(r"\b(Binh|Chi|da gap|goi lai|8h)\b", kq.stdout + kq.stderr), _ra(kq)
    tep = [Path(t) for t in re.findall(r"\S*before_restore_\d{8}_\d{6}\.\w+", kq.stdout)]
    chup, lost = (tmp_path / "backups" / t.name for t in tep)
    assert _doc_ban_chup(_doc(chup)) == {b: sorted(d) for b, d in _CSDL_MOI.items()}, "tệp chụp phải là trọn CSDL trước lúc khôi phục"
    assert _doc(lost).splitlines() == [
        "public.alembic_version\tversion_num", "public.fee\tid, lead_id", "public.lead\tid, ten, ghi_chu",
        "public.lead.gio_hen\tgio_hen, id, ten, ghi_chu",
        "public.alembic_version\tmoc_moi", "public.fee\t7\t1", "public.lead\t2\tBinh\tda gap", "public.lead\t3\tChi\t\\N",
        "public.lead.gio_hen\t8h\t3\tChi\t\\N"]
    if os.name == "posix":
        assert [t.stat().st_mode & 0o77 for t in (chup, lost)] == [0, 0], "tệp có dữ liệu cá nhân mà ai cũng đọc được"
    assert may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI)) and not (tmp_path / "nhan").exists(), "check không được đổi gì trong CSDL"
    assert not (tmp_path / "backups/.restore-db").exists()


def _kho_hai_ban(goc: Path) -> None:
    """Kho git của máy ấy: `moc_cu` là mốc cuối của bản cũ, bản mới thêm hai mốc nữa. Tag lùi chỉ vào bản cũ. Tệp migration có hai kiểu viết như
    trong kho thật, kiểu cũ không chú thích kiểu dữ liệu."""
    kieu_cu, kieu_moi = "revision = '%s'\ndown_revision = %s\n", 'revision: str = "%s"\ndown_revision: Union[str, None] = %s\n'
    for ban, moc in (("cu", {"moc_goc": "None", "moc_truoc": "'moc_goc'", "moc_cu_b": '"moc_truoc"', "moc_cu_c": '"moc_truoc"',
                             "moc_cu": '(\n    "moc_truoc",\n    "moc_cu_b",\n    "moc_cu_c",\n)'}),
                     ("moi", {"moc_do_dang": "'moc_cu'", "moc_moi": '"moc_do_dang"'})):
        for ten, cha in moc.items():
            _ghi_tep(goc / "Backend_FastAPI/alembic/versions" / f"{ten}.py", (kieu_cu if ten == "moc_truoc" else kieu_moi) % (ten, cha))
        if ban == "cu":
            _git_8_5(goc, "init", "-q")
        _git_8_5(goc, "add", "Backend_FastAPI")
        _git_8_5(goc, "commit", "-q", "-m", ban)
        if ban == "cu":
            _ghi_tep(goc / f"rollback_manifest_{_TAG_LUI}.txt", f"# schema-version\t2\n# git-rev\t{_git_8_5(goc, 'rev-parse', 'HEAD')}\n")


@_can_bash_va_git
@pytest.mark.parametrize("moc, loi", [
    pytest.param(["moc_cu"], "", id="moc-cuoi-cua-ban-cu"),
    pytest.param(["moc_truoc"], "cũ hơn bản cũ", id="chup-tu-truoc-ca-ban-cu"),
    pytest.param(["moc_goc"], "cũ hơn bản cũ", id="cha-cua-mot-tep-viet-kieu-cu"),
    pytest.param(["moc_cu_b"], "cũ hơn bản cũ", id="cha-thu-hai-cua-tep-gop-ba-nhanh"),
    pytest.param(["moc_cu_c"], "cũ hơn bản cũ", id="cha-thu-ba-cua-tep-gop-ba-nhanh"),
    pytest.param(["moc_do_dang"], "export QLTS_RESTORE_VERSION=moc_do_dang", id="chup-khi-migration-da-chay-do"),
    pytest.param(["moc_do_dang", "moc_cu"], "export QLTS_RESTORE_VERSION=moc_cu,moc_do_dang", id="hai-moc-chi-moc-dau-dung"),
    pytest.param([], "không đọc được mốc của bản sao", id="khong-co-moc"),
])
def test_khoi_phuc_check_chi_nhan_ban_sao_o_moc_cuoi_cua_ban_cu(tmp_path, moc, loi):
    """Lúc lùi, backend không tự migrate. Chọn nhầm bản sao thì `restore` vẫn nói xong, rồi mã cũ chạy trên một lược đồ lạ mà không gì báo. Nhầm thì
    phải biết ngay, chưa chụp gì: chụp cả CSDL rồi mới từ chối là mất thêm chừng ấy phút giữa lúc ứng dụng đang dừng."""
    may = _MayCsdl(tmp_path)
    _kho_hai_ban(tmp_path)
    may.dat_ban_sao({**_CSDL_CU, "alembic_version (version_num)": moc})
    lenh = f"bash scripts/restore-db.sh check {_DUMP}"
    kq = may.go(lenh, QLTS_ROLLBACK_TAG=_TAG_LUI)
    assert (kq.returncode == 0) == ("Mã xác nhận: " in kq.stdout) == (not loi) and loi in kq.stderr, _ra(kq)
    assert (tmp_path / "lan-chup").exists() == (not loi), "từ chối bản sao mà vẫn chụp CSDL trước"
    # Cửa sổ chưa đặt tag, như lúc diễn tập ở §5.5, thì không biết bản cũ là bản nào: nói ra là chưa so.
    kq = may.go(lenh)
    assert kq.returncode == 0 and "chưa so mốc của bản sao với bản cũ" in kq.stdout, _ra(kq)
    assert f"\nMốc lược đồ: CSDL đang có moc_moi, bản sao {','.join(sorted(moc))}\n" in kq.stdout, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("cho, duoc", [("kho", True), ("thu-muc-cua-tag", True), ("khong-dau-co", False)])
def test_khoi_phuc_check_doc_ban_ke_o_ca_hai_cho_no_co_the_nam(tmp_path, cho, duoc):
    """Lượt deploy để bản kê trong thư mục của tag, chỉ §8.1 Step 2 chép nó về kho. §8.5 và `deploy.sh` dẫn thẳng tới `check`, không qua Step 2: đọc
    một chỗ thì đúng bản sao cũng bị từ chối mãi."""
    may, ban_ke = _MayCsdl(tmp_path), f"rollback_manifest_{_TAG_LUI}.txt"
    _kho_hai_ban(tmp_path)
    if cho != "kho":
        than = _doc(tmp_path / ban_ke)
        (tmp_path / ban_ke).unlink()
        _ghi_tep(tmp_path / "ops" / (_TAG_LUI if cho == "thu-muc-cua-tag" else "tag-khac") / ban_ke, than)
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}", QLTS_ROLLBACK_TAG=_TAG_LUI)
    assert (kq.returncode == 0) == ("Mã xác nhận: " in kq.stdout) == duoc, _ra(kq)
    if not duoc:
        assert "không đọc được mốc của bản sao, hay các migration của bản cũ" in kq.stderr and f"ops/{_TAG_LUI}/{ban_ke}" in kq.stderr, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("luc_check, luc_step_4, len_ma_cu", [
    pytest.param({}, {}, False, id="quen-dat-tag-luc-check"),
    pytest.param({"QLTS_RESTORE_VERSION": "moc_do_dang"}, {"QLTS_RESTORE_VERSION": "moc_do_dang"}, True, id="nhan-moc-ay"),
    pytest.param({"QLTS_RESTORE_VERSION": "moc_do_dang"}, {"QLTS_RESTORE_VERSION": "moc_moi"}, False, id="nhan-moc-khac"),
])
def test_khoi_phuc_step_4_cua_8_1_so_lai_moc_cua_ban_sao_voi_ban_cu(tmp_path, luc_check, luc_step_4, len_ma_cu):
    """Quên đặt tag lúc `check` thì phép so ấy chưa chạy lần nào. Máy đã lùi theo §8.5 rồi mới deploy lượt này thì bản sao đúng lại nằm ở mốc mà bản
    cũ không có: người trực nhận đích danh mốc ấy, một lần, là đi được tới hết."""
    may, da_len = _MayCsdl(tmp_path), tmp_path / "da-len"
    _kho_hai_ban(tmp_path)
    _ghi_tep(tmp_path / "scripts" / "rollback-up.sh", 'echo "$*" >> da-len\n')
    may.dat_ban_sao({**_CSDL_CU, "alembic_version (version_num)": ["moc_do_dang"]})
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}", **({"QLTS_ROLLBACK_TAG": _TAG_LUI} if luc_check else {}), **luc_check)
    assert kq.returncode == 0, _ra(kq)
    assert _ket_khoi_phuc(may.go(kq.stdout.splitlines()[-1])) == "xong"
    kq = may.go(_buoc_8_1("4"), QLTS_ROLLBACK_TAG=_TAG_LUI, **luc_step_4)
    assert (kq.returncode == 0) == da_len.exists() == len_ma_cu, _ra(kq)
    assert len_ma_cu or "ĐỪNG đưa mã cũ lên" in kq.stderr and "KHÔI PHỤC XONG" not in kq.stdout, _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_tep_lost_van_doc_dung_cot_khi_ban_moi_doi_ten_mot_cot(tmp_path):
    """Người trực nhập lại từ tệp ấy: lệch một cột là nhập nhầm ô, thiếu khoá là không biết nhập cho ai."""
    may = _MayCsdl(tmp_path)
    may.dat_ban_sao({"phieu (id, so_tien, nguoi_thu, ghi_chu)": ["1\t100\tA\t\\N", "2\t200\tB\t\\N"]})
    may.dat_csdl({"phieu (id, tong_tien, nguoi_thu, ghi_chu)": ["1\t777\tA\t\\N", "2\t200\tB\tsua"]})
    may.doi_soat()
    ten_cot, doc = {}, []
    for dong in _doc(next((tmp_path / "backups").glob("before_restore_*.lost"))).splitlines():
        bang, *o = dong.split("\t")
        if bang in ten_cot:
            assert len(o) == len(ten_cot[bang]), f"số ô khác số cột: {dong}"
            doc.append((bang, dict(zip(ten_cot[bang], o))))
        else:
            ten_cot[bang] = o[0].split(", ")
    assert doc == [("public.phieu", {"id": "2", "nguoi_thu": "B", "ghi_chu": "sua"}),
                   ("public.phieu.tong_tien", {"tong_tien": "200", "id": "2", "nguoi_thu": "B", "ghi_chu": "sua"}),
                   ("public.phieu.tong_tien", {"tong_tien": "777", "id": "1", "nguoi_thu": "A", "ghi_chu": "\\N"})]


@_can_bash_va_git
@pytest.mark.parametrize("ban_sao, dang_co, mat, quay_lai", [
    # `da_goi` vừa sửa từ f sang t, mà hai dòng giống hệt nhau từng byte: cột hai và cột ba của hai bên là hai cột khác nhau.
    pytest.param({"lead (id, bo_di, da_goi)": ["1\tt\tf"]}, {"lead (id, da_goi, hen)": ["1\tt\tf"]},
                 ["public.lead\t1\tt", "public.lead.hen\tf\t1\tt"], {"public.lead": 1, "public.lead.bo_di": 1}, id="bo-mot-cot-them-mot-cot"),
    # Ô bị xoá trắng khác ô chưa có gì.
    pytest.param({"lead (id)": ["1", "2"]}, {"lead (id, hen)": ["1\t", "2\t\\N"]}, ["public.lead.hen\t\t1"], {}, id="o-xoa-trang-o-cot-moi"),
    # Cột mới đứng đầu, khoá ghép hai cột: vẫn phải biết giá trị ấy của dòng nào.
    pytest.param({"quota (nam, nhom, so)": ["2026\ta\t5"]}, {"quota (moi, nam, nhom, so)": ["x\t2026\ta\t5"]},
                 ["public.quota.moi\tx\t2026\ta\t5"], {}, id="cot-moi-dung-dau-khoa-ghep"),
])
def test_khoi_phuc_bang_khac_cot_van_ke_du_dong_da_sua(tmp_path, ban_sao, dang_co, mat, quay_lai):
    """Sót một dòng ở bảng kê là mất nó mà không ai biết để nhập lại."""
    may = _MayCsdl(tmp_path)
    may.dat_ban_sao(ban_sao)
    may.dat_csdl(dang_co)
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}")
    lost = _doc(next((tmp_path / "backups").glob("before_restore_*.lost"))).splitlines()
    so_bang = len({d.split("\t")[0] for d in mat})
    assert lost[so_bang:] == mat and [d.split("\t")[0] for d in lost[:so_bang]] == sorted({d.split("\t")[0] for d in mat}), lost
    assert {bang: int(so) for so, bang in re.findall(r"(?m)^ *(\d+) (public\.\S+)$", kq.stdout.partition("SẼ QUAY LẠI")[2])} == quay_lai, _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_ma_xac_nhan_dung_yen_khi_du_lieu_dung_yen(tmp_path):
    """Mã đổi khi không ai ghi gì thì người trực học cách bỏ qua nó. Bản sao `.sql` hay `.dump` của cùng một lúc cũng phải ra một mã."""
    dump, sql = _MayCsdl(tmp_path / "a"), _MayCsdl(tmp_path / "b", _SQL)
    ma = {may.doi_soat().split()[-1] for may in (dump, dump, sql)}
    assert len(ma) == 1 and re.fullmatch(r"[0-9a-f]{12}", *ma), ma


def _sua_csdl(bang: str, dong: list[str]) -> dict:
    return {**_CSDL_MOI, bang: dong}


_LEAD_MOI = "lead (id, ten, ghi_chu, gio_hen)"


@_can_bash_va_git
@pytest.mark.parametrize("ghi_moi", [
    pytest.param(_sua_csdl(_LEAD_MOI, [*_CSDL_MOI[_LEAD_MOI], "4\tDung\t\\N\t\\N"]), id="them-dong"),
    pytest.param(_sua_csdl(_LEAD_MOI, _CSDL_MOI[_LEAD_MOI][:2]), id="xoa-dong"),
    # Không dòng nào sẽ mất thêm, nhưng khôi phục là đưa dòng vừa bị xoá quay lại.
    pytest.param(_sua_csdl(_LEAD_MOI, _CSDL_MOI[_LEAD_MOI][1:]), id="xoa-dong-co-trong-ban-sao"),
    pytest.param(_sua_csdl(_LEAD_MOI, ["1\tAn\t\\N\t\\N", "2\tBinh\tda gap lan hai\t\\N", "3\tChi\t\\N\t8h"]), id="sua-o"),
    pytest.param(_sua_csdl(_LEAD_MOI, ["1\tAn\t\t\\N", "2\tBinh\tda gap\t\\N", "3\tChi\t\\N\t8h"]), id="null-thanh-chuoi-rong"),
    pytest.param(_sua_csdl(_LEAD_MOI, ["1\tAn\t\\N\t9h", "2\tBinh\tda gap\t\\N", "3\tChi\t\\N\t8h"]), id="sua-o-o-cot-moi"),
    # Sửa trả về đúng như bản sao: số dòng sẽ mất ít đi, nhưng vẫn là một ghi mới mà người trực chưa thấy.
    pytest.param(_sua_csdl(_LEAD_MOI, ["1\tAn\t\\N\t\\N", "2\tBinh\tgoi lai\t\\N", "3\tChi\t\\N\t8h"]), id="sua-ve-nhu-ban-sao"),
    pytest.param(_sua_csdl("fee (id, lead_id)", ["7\t2"]), id="sua-o-bang-moi"),
])
def test_khoi_phuc_co_ghi_moi_sau_luc_doi_soat_thi_dung_khi_chua_doi_gi(tmp_path, ghi_moi):
    """Ghi lọt vào sau lúc đối soát mà vẫn khôi phục là mất nó im lặng: không ai biết để nhập lại."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    may.dat_csdl(ghi_moi)
    kq = may.go(lenh)
    assert _ket_khoi_phuc(kq) == "chua-doi-gi" and "Chạy lại check" in kq.stderr, _ra(kq)
    assert may.csdl() == _doc_ban_chup(_ban_chup(ghi_moi)) and "DROP SCHEMA" not in _doc(tmp_path / "nhan"), _ra(kq)
    # Đối soát lại thì thấy nó, và lúc ấy mới khôi phục được.
    assert _ket_khoi_phuc(may.go(may.doi_soat())) == "xong" and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_CU))


@_can_bash_va_git
def test_khoi_phuc_ma_cua_ban_sao_khac_hay_cua_csdl_khac_thi_khong_dung_duoc(tmp_path):
    may = _MayCsdl(tmp_path)
    lenh, cua_staging = may.doi_soat(), may.doi_soat("qlts_staging")
    assert _ket_khoi_phuc(may.go(cua_staging.replace(" qlts_staging", ""))) == "chua-doi-gi"
    may.dat_ban_sao({**_CSDL_CU, "lead (id, ten, ghi_chu)": ["1\tAn\t\\N"]})
    assert _ket_khoi_phuc(may.go(lenh)) == "chua-doi-gi"
    assert may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI))


@_can_bash_va_git
@pytest.mark.parametrize("dich_vu, ten", [
    ("backend", ["qlts-backend-1"]), ("celery-worker", ["qlts-celery-worker-1"]), ("celery-beat", ["qlts-celery-beat-1"]),
    pytest.param("backend", ["dcg-mig-1", "qlts-backend-run-2"], id="lenh-chay-mot-lan"),
])
def test_khoi_phuc_con_gi_ghi_vao_csdl_thi_dung_va_noi_ten(tmp_path, dich_vu, ten):
    """Celery vẫn ghi khi nginx đã đóng băng, nên mã xác nhận không đứng yên. Đây cũng là chỗ thấy có người vừa mở lại ứng dụng."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    may.chay_dich_vu(dich_vu, *ten)
    for kq in (may.go(f"bash scripts/restore-db.sh check {_DUMP}"), may.go(lenh)):
        assert kq.returncode == 1 and f"đang chạy: {' '.join(ten)}. " in kq.stderr, _ra(kq)
    assert may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI)) and not (tmp_path / "nhan").exists()


@_can_bash_va_git
@pytest.mark.parametrize("dich_vu", ["backend", "celery-worker", "celery-beat"])
def test_khoi_phuc_khong_hoi_duoc_dich_vu_nao_dang_chay_thi_dung(tmp_path, dich_vu):
    may = _MayCsdl(tmp_path)
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}", hong=f"ps-{dich_vu}")
    assert kq.returncode == 1 and "Mã xác nhận" not in kq.stdout and dich_vu in kq.stderr, _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_ghi_chen_vao_luc_dang_do_lai_khong_mat_im_lang(tmp_path):
    """Đo xong mới giữ bảng, hay không giữ, thì ghi rơi vào giữa lúc đo và lúc gỡ lược đồ mất mà mã vẫn khớp."""
    may = _MayCsdl(tmp_path)
    assert _ket_khoi_phuc(may.go(may.doi_soat(), hong="ghi-luc-do")) == "xong"
    assert not (tmp_path / "ghi-chen").exists(), "có ghi lọt vào sau lúc đo, và khôi phục đã xoá nó"


@_can_bash_va_git
@pytest.mark.parametrize("ban_sao", [_DUMP, _SQL], ids=["dump", "sql"])
def test_khoi_phuc_ban_sao_bi_thay_sau_luc_doc_thi_van_nap_dung_thu_da_doi_soat(tmp_path, ban_sao):
    """Mã khớp rồi mới mở lại tệp để nạp thì tệp có thể đã là một bản sao khác, cùng mốc lược đồ: CSDL nhận thứ chưa ai xem mà vẫn báo xong."""
    may = _MayCsdl(tmp_path, ban_sao)
    lenh = may.doi_soat()
    da_doi_soat = (tmp_path / ban_sao).read_bytes()
    may.dat_ban_sao({**_CSDL_CU, "lead (id, ten, ghi_chu)": ["1\tNguoi khac\t\\N"]})
    (tmp_path / ban_sao).rename(tmp_path / "ban-sao-khac")
    (tmp_path / ban_sao).write_bytes(da_doi_soat)
    kq = may.go(lenh, hong="thay-ban-sao")
    assert not (tmp_path / "ban-sao-khac").exists(), "tiền đề sai: chưa ai thay bản sao"
    assert _ket_khoi_phuc(kq) == "xong" and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_CU)), _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_ban_sao_bi_thay_bang_tep_cut_ngay_truoc_luc_chep_thi_tu_choi(tmp_path):
    """Xem dòng cuối ở một lần mở tệp, chép nội dung ở lần mở sau, thì ở giữa nó bị thay bằng một tệp cụt là nạp đủ dòng, khớp mã, mà thiếu
    khoá ngoại và chỉ mục."""
    may = _MayCsdl(tmp_path, _SQL)
    lenh = may.doi_soat()
    _ghi_tep(tmp_path / "ban-sao-cut", _ban_chup(_CSDL_CU).partition("--\n-- PostgreSQL database dump complete")[0])
    cat = tmp_path / "bin" / "cat"
    _ghi_tep(cat, '#!/usr/bin/env bash\n[[ "$*" != "-- "*"/pre_deploy_"* ]] || [ ! -e "$MAY/ban-sao-cut" ] || mv "$MAY/ban-sao-cut" "$2"\ncommand -p cat "$@"\n')
    cat.chmod(0o755)
    kq = may.go(lenh)
    assert not (tmp_path / "ban-sao-cut").exists(), "tiền đề sai: chưa ai thay bản sao"
    assert _ket_khoi_phuc(kq) == "chua-doi-gi" and "bị cụt" in kq.stderr and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI)), _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_bang_vua_duoc_tao_luc_dang_do_thi_khong_go_no(tmp_path):
    """Khoá chỉ giữ được bảng đã có. Bảng một phiên khác vừa tạo không có trong lần đo nên mã vẫn khớp, mà gỡ lược đồ là gỡ cả nó."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    kq = may.go(lenh, hong="them-bang")
    co_bang_moi = _doc_ban_chup(_ban_chup({"ghi_chu (id, noi_dung)": ["1\tXen"], **_CSDL_MOI}))
    assert _ket_khoi_phuc(kq) == "nguyen" and may.csdl() == co_bang_moi, _ra(kq)
    # Làm theo lời dặn: chạy lại thì bị đòi đối soát lại, và lần ấy kể ra nó.
    assert _ket_khoi_phuc(may.go(lenh)) == "chua-doi-gi" and may.csdl() == co_bang_moi
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}")
    assert re.search(r"(?m)^ *1 public\.ghi_chu$", kq.stdout), _ra(kq)
    assert _ket_khoi_phuc(may.go(kq.stdout.splitlines()[-1])) == "xong" and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_CU))


@_can_bash_va_git
@pytest.mark.parametrize("ban_sao, hong", [
    pytest.param(_DUMP, "", id="dump-tron"), pytest.param(_SQL, "", id="sql-tron"),
    pytest.param(_DUMP, "doc-1", id="doc-ban-sao-dut-luc-do"), pytest.param(_DUMP, "gui-dut", id="gui-ban-sao-dut-giua-chung"),
    pytest.param(_DUMP, "chup", id="chup-csdl-dut"), pytest.param(_DUMP, "sql", id="csdl-bao-loi"), pytest.param(_DUMP, "bi-giu", id="bang-dang-bi-giu"),
])
def test_khoi_phuc_chi_commit_khi_doc_het_ban_sao(tmp_path, ban_sao, hong):
    """Chỉ một phần bản sao vào được CSDL mà vẫn COMMIT, hay đỏ mà vẫn báo xong, là mất dữ liệu im lặng."""
    may = _MayCsdl(tmp_path, ban_sao)
    lenh = may.doi_soat()
    (tmp_path / "lan-doc").unlink(missing_ok=True)
    if hong == "gui-dut":
        cat = tmp_path / "bin" / "cat"
        _ghi_tep(cat, '#!/usr/bin/env bash\n[ "$*" != "-- backups/.restore-db/old.sql" ] || { head -n 12 "$2"; exit 1; }\ncommand -p cat "$@"\n')
        cat.chmod(0o755)
    kq = may.go(lenh, hong=hong)
    assert _ket_khoi_phuc(kq) == {"": "xong", "gui-dut": "nguyen", "sql": "nguyen"}.get(hong, "chua-doi-gi"), _ra(kq)
    assert hong != "gui-dut" or "DROP SCHEMA" in _doc(tmp_path / "nhan"), "tiền đề sai: chưa gửi gì đã đứt"
    assert may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI if hong else _CSDL_CU)), _ra(kq)
    assert may.csdl("qlts_staging") == _doc_ban_chup(_ban_chup(_CSDL_MOI)) and not (tmp_path / "backups/.restore-db").exists()


@_can_bash_va_git
@pytest.mark.parametrize("ban_sao, than", [
    pytest.param(_SQL, _ban_chup(_CSDL_CU)[:-90], id="sql-cut"), pytest.param(_SQL, None, id="khong-co-tep"),
    pytest.param("backups/qlts_20260101_030000.sql.gz", _ban_chup(_CSDL_CU), id="loai-tep-la"), pytest.param(_DUMP, "khong phai\n", id="dump-hong"),
    pytest.param(_SQL, _ban_chup({}), id="khong-co-bang-nao"),
])
def test_khoi_phuc_ban_sao_khong_dung_duoc_thi_ca_check_lan_restore_deu_tu_choi(tmp_path, ban_sao, than):
    may = _MayCsdl(tmp_path, ban_sao)
    may.goc.joinpath(ban_sao).unlink()
    if than is not None:
        _ghi_tep(tmp_path / ban_sao, than)
    kq = may.go(f"bash scripts/restore-db.sh check {ban_sao}")
    assert kq.returncode == 1 and "Mã xác nhận" not in kq.stdout and not list((tmp_path / "backups").glob("before_restore_*")), _ra(kq)
    kq = may.go(f"bash scripts/restore-db.sh restore {ban_sao} 0123456789ab")
    assert kq.returncode == 1 and "KHÔI PHỤC XONG" not in kq.stdout and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI)), _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("hong, ket, hoi_lai", [
    pytest.param("mat-ket-noi", "xong", "xong", id="mat-ket-noi-sau-commit"),
    pytest.param("phien-3-commit", "xong", "xong", id="phien-con-chay-roi-commit"),
    pytest.param("phien-3-huy", "nguyen", "nguyen", id="phien-con-chay-roi-bi-huy"),
    pytest.param("phien-3-khac", "luot-khac", "luot-khac", id="luot-khac-khoi-phuc-de-len"),
    pytest.param("phien-9999-commit", "chua-biet", "chua-biet", id="phien-chay-mai"),
    pytest.param("tat", "chua-biet", "xong", id="postgres-tat-sau-commit"),
    pytest.param("tat-truoc-commit", "chua-biet", "nguyen", id="postgres-tat-truoc-commit"),
])
def test_khoi_phuc_lenh_do_thi_hoi_csdl_roi_moi_ket_luan(tmp_path, hong, ket, hoi_lai):
    """Mất kết nối đúng lúc COMMIT thì lệnh đỏ mà CSDL có thể đã khôi phục xong. Nói "còn nguyên" khi chưa biết chắc là người trực làm bước
    sau trên một CSDL khác hẳn cái họ nghĩ."""
    may = _MayCsdl(tmp_path)
    kq = may.go(may.doi_soat(), hong=hong, gia_hoi=13)
    assert _ket_khoi_phuc(kq) == ket and _LOI_DAN_KHOI_PHUC[ket] in kq.stderr, _ra(kq)
    hoi = int(_doc(tmp_path / "gio")) - int(_doc(tmp_path / "luc-xong"))
    assert (hoi >= 230) == (ket == "chua-biet"), f"biết rồi thì nói ngay, chưa biết thì hỏi cho hết hạn: {hoi} giây"
    (tmp_path / "tat").unlink(missing_ok=True)
    assert may.status() == hoi_lai


@_can_bash_va_git
def test_khoi_phuc_mat_cua_so_khi_con_dang_do_thi_cua_so_moi_biet_csdl_con_nguyen(tmp_path):
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    kq = may.go(lenh, hong="mat-cua-so")
    assert "KHÔI PHỤC" not in kq.stdout + kq.stderr and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_MOI)), _ra(kq)
    assert may.status() == "nguyen"
    assert _ket_khoi_phuc(may.go(lenh)) == "xong", "tệp của lượt đã mất cửa sổ không được chặn lượt sau"


@_can_bash_va_git
def test_khoi_phuc_mat_cua_so_roi_co_nguoi_mo_bang_thi_ghi_moi_khong_mat(tmp_path):
    """Lượt trước chưa COMMIT thì cửa sổ mất, khoá rảnh. Người khác mở băng, có hồ sơ mới. Cần gạt không để lại dấu nào của lượt deploy hay
    đổi bản, nên `status` vẫn nói CSDL còn nguyên, và như vậy là đúng: thứ phải chặn là lệnh khôi phục cũ."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    assert _ket_khoi_phuc(may.go(lenh, hong="tat-truoc-commit", gia_hoi=60)) == "chua-biet"
    (tmp_path / "tat").unlink()
    co_ho_so_moi = _sua_csdl(_LEAD_MOI, [*_CSDL_MOI[_LEAD_MOI], "4\tDung\t\\N\t\\N"])
    may.dat_csdl(co_ho_so_moi)
    may.chay_dich_vu("backend", "qlts-backend-1")
    assert may.status() == "nguyen"
    kq = may.go(lenh)
    assert kq.returncode == 1 and "vừa mở lại ứng dụng" in kq.stderr, _ra(kq)
    (tmp_path / "chay/backend").unlink()
    assert _ket_khoi_phuc(may.go(lenh)) == "chua-doi-gi" and may.csdl() == _doc_ban_chup(_ban_chup(co_ho_so_moi))
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}")
    assert re.search(r"(?m)^ *3 public\.lead$", kq.stdout), _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("hong", ["treo", "phien-9999-commit", "phien-26-treo"], ids=["docker-treo", "phien-chay-mai", "docker-treo-sat-han"])
def test_khoi_phuc_hoi_lai_khong_qua_5_phut_nhu_da_hua(tmp_path, hong):
    """Docker treo mà câu hỏi không có hạn, hay có hạn quá dài, thì người trực ngồi trước một màn hình đứng im trong lúc ứng dụng đang dừng.
    Câu hỏi tốn 13 giây, nghỉ 5 giây: câu thứ 14 bắt đầu ở giây 234, muộn nhất có thể, và Docker treo đúng ở nó."""
    may = _MayCsdl(tmp_path)
    kq = may.go(may.doi_soat(), hong=hong, gia_hoi=13)
    assert _ket_khoi_phuc(kq) == "chua-biet" and "tối đa 5 phút" in kq.stderr, _ra(kq)
    xong = int(_doc(tmp_path / "luc-xong"))
    if hong == "phien-26-treo":
        assert _doc(tmp_path / "hoi").splitlines()[-1] == f"{xong + 234} treo", _doc(tmp_path / "hoi")
    assert 230 <= int(_doc(tmp_path / "gio")) - xong <= 300, f"hỏi mất {int(_doc(tmp_path / 'gio')) - xong} giây"


def test_khoi_phuc_cac_han_gio_cong_lai_khong_qua_5_phut():
    """Lần hỏi cuối bắt đầu muộn nhất ASK_PAUSE giây sau ASK_UNTIL, rồi nó chạy hết hạn và còn lì thêm ASK_GRACE giây."""
    han = {ten: int(so) for ten, so in re.findall(r"(?m)^(ASK_[A-Z]+)=(\d+) ", _doc(_RESTORE_DB))}
    assert han.keys() == {"ASK_LIMIT", "ASK_GRACE", "ASK_PAUSE", "ASK_UNTIL"}, han
    assert 230 <= sum(han.values()) <= 300, han


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["check", "restore", "status"])
def test_khoi_phuc_docker_treo_tu_dau_thi_dung_som_va_moi_lenh_deu_co_han(tmp_path, lenh):
    """Lệnh treo mà không có hạn thì cửa sổ đóng rồi nó vẫn giữ khoá, không lượt nào sau đó chạy được."""
    may = _MayCsdl(tmp_path)
    khoi_phuc = may.doi_soat()
    if lenh == "status":
        assert _ket_khoi_phuc(may.go(khoi_phuc)) == "xong"
    truoc, luc_dau = may.csdl(), int(_doc(tmp_path / "gio"))
    _ghi_tep(tmp_path / "treo", "")
    kq = may.go({"check": f"bash scripts/restore-db.sh check {_DUMP}", "restore": khoi_phuc, "status": "bash scripts/restore-db.sh status"}[lenh])
    assert kq.returncode == 1 and "KHÔI PHỤC XONG" not in kq.stdout and may.csdl() == truoc, _ra(kq)
    assert int(_doc(tmp_path / "gio")) - luc_dau <= 150, "đợi quá lâu mới nói"
    assert not (tmp_path / "khong-han").exists(), f"lệnh không có hạn: {_doc(tmp_path / 'khong-han')}"


@_can_bash_va_git
@pytest.mark.parametrize("hong", ["tat", "tat-truoc-commit"])
def test_khoi_phuc_luot_khac_da_khoi_phuc_sau_thi_status_noi_ve_luot_ay(tmp_path, hong):
    """Lượt trước hỏi không ra, cửa sổ đóng và khoá nhả. Lượt sau khôi phục trọn. Nghe là còn nguyên thì người trực khôi phục thêm lần nữa,
    xoá hết những gì người dùng vừa nhập."""
    may = _MayCsdl(tmp_path)
    assert _ket_khoi_phuc(may.go(may.doi_soat(), hong=hong, gia_hoi=60)) == "chua-biet"
    (tmp_path / "tat").unlink()
    assert _ket_khoi_phuc(may.go(may.doi_soat())) == "xong" and may.status() == "xong"


@_can_bash_va_git
def test_khoi_phuc_xong_roi_go_lai_lenh_cu_thi_khong_khoi_phuc_them_lan_nua(tmp_path):
    """Mũi tên lên rồi Enter ở cửa sổ cũ, lúc ứng dụng đã mở lại và đóng băng: lần khôi phục thứ hai xoá mọi thứ nhập sau lần đầu."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    assert _ket_khoi_phuc(may.go(lenh)) == "xong"
    assert _ket_khoi_phuc(may.go(lenh)) == "chua-doi-gi" and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_CU))
    assert may.status() == "xong", "lượt vừa bị từ chối chưa đổi gì: `status` phải nói về lượt trước nó"


@_can_bash_va_git
def test_khoi_phuc_csdl_co_hai_moc_thi_status_van_nhan_ra_luot_vua_xong(tmp_path):
    """Hai nhánh migration chưa gộp là hai mốc, và CSDL trả chúng ra theo thứ tự nào cũng được."""
    may = _MayCsdl(tmp_path)
    may.dat_ban_sao({**_CSDL_CU, "alembic_version (version_num)": ["moc_nhanh_b", "moc_nhanh_a"]})
    assert _ket_khoi_phuc(may.go(may.doi_soat())) == "xong" and may.status() == "xong"


@_can_bash_va_git
def test_khoi_phuc_luot_bi_tu_choi_khong_lam_moi_gio_cua_luot_truoc(tmp_path):
    """Một lượt deploy đã chen vào sau lần khôi phục, rồi lệnh cũ được gõ lại và bị từ chối. Dấu của lần khôi phục mà mang giờ mới thì
    `status` tưởng nó có sau lượt deploy ấy, và nói xong."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    assert _ket_khoi_phuc(may.go(lenh)) == "xong"
    _ghi_tep(tmp_path / "backups/deploy_sau.trang-thai", "")
    assert _ket_khoi_phuc(may.go(lenh)) == "chua-doi-gi" and may.status() == "luot-khac"


@_can_bash_va_git
@pytest.mark.parametrize("hong", ["", "tat"], ids=["da-bao-xong", "chua-biet"])
@pytest.mark.parametrize("chen_vao, tra_loi", [
    pytest.param("", "xong", id="khong-ai-chen-vao"),
    pytest.param("backups/deploy_sau.trang-thai", "luot-khac", id="luot-deploy"),
    pytest.param("ops/last-switch", "luot-khac", id="luot-doi-ban"),
    pytest.param("xoa ops", "luot-khac", id="khong-do-duoc"),
    pytest.param("moc", "luot-khac", id="ung-dung-ban-moi-mo-lai"),
])
def test_khoi_phuc_khoa_da_nha_ma_co_luot_khac_chen_vao_thi_dau_con_nguyen_cung_khong_duoc_tin(tmp_path, chen_vao, tra_loi, hong):
    """Một lượt deploy hay đổi bản đổi được lược đồ mà không đụng tới chú thích của CSDL. Backend của bản mới mở lại thì migration của nó chạy,
    và nó không để lại tệp nào."""
    may = _MayCsdl(tmp_path)
    kq = may.go(may.doi_soat(), hong=hong, gia_hoi=60 if hong else 1)
    assert _ket_khoi_phuc(kq) == ("chua-biet" if hong else "xong"), _ra(kq)
    (tmp_path / "tat").unlink(missing_ok=True)
    if chen_vao == "xoa ops":
        shutil.rmtree(tmp_path / "ops")
    elif chen_vao == "moc":
        may.dat_csdl({**_CSDL_CU, "alembic_version (version_num)": ["moc_moi"]})
    elif chen_vao:
        _ghi_tep(tmp_path / chen_vao, "")
    assert may.status() == tra_loi


@_can_bash_va_git
@pytest.mark.parametrize("chu_thich", ["", "restore-db-1", "CSDL 'thật' của \"trường\", đừng xoá\n$(exit) dòng hai"],
                         ids=["trong", "dau-cua-lan-truoc", "chu-bat-ky"])
def test_khoi_phuc_csdl_dang_mang_chu_thich_nao_thi_cau_ket_luan_cung_dung(tmp_path, chu_thich):
    may = _MayCsdl(tmp_path)
    _ghi_tep(tmp_path / "csdl/qlts_production/dau", chu_thich)
    lenh = may.doi_soat()
    assert _ket_khoi_phuc(may.go(lenh, hong="sql")) == "nguyen"
    assert _ket_khoi_phuc(may.go(lenh, hong="mat-ket-noi")) == "xong"


@_can_bash_va_git
@pytest.mark.parametrize("phien, hong", [
    pytest.param("9-khac", "", id="phien-cua-luot-truoc-con-chay"),
    pytest.param("2-khac", "", id="phien-cua-luot-truoc-commit-ngay-sau-khi-doc-dau-cu"),
    pytest.param("", "dau-cu", id="khong-doc-duoc-dau-cu"),
])
def test_khoi_phuc_chua_chac_luot_truoc_da_het_thi_luot_sau_khong_bat_dau(tmp_path, phien, hong):
    """Cửa sổ của lượt trước đóng thì khoá nhả, mà phiên của nó có thể còn chạy. Nó COMMIT trong lúc lượt sau đang chờ khoá bảng rồi lượt
    sau báo "còn nguyên" là sai."""
    may = _MayCsdl(tmp_path)
    lenh = may.doi_soat()
    if phien:
        _ghi_tep(tmp_path / "phien", f"{phien}\n")
    kq = may.go(lenh, hong=hong)
    assert _ket_khoi_phuc(kq) == "chua-bat-dau" and not (tmp_path / "nhan").exists(), _ra(kq)
    assert not (tmp_path / "backups/restore-db.state").exists()


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["check", "restore", "status"])
def test_khoi_phuc_khoa_ban_thi_chua_hoi_gi_docker(tmp_path, lenh):
    may = _MayCsdl(tmp_path)
    khoi_phuc = may.doi_soat()
    (tmp_path / "goi").unlink()
    _ghi_tep(tmp_path / "khoa-ban", "")
    kq = may.go({"check": f"bash scripts/restore-db.sh check {_DUMP}", "restore": khoi_phuc, "status": "bash scripts/restore-db.sh status"}[lenh])
    assert kq.returncode == 1 and "Khoá deploy đang bận" in kq.stdout and not (tmp_path / "goi").exists(), _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_status_khi_chua_co_luot_nao(tmp_path):
    kq = _MayCsdl(tmp_path).go("bash scripts/restore-db.sh status")
    assert kq.returncode == 1 and "chưa lượt khôi phục nào của script này đổi gì trong CSDL" in kq.stderr, _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_lam_dung_step_3_cua_8_1_la_xong(tmp_path):
    """Chạy nguyên các lệnh của Step 3 rồi chạy dòng mà `check` in ra. Sổ quên dừng một dịch vụ, hay gọi sai cách, thì dừng ở đây."""
    may = _MayCsdl(tmp_path)
    for dich_vu in _BA_DICH_VU_GHI:
        may.chay_dich_vu(dich_vu, f"qlts-{dich_vu}-1")
    khoi = _step_3_cua_8_1()
    gan = "\nBAN_SAO=prod_${DATE}_pre_cutover.dump   # lượt deploy thường: BAN_SAO=backups/pre_deploy_<giờ của lượt ấy>.sql\n"
    assert khoi.count(gan) == 1 and "exit" not in "".join(d for d in khoi.splitlines() if not d.startswith("#")), khoi
    kq = may.go(khoi, DATE="20260101")
    assert kq.returncode == 0 and not list((tmp_path / "chay").iterdir()), _ra(kq)
    assert _ket_khoi_phuc(may.go(kq.stdout.splitlines()[-1])) == "xong" and may.csdl() == _doc_ban_chup(_ban_chup(_CSDL_CU))


@_can_bash_va_git
def test_khoi_phuc_step_4_cua_8_1_chi_dua_ma_cu_len_khi_csdl_da_khoi_phuc_xong(tmp_path):
    """Dán Step 3 và Step 4 một lượt như các bước khác, hay đọc sót một dòng đỏ, là mã cũ lên trên lược đồ mới. Từ đó không bước nào phát hiện ra."""
    may, da_len = _MayCsdl(tmp_path), tmp_path / "da-len"
    _ghi_tep(tmp_path / "scripts" / "rollback-up.sh", 'echo "$*" >> da-len\n')
    kq = may.go(f"{_step_3_cua_8_1()}\n{_buoc_8_1('4')}", DATE="20260101")
    assert "Mã xác nhận: " in kq.stdout and kq.returncode == 1 and not da_len.exists(), _ra(kq)
    lenh = may.doi_soat()
    assert _ket_khoi_phuc(may.go(lenh, hong="sql")) == "nguyen"
    assert may.go(_buoc_8_1("4")).returncode == 1 and not da_len.exists()
    assert _ket_khoi_phuc(may.go(lenh)) == "xong"
    assert may.go(_buoc_8_1("4")).returncode == 0 and _doc(da_len) == "apply\n"


@_can_bash_va_git
def test_khoi_phuc_vao_csdl_khac_khong_lam_status_noi_csdl_chinh_da_xong(tmp_path):
    """Khôi phục bản chụp vào CSDL phụ để tra các dòng sẽ mất, thấy KHÔI PHỤC XONG rồi dán Step 4: mã cũ lên khi CSDL chính chưa hề khôi phục."""
    may, da_len, tag = _MayCsdl(tmp_path), tmp_path / "da-len", {"QLTS_ROLLBACK_TAG": _TAG_LUI}
    _kho_hai_ban(tmp_path)
    _ghi_tep(tmp_path / "scripts" / "rollback-up.sh", 'echo "$*" >> da-len\n')
    lenh = may.doi_soat()
    # Bản chụp ấy ở mốc của bản mới, mà cửa sổ đã đặt tag của bản cũ: CSDL phụ thì không phải so, mã cũ không chạy trên nó.
    kq = may.go("bash scripts/restore-db.sh check backups/before_restore_*.sql qlts_staging", **tag)
    assert kq.returncode == 0, _ra(kq)
    # Còn bản sao này đúng mốc của bản cũ: chỉ tên CSDL cho biết lượt ấy không phải của CSDL chính.
    assert _ket_khoi_phuc(may.go(may.doi_soat("qlts_staging"), **tag)) == "xong"
    assert may.go(_buoc_8_1("4"), **tag).returncode == 1 and not da_len.exists()
    # Hỏi về đúng CSDL phụ thì vẫn hỏi được, và lượt ấy không xoá dấu của CSDL chính.
    assert _ket_khoi_phuc(may.go("bash scripts/restore-db.sh status qlts_staging", **tag)) == "xong"
    assert _ket_khoi_phuc(may.go(lenh, **tag)) == "xong"
    kq = may.go(may.doi_soat("qlts_staging"), hong="tat-truoc-commit", gia_hoi=60)
    assert _ket_khoi_phuc(kq) == "chua-biet" and "hỏi lại bằng bash scripts/restore-db.sh status qlts_staging\n" in kq.stderr, _ra(kq)
    (tmp_path / "tat").unlink()
    assert may.status() == "xong" and _ket_khoi_phuc(may.go("bash scripts/restore-db.sh status qlts_staging")) == "nguyen"


@_can_bash_va_git
def test_khoi_phuc_go_ro_ten_csdl_chinh_thi_van_la_csdl_chinh(tmp_path):
    may = _MayCsdl(tmp_path)
    assert _ket_khoi_phuc(may.go(may.doi_soat("qlts_production"))) == "xong"
    assert may.status() == "xong" and _ket_khoi_phuc(may.go("bash scripts/restore-db.sh status qlts_production")) == "xong"
    # Đặt nhầm bản sao vào chỗ tên CSDL: dừng trước khi hỏi gì, đừng lấy nó làm tên tệp.
    kq = may.go(f"bash scripts/restore-db.sh status {_SQL}")
    assert kq.returncode == 1 and "tên CSDL chỉ có chữ" in kq.stderr, _ra(kq)


@_can_bash_va_git
def test_khoi_phuc_moi_lenh_docker_co_dung_han_cua_no(tmp_path):
    """Lần đọc bản sao lúc nạp phải đợi psql ghi: cắt nó ở hạn của một lần đọc thì CSDL nạp lâu hơn hạn ấy là không bao giờ khôi phục
    xong. Cửa sổ lệnh có sẵn biến trùng tên cũng không được làm đổi hạn nào."""
    may = _MayCsdl(tmp_path)
    kq = may.go(f"bash scripts/restore-db.sh check {_DUMP}", LIMIT="7")
    assert _ket_khoi_phuc(may.go(kq.stdout.splitlines()[-1], LIMIT="7")) == "xong", _ra(kq)
    han: dict[str, list[int]] = {}
    for dong in _doc(tmp_path / "han").splitlines():
        so, lenh = dong.split(" ", 1)
        loai = re.search(r"\b(pg_dump|pg_restore|psql -X -q|phien-giu-bang)\b", lenh)
        han.setdefault(loai[1] if loai else "câu hỏi", []).append(int(so))
    assert set(han.pop("câu hỏi")) == {60}, han
    # Phiên giữ bảng đứng không trong lúc đo, tức một lần chụp rồi một lần đọc bản sao.
    assert han == {"pg_dump": [900, 900], "pg_restore": [900, 900], "psql -X -q": [7200], "phien-giu-bang": [1800]}, han


@_can_bash_va_git
def test_khoi_phuc_dien_tap_o_5_5_dung_lenh_cua_8_1_va_khong_dung_toi_csdl_chinh(tmp_path):
    """§5.5 đo khôi phục được không và mất bao lâu: đo một lệnh khác thì kết quả ấy không nói gì về lúc lùi thật."""
    khoi = _doc(_RUNBOOK).split("\n### 5.5. ", 1)[1].split("```bash\n", 1)[1].split("\n```", 1)[0]
    muc, ghi_so = khoi.split("\n# Step 2: Verify count", 1)[0], khoi.split("\n# Step 3: ", 1)[1].split("\n", 1)[1]
    truoc, cho_ma, sau = muc.partition('MA="<mã xác nhận mà lệnh trên in ra>"\n')
    assert cho_ma, muc
    may = _MayCsdl(tmp_path)
    kq = may.go(truoc, DATE="20260101")
    ma = re.search(r"(?m)^Mã xác nhận: (\w+)\.", kq.stdout)
    assert ma, _ra(kq)
    # Dán cả khối một lượt mà khôi phục đỏ thì nhật ký diễn tập không được có dòng nào, kể cả khi cửa sổ còn số đo của lần trước.
    so = may.goc / "backup_rehearsal_log_20260101.md"
    kq = may.go(f"RESTORE_TIME=41\n{truoc}MA=sai\n{sau}\n{ghi_so}", DATE="20260101")
    assert "KHÔI PHỤC XONG" not in kq.stdout and "chưa in KHÔI PHỤC XONG" in kq.stderr and not so.exists(), _ra(kq)
    kq = may.go(f"{truoc}MA={ma[1]}\n{sau}\n{ghi_so}", DATE="20260101")
    assert "KHÔI PHỤC XONG" in kq.stdout and re.match(r"Restore time: \d+s, ", _doc(so)), _ra(kq)
    assert [may.csdl("qlts_staging"), may.csdl()] == [_doc_ban_chup(_ban_chup(b)) for b in (_CSDL_CU, _CSDL_MOI)]


@_can_khoa_that
def test_doi_ban_dong_lay_khoa_go_lai_trong_cua_so_dang_giu_khoa_van_duoc(tmp_path):
    """Cửa sổ đang giữ khoá chạy lại dòng ấy, hay chạy một script có dòng ấy, thì vẫn đi tiếp. Cửa sổ khác thì phải bị chặn. Dòng cuối giữ
    cho cửa sổ đầu còn sống: không có nó thì bash thay luôn mình bằng lệnh đứng cuối, tức là cửa sổ đang giữ khoá đã đóng."""
    khoa, dong = str(tmp_path / "khoa"), _lenh_dau(_step_0_cua_8_1())
    dong = dong.replace("/run/lock/qlts-deploy.lock", khoa)
    kq = subprocess.run([_BASH, "-c", f'{dong}\n{dong}\nbash -c "$1; echo giu-duoc"\n(exec 9>&-; bash -c "$1; echo chen-duoc")\necho cua-so-dau-con-song', "x", dong],
                        capture_output=True, text=True, timeout=30)
    assert "giu-duoc" in kq.stdout and "Khoá deploy đang bận" in kq.stdout and "chen-duoc" not in kq.stdout, _ra(kq)
    assert "cua-so-dau-con-song" in kq.stdout, _ra(kq)


@_can_khoa_that
def test_khoi_phuc_chay_trong_cua_so_dang_giu_khoa_khong_co_luc_nao_nha_khoa(tmp_path):
    """Một lượt khác đang đứng chờ đúng khoá ấy: khoá hở ra dù chỉ một chốc là nó chen vào, và ghi mới lọt vào giữa `check` và `restore`."""
    _MayCsdl(tmp_path)
    (tmp_path / "bin/flock").unlink()
    khoa, dong = (tmp_path / "khoa").as_posix(), _lenh_dau(_step_0_cua_8_1())
    lenh = (f'export MAY="$PWD" PATH="$PWD/bin:$PATH"\n{dong.replace("/run/lock/qlts-deploy.lock", khoa)}\necho giu\nread -r\n'
            f'bash scripts/restore-db.sh check {_DUMP} > ra-check\nbash -c "$(tail -n 1 ra-check)" > ra-restore\necho "$?"\nread -r')
    with subprocess.Popen([_BASH, "-c", lenh], cwd=str(tmp_path), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          env={**os.environ, "HONG": "", "GIA_HOI": "1"}) as cua_so:
        assert cua_so.stdout.readline() == "giu\n"
        with subprocess.Popen(["flock", khoa, "touch", str(tmp_path / "chen-vao")]) as cho:
            try:
                time.sleep(1)  # cho nó kịp đứng vào hàng chờ khoá
                print(file=cua_so.stdin, flush=True)
                assert cua_so.stdout.readline() == "0\n", _doc(tmp_path / "ra-check")
                time.sleep(1)
                assert cho.poll() is None and not (tmp_path / "chen-vao").exists(), "khoá đã nhả ra giữa chừng"
            finally:
                cua_so.stdin.close()
            assert cho.wait(30) == 0  # cửa sổ đóng thì khoá mới nhả


# ---------------------------------------------------------------------------
# RUNBOOK §8.1 Step 5, 5b, 7: đưa nginx về ảnh của bản cũ, làm tiếp được từ cửa sổ khác
# ---------------------------------------------------------------------------
# Step 5 đỏ là cửa sổ đóng, kể cả khi chỉ hỏng phần marker. Step 5b và Step 7 chạy trong cửa sổ mới, chỉ có `QLTS_ROLLBACK_TAG`: áp nhầm
# `qlts-nginx:local` lúc ấy là đưa ảnh của bản lỗi lên lại.
def _buoc_8_1(ten: str) -> str:
    """Nguyên văn một bước, từ dòng tiêu đề của nó tới tiêu đề bước kế."""
    muc = _doc(_RUNBOOK).split("\n### 8.1. ", 1)[1].split("\n### 8.2. ", 1)[0]
    khoi = re.findall(rf"(?ms)^# Step {ten}(?::| —).*?(?=^# Step \d\w?(?::| —)|^```$)", muc)
    assert len(khoi) == 1, (ten, khoi)
    return khoi[0]


_LENH_GIA_8_1 = {
    "bin/tar": "exit 0",
    "bin/sync": "exit 0",
    "bin/curl": 'echo "curl ${*: -1}" >> goi',
    "bin/docker": r"""echo "docker $*" >> goi
case "$*" in
    "image inspect --format {{.Id}} "*) awk -v ten="${*: -1}" '$1 == ten || $2 == ten { print $2; co = 1; exit } END { exit !co }' tag ;;
    "compose -f docker-compose.yml --env-file .env.production --profile production build nginx")
        [ "$HONG" != build ] || exit 1
        sed -i "s/^qlts-nginx:local .*/qlts-nginx:local sha256:dung-lai-$(cat nginx/nginx.conf)/" tag ;;
    *) echo "docker giả không biết lệnh này: $*" >&2; exit 64 ;;
esac""",
    "scripts/rollback-up.sh": 'echo "rollback-up $*" >> goi; cp .env.production env-luc-apply; echo "$DOMAIN" > domain-luc-apply; [ "$HONG" != marker ]',
    "scripts/nginx-apply.sh": 'echo "nginx-apply $1 ${QLTS_NGINX_ANH_GHIM-khong-co-bien} dong-bang=$NGINX_ADMISSION_FROZEN" >> goi; [ "$HONG" != ap ]',
}


class _Kho81:
    """Kho git thật có hai bản, đang ở bản mới. Bản kê v2 ghi ảnh nginx của bản cũ, bản kê v1 thì không."""

    def __init__(self, goc: Path, v2: bool = True):
        self.goc, self.ban_ke = goc, goc / f"rollback_manifest_{_TAG_LUI}.txt"
        for ban, cay in (("cu", {"nginx/nginx.conf": "cu"}), ("moi", {"nginx/nginx.conf": "moi", "nginx/templates/chi-ban-moi.template": "moi"})):
            for ten, than in {".gitignore": "nginx-test.env\n", "docker-compose.yml": ban, "docker-compose.rollback.yml": ban, **cay}.items():
                _ghi_tep(goc / ten, than)
            if ban == "cu":
                _git_8_5(goc, "init", "-q")
            _git_8_5(goc, "add", "-A")
            _git_8_5(goc, "commit", "-q", "-m", ban)
            if ban == "cu":
                _ghi_tep(self.ban_ke, f"# git-rev\t{_git_8_5(goc, 'rev-parse', 'HEAD')}\nbackend\tcid\tsha256:be\n" + "nginx\tcid\tsha256:cu\n" * v2)
        for ten, lenh in _LENH_GIA_8_1.items():
            _ghi_tep(goc / ten, f"#!/usr/bin/env bash\n{lenh}\n")
            (goc / ten).chmod(0o755)
        _ghi_tep(goc / "tag", "qlts-nginx:local sha256:cua-ban-loi\nqlts-nginx:pre sha256:cu\n")
        for ten in ("env", "backend_env", "frontend_env", "prod_env"):
            _ghi_tep(goc / f"{ten}_backup_20260101.txt", "")
        for ten in ("Backend_FastAPI/x", "frontend/x"):
            _ghi_tep(goc / ten, "")
        self.dat_co("false")  # bản sao chụp lúc chưa đóng băng
        _ghi_tep(goc / "prod_env_backup_20260101.txt", _doc(goc / ".env.production"))
        self.dat_co("true")

    def dat_co(self, co: str) -> None:
        _ghi_tep(self.goc / ".env.production", f"DOMAIN=ten-mien\nADMISSION_FROZEN={co}\nNGINX_ADMISSION_FROZEN={co}\n")

    def go(self, lenh: str, hong: str = "", **bien) -> subprocess.CompletedProcess:
        """Dán lệnh ấy vào một cửa sổ mới, chỉ có `QLTS_ROLLBACK_TAG` và `DATE`."""
        env = {k: v for k, v in os.environ.items() if "NGINX" not in k and k not in ("DOMAIN", "PRE_SHA")}
        return subprocess.run([_BASH, "-c", f'PATH="$PWD/bin:$PATH"\n{lenh}\necho "CUA-SO-CON-SONG rc=$?"'], cwd=str(self.goc), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60, env={**env, "HONG": hong, "DATE": "20260101", "QLTS_ROLLBACK_TAG": _TAG_LUI, **bien})

    def da_goi(self, *ten: str) -> list[str]:
        tep = self.goc / "goi"
        return [d for d in (_doc(tep).splitlines() if tep.exists() else []) if d.startswith(ten)]


@_can_bash_va_git
@pytest.mark.parametrize("v2, anh", [pytest.param(True, "sha256:cu", id="ban-ke-v2"), pytest.param(False, "sha256:dung-lai-cu", id="ban-ke-v1")])
@pytest.mark.parametrize("hong", ["", "marker"], ids=["tron", "chi-marker-hong"])
def test_doi_ban_8_1_step_5_xong_hay_chi_hong_marker_thi_cua_so_moi_ap_dung_anh_nginx_cua_ban_cu(tmp_path, v2, anh, hong):
    kho = _Kho81(tmp_path, v2)
    kq = kho.go(_buoc_8_1("5"), hong)
    assert ("CUA-SO-CON-SONG" in kq.stdout) == (not hong) and kho.da_goi("rollback-up", "nginx-apply") == ["rollback-up apply --no-deps"], _ra(kq)
    _ghi_tep(tmp_path / "tag", "qlts-nginx:local sha256:ai-do-vua-dung-lai\n")  # khoá rảnh giữa hai cửa sổ
    kq = kho.go(_buoc_8_1("5b"))
    assert "CUA-SO-CON-SONG rc=0" in kq.stdout and kho.da_goi("nginx-apply") == [f"nginx-apply ten-mien {anh} dong-bang=true"], _ra(kq)


def _da_lam_step_5(kho) -> None:
    kq = kho.go(_buoc_8_1("5"))
    assert "CUA-SO-CON-SONG rc=0" in kq.stdout, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("buoc", ["5b", "7"])
@pytest.mark.parametrize("canh, bien", [
    pytest.param(lambda k: None, {}, id="chua-lam-step-5"),
    # Tệp của lần trước còn đó, mà lượt này chưa đưa `nginx/` về bản cũ.
    pytest.param(lambda k: _ghi_tep(k.ban_ke.with_suffix(".nginx.txt"), "sha256:cu\n"), {}, id="nginx-con-o-ban-moi"),
    pytest.param(lambda k: [_da_lam_step_5(k), k.ban_ke.with_suffix(".nginx.txt").unlink()], {}, id="mat-ma-anh"),
    pytest.param(lambda k: [_da_lam_step_5(k), _ghi_tep(k.ban_ke.with_suffix(".nginx.txt"), "\n")], {}, id="ma-anh-rong"),
    pytest.param(lambda k: [_da_lam_step_5(k), _ghi_tep(k.goc / "nginx/nginx.conf", "sua tay")], {}, id="nginx-bi-sua"),
    pytest.param(lambda k: [_da_lam_step_5(k), _ghi_tep(k.goc / "nginx/nginx-test.env", "")], {}, id="nginx-co-tep-la-bi-gitignore"),
    pytest.param(lambda k: [_da_lam_step_5(k), k.ban_ke.unlink()], {}, id="mat-ban-ke"),
    pytest.param(_da_lam_step_5, {"QLTS_ROLLBACK_TAG": "pre-khac"}, id="sai-tag"),
    pytest.param(_da_lam_step_5, {"QLTS_ROLLBACK_TAG": ""}, id="quen-tag"),
])
def test_doi_ban_8_1_chua_chac_anh_nginx_cua_ban_cu_thi_khong_ap_gi(tmp_path, buoc, canh, bien):
    """Áp nhầm ảnh của bản lỗi thì bước trước đó báo gì cũng vô nghĩa. Từ chối thì cửa sổ, tức khoá deploy, vẫn phải còn."""
    kho = _Kho81(tmp_path)
    canh(kho)
    kq = kho.go(_buoc_8_1(buoc), **bien)
    assert not kho.da_goi("nginx-apply", "curl") and re.search(r"CUA-SO-CON-SONG rc=[1-9]", kq.stdout), _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("v2, hong, canh", [
    pytest.param(False, "build", lambda k: None, id="dung-lai-hong"),
    pytest.param(True, "", lambda k: _ghi_tep(k.goc / "tag", "qlts-nginx:local sha256:cua-ban-loi\n"), id="anh-ghim-khong-con"),
])
def test_doi_ban_8_1_step_5_khong_co_anh_nginx_cua_ban_cu_thi_khong_ghi_ma_anh_nao(tmp_path, v2, hong, canh):
    """Dựng lại hỏng thì `qlts-nginx:local` vẫn là ảnh của bản lỗi: ghi mã của nó xuống là Step 5b áp nó."""
    kho = _Kho81(tmp_path, v2)
    canh(kho)
    kq = kho.go(_buoc_8_1("5"), hong)
    assert "CUA-SO-CON-SONG" not in kq.stdout and not kho.ban_ke.with_suffix(".nginx.txt").exists() and not kho.da_goi("rollback-up"), _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("ban_sao", [
    pytest.param("ADMISSION_FROZEN=false\nNGINX_ADMISSION_FROZEN=false\nDOMAIN=ten-mien\n", id="hai-co-dang-mo"),
    pytest.param("DOMAIN=ten-mien", id="khong-co-dong-co-nao"),
])
def test_doi_ban_8_1_step_5_chep_env_cua_ban_cu_ve_ma_van_dong_bang(tmp_path, ban_sao):
    """Step 5 dựng lại backend theo tệp vừa chép về: để nguyên hai cờ của bản sao là mở cho ghi ngay giữa cửa sổ lùi."""
    kho = _Kho81(tmp_path)
    _ghi_tep(tmp_path / "prod_env_backup_20260101.txt", ban_sao)
    _da_lam_step_5(kho)
    luc_apply = sorted(_doc(tmp_path / "env-luc-apply").splitlines())
    assert luc_apply == ["ADMISSION_FROZEN=true", "DOMAIN=ten-mien", "NGINX_ADMISSION_FROZEN=true"], luc_apply


@_can_bash_va_git
def test_doi_ban_8_1_step_5_khong_de_bien_da_nap_o_step_1_thang_env_vua_chep_ve(tmp_path):
    _Kho81(tmp_path).go(_buoc_8_1("5"), DOMAIN="ten-mien-cua-ban-moi")
    luc_apply = _doc(tmp_path / "domain-luc-apply")
    assert luc_apply == "ten-mien\n", luc_apply


@_can_bash_va_git
@pytest.mark.parametrize("hong", ["", "marker"], ids=["tron", "chi-marker-hong"])
def test_doi_ban_8_1_step_7_mo_bang_tu_cua_so_moi_ma_van_giu_anh_cua_ban_cu(tmp_path, hong):
    """Không dựng lại nginx giữa cửa sổ lùi: ảnh được áp phải là đúng ảnh Step 5 đã ghi, dù `qlts-nginx:local` nay trỏ đi đâu."""
    kho = _Kho81(tmp_path)
    _da_lam_step_5(kho)
    _ghi_tep(tmp_path / "tag", "qlts-nginx:local sha256:ai-do-vua-dung-lai\n")
    kho.dat_co("false")
    (tmp_path / "goi").unlink()
    kq = kho.go(_buoc_8_1("7"), hong)
    if hong:  # sổ dặn: chạy tiếp từ dòng ngay sau lệnh vừa dừng, trong cửa sổ mới
        assert "CUA-SO-CON-SONG" not in kq.stdout and not kho.da_goi("nginx-apply"), _ra(kq)
        kq = kho.go(_buoc_8_1("7").split("rollback-up.sh apply --no-deps || exit 1\n", 1)[1])
    assert "CUA-SO-CON-SONG rc=0" in kq.stdout, _ra(kq)
    assert kho.da_goi("") == ["rollback-up apply --no-deps", "nginx-apply ten-mien sha256:cu dong-bang=false", "curl https://ten-mien/api/admissions/"], _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("tep", ["docker-compose.yml", "docker-compose.rollback.yml"])
def test_doi_ban_8_1_step_7_dung_khi_tep_compose_da_troi(tmp_path, tep):
    kho = _Kho81(tmp_path)
    _da_lam_step_5(kho)
    (tmp_path / "goi").unlink()
    _ghi_tep(tmp_path / tep, "sua tay")
    kq = kho.go(_buoc_8_1("7"))
    assert "CUA-SO-CON-SONG" not in kq.stdout and not kho.da_goi(""), _ra(kq)


@_can_bash_va_git
def test_doi_ban_8_1_nginx_khong_ap_duoc_thi_cua_so_van_con_va_khong_do_gi(tmp_path):
    kho = _Kho81(tmp_path)
    _da_lam_step_5(kho)
    kq = kho.go(_buoc_8_1("5b"), "ap")
    assert "CUA-SO-CON-SONG rc=1" in kq.stdout and kho.da_goi("nginx-apply") and not kho.da_goi("curl"), _ra(kq)


def test_doi_ban_8_1_step_5b_va_step_7_dung_mot_khoi_nginx():
    khoi = [re.findall(r"(?ms)^\(\n.*?^\)", _buoc_8_1(buoc)) for buoc in ("5b", "7")]
    assert len(khoi[0]) == 1 and khoi[0] == khoi[1], khoi


# Bản kê như deploy.sh Step 3b ghi, bản kê làm tay ở §5.4 không đẩy ảnh đi đâu, và bản kê có digest.
_COT_DIGEST = {"luot-deploy-thuong": "\tPENDING_DIGEST", "lam-tay-chi-tren-may": "",
               "co-digest": "\tghcr.io/favouritekid/qlts-{s}@sha256:" + "d" * 64}
_DOCKER_GIA_STEP_2 = r"""echo "docker $*" >> goi
case "$*" in
    "image inspect "*) [ "${*: -1}" != "qlts-$MAT_ANH:$TAG_THAT" ] || exit 1; echo "sha256:cu" ;;
    "login ghcr.io -u favouritekid --password-stdin") [ "$(cat)" = TOKEN-GIA ] ;;
    "compose "*" config --images") printf "qlts-%s:$TAG_THAT\n" backend celery-beat celery-worker frontend nginx ;;
    *) exit 1 ;;
esac"""


def _lam_step_2(goc: Path, ban_ke: str, cho: str, mat_anh: str = "", dut_luc_chep: bool = False) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Dán nguyên Step 2 và Step 2a, chỉ điền tag, với `rollback-preflight.sh` THẬT. `cho`: bản kê đang nằm ở đâu. `dut_luc_chep`: đã làm một lượt,
    mất cửa sổ lệnh đúng lúc đang chép nó về, nay làm lại."""
    kho = _Kho81(goc)
    sha = _git_8_5(goc, "rev-parse", "HEAD~1")
    kho.ban_ke.unlink()
    if cho:
        _ghi_tep(goc / cho.format(tag=_TAG_LUI) / kho.ban_ke.name, f"# schema-version\t2\n# git-rev\t{sha}\n" + "".join(
            f"{s}\tcid\tsha256:cu\tqlts-{s}:{_TAG_LUI}{_COT_DIGEST[ban_ke].format(s=s)}\n" for s in _NAM_DICH_VU))
    _ghi_tep(goc / "bin" / "docker", f"#!/usr/bin/env bash\n{_DOCKER_GIA_STEP_2}\n")
    _ghi_tep(goc / "scripts" / "rollback-preflight.sh", _doc(_PREFLIGHT))
    _ghi_tep(goc / "docker-compose.rollback.yml", _doc(_GOC / "docker-compose.rollback.yml"))
    khoi, dong_tag = _buoc_8_1("2") + _buoc_8_1("2a"), "export QLTS_ROLLBACK_TAG=pre-admission-cutover-${DATE} "
    assert khoi.count(dong_tag) == 1
    khoi = khoi.replace(dong_tag, f"export QLTS_ROLLBACK_TAG={_TAG_LUI} ").replace("/opt/qlts-ops/rollback/", "ops/")

    def lam() -> subprocess.CompletedProcess:
        return kho.go(f"exec < <(echo TOKEN-GIA)\n{khoi}", TAG_THAT=_TAG_LUI, MAT_ANH=mat_anh, DOCKER_CONFIG=(goc / "khong-co").as_posix(),
                      QLTS_ROLLBACK_TAG="")

    if dut_luc_chep:
        cp = goc / "bin" / "cp"
        _ghi_tep(cp, '#!/usr/bin/env bash\ntu="${@: -2:1}" den="${@: -1}"\n[ ! -d "$den" ] || den="$den/${tu##*/}"\nhead -c 40 "$tu" > "$den"; kill -9 "$PPID"\n')
        cp.chmod(0o755)
        kq = lam()
        assert "CUA-SO-CON-SONG" not in kq.stdout and not kho.da_goi(""), _ra(kq)
        cp.unlink()
    return lam(), kho.da_goi("docker login", "docker manifest inspect")


@_can_bash_va_git
@pytest.mark.parametrize("ban_ke, cho", [("luot-deploy-thuong", "ops/{tag}"), ("lam-tay-chi-tren-may", ".")],
                         ids=["luot-deploy-thuong", "lam-tay-chi-tren-may"])
def test_doi_ban_8_1_step_2_anh_chi_co_tren_may_thi_dat_ma_khong_hoi_registry(tmp_path, ban_ke, cho):
    """`deploy.sh` không đẩy ảnh đi đâu, chỉ ghi PENDING_DIGEST, và để bản kê ở thư mục của tag. Bắt đăng nhập registry, hay để preflight đòi digest,
    là đóng cửa sổ của một lần lùi mà ảnh cũ vẫn còn đủ."""
    kq, registry = _lam_step_2(tmp_path, ban_ke, cho)
    assert "CUA-SO-CON-SONG rc=0" in kq.stdout and "ĐẠT — tài sản rollback sẵn sàng" in kq.stdout and not registry, _ra(kq)
    assert (tmp_path / f"rollback_manifest_{_TAG_LUI}.txt").exists(), "các bước sau đọc bản kê ở chính thư mục này"


@_can_bash_va_git
def test_doi_ban_8_1_step_2_dut_luc_dang_chep_ban_ke_thi_lam_lai_la_duoc(tmp_path):
    """Bản kê cụt mà nằm đúng tên thì lần sau tưởng đã có, không chép nữa, còn preflight từ chối nó mãi: kẹt ngay giữa lúc đang đóng băng."""
    kq, _ = _lam_step_2(tmp_path, "luot-deploy-thuong", "ops/{tag}", dut_luc_chep=True)
    assert "CUA-SO-CON-SONG rc=0" in kq.stdout and "ĐẠT — tài sản rollback sẵn sàng" in kq.stdout, _ra(kq)


@_can_bash_va_git
def test_doi_ban_8_1_step_2_ban_ke_co_digest_thi_dang_nhap_roi_moi_hoi_registry(tmp_path):
    kq, registry = _lam_step_2(tmp_path, "co-digest", ".")
    assert "CUA-SO-CON-SONG" not in kq.stdout and "CHƯA CẤU HÌNH ĐĂNG NHẬP 'ghcr.io'" in kq.stderr, _ra(kq)  # registry giả không trả lời
    assert [d.split()[1] for d in registry] == ["login", "manifest"], registry


@_can_bash_va_git
@pytest.mark.parametrize("cho, mat_anh, loi", [
    pytest.param("", "", f"Không thấy bản kê của tag {_TAG_LUI}", id="nham-tag"),
    pytest.param("ops/{tag}", "frontend", f"qlts-frontend:{_TAG_LUI} không có trên máy", id="mat-mot-anh"),
])
def test_doi_ban_8_1_step_2_thieu_tai_san_cua_luot_deploy_thuong_thi_dung(tmp_path, cho, mat_anh, loi):
    kq, _ = _lam_step_2(tmp_path, "luot-deploy-thuong", cho, mat_anh)
    assert "CUA-SO-CON-SONG" not in kq.stdout and loi in kq.stdout + kq.stderr, _ra(kq)


def _chuyen_han_sang_tag(may, tu: str, sang: str) -> None:
    """Hai lệnh của §8.5. Lúc phải dùng tới chúng thì cửa sổ đang mang tag của lượt gần nhất, chứ không phải tag cũ hơn."""
    lenh = re.search(r"`(export QLTS_ROLLBACK_TAG=)\"<tag cũ hơn>\"` và `(echo [^`]+ > /opt/qlts-ops/rollback/last-switch)`", _muc_8_5())
    assert lenh, "sổ không còn hai lệnh chuyển hẳn sang tag cũ hơn"
    assert _chay_lenh_cua_so(may, f"{lenh[1]}{sang}\n{lenh[2]}", tu) == 0


@_can_bash_va_git
@pytest.mark.parametrize("canh", [
    pytest.param(lambda m: [m.dat_container("cu", *_NAM_DICH_VU[:4]), m.dat_co("false"), m.marker.unlink()], id="dung-ngay-sau-step-4"),
    pytest.param(lambda m: [m.dat_container("cu", *_NAM_DICH_VU), m.dat_co("false"), m.ghi_marker("cu"),
                            m.dat_container("cu", "backend", trang_thai="exited")], id="da-tron-ban-cu-roi-backend-bi-dung-tay"),
])
def test_doi_ban_sau_8_1_thi_nhan_tag_cua_luot_8_1_ay(tmp_path, canh):
    """§8.1 đã khôi phục CSDL về bản cũ. Đòi tag của lượt deploy sau (nó bị từ chối lúc dựng ảnh) là đưa bản kia lên trên lược đồ cũ."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_LUOT_SAU, "moi", "sau")
    lenh = _lenh_de_dau_cua_8_1()
    assert _chay_lenh_cua_so(may, lenh, _TAG_LUI) == 0
    assert _chay_lenh_cua_so(may, lenh, "") != 0, "cửa sổ mới chưa export tag: phải đỏ, và không được đè mất dấu đang có"
    may.dat_moc("moc_cu")
    canh(may)
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_sau_8_1_lam_bang_tag_lam_tay_thi_di_theo_loi_bao_van_ve_duoc_ban_cu(tmp_path):
    """Khối lệnh §8.1 đặt tag `pre-admission-cutover-…`, bản kê của tag ấy không nằm trong thư mục các tag lùi: dấu nó để lại không dùng
    được, và lượt gần nhất thành ra một lượt deploy đã bị từ chối lúc dựng ảnh. Theo tag ấy là đưa bản mới lên trên lược đồ cũ."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_LUOT_SAU, "moi", "sau")
    assert _chay_lenh_cua_so(may, _lenh_de_dau_cua_8_1(), "pre-admission-cutover-20260103") == 0
    may.dat_moc("moc_cu")
    may.dat_container("cu", *_NAM_DICH_VU[:4])
    may.dat_co("false")
    may.marker.unlink()
    _phai_dung_khi_chua_doi_gi(may, f"chỉ nhận tag của lượt gần nhất: {_TAG_LUOT_SAU}. ", "to-old")
    kq = _phai_dung_khi_chua_doi_gi(may, f"còn thiếu migration của bản {may.sha['moi']}. ", "to-old", QLTS_ROLLBACK_TAG=_TAG_LUOT_SAU)
    assert f"chạy to-old bằng tag của lượt đã đưa bản ấy lên, pre-{may.sha['moi'][:8]}-from-…" in kq.stderr, _ra(kq)
    _chuyen_han_sang_tag(may, _TAG_LUOT_SAU, _TAG_LUI)
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_csdl_ve_truoc_ca_hai_ban_cua_tag_thi_di_theo_so_van_ve_duoc_ban_cu(tmp_path):
    """Máy còn ở trọn bản thứ ba, CSDL đã về mốc của bản thứ nhất: hai tag đều bị từ chối, câu báo của tag này chỉ sang tag kia."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_LUOT_SAU, "moi", "sau")
    _ghi_tep(may.marker, _doc(may.marker).replace(may.sha["moi"], may.sha["sau"]))
    may.dat_moc("moc_cu")
    kq = _phai_dung_khi_chua_doi_gi(may, f"còn thiếu migration của bản {may.sha['moi']}. ", "to-old", QLTS_ROLLBACK_TAG=_TAG_LUOT_SAU)
    assert f"pre-{may.sha['moi'][:8]}-from-…" in kq.stderr, _ra(kq)
    kq = _phai_dung_khi_chua_doi_gi(may, f"máy đang ở bản {may.sha['sau']}", "to-old")
    assert f"pre-{may.sha['sau'][:8]}-from-…" in kq.stderr, _ra(kq)
    lenh = re.search(r"(?m)^- Báo `CSDL đang ở mốc.*? thì chạy `(mv /opt/qlts-ops/rollback/last-deploy\.marker\{,\.stale-tay\})` và hai lệnh ở gạch trên",
                     _muc_8_5())
    assert lenh and _chay_lenh_cua_so(may, lenh[1], _TAG_LUI) == 0, "sổ không còn lối ra cho ca này"
    _chuyen_han_sang_tag(may, _TAG_LUOT_SAU, _TAG_LUI)
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("cach", ["chet", "do"])
def test_doi_ban_lui_tung_ban_mot_ma_dut_o_chang_hai_thi_van_nhan_tag_dang_lam_do(tmp_path, cach):
    """Chặng hai dùng tag cũ hơn tag của chặng một. Đứt giữa chặng hai thì lượt gần nhất là chính nó, không phải lượt deploy sau cùng."""
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_LUOT_SAU, "moi", "sau")
    may.hong("thay-backend", cach)
    kq = may.chay("to-old")
    assert kq.returncode != 0, _ra(kq)
    may.het_hong()
    _phai_dung_khi_chua_doi_gi(may, f"chỉ nhận tag của lượt gần nhất: {_TAG_LUI}. ", "to-old", QLTS_ROLLBACK_TAG=_TAG_LUOT_SAU)
    _phai_dat(may, "to-old")


@_can_bash_va_git
def test_doi_ban_ban_cua_luot_gan_nhat_khong_len_noi_thi_lenh_trong_so_mo_duong_cho_tag_truoc(tmp_path):
    may = _MayGia(tmp_path)
    may.head_sang_ban_sau()
    may.tag_lui(_TAG_LUOT_SAU, "moi", "sau")
    may.dat_container("moi", *_BA_DICH_VU_GHI, trang_thai="exited")
    may.hong("thay-backend", "do")
    kq = may.chay("to-old", QLTS_ROLLBACK_TAG=_TAG_LUOT_SAU)
    assert kq.returncode != 0 and "CHƯA XONG" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dung_khi_chua_doi_gi(may, f"chỉ nhận tag của lượt gần nhất: {_TAG_LUOT_SAU}. ", "to-old")
    _chuyen_han_sang_tag(may, _TAG_LUOT_SAU, _TAG_LUI)
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("cay, anh_cu_con, cac_lenh", [
    pytest.param("dung-lai", False, ["to-old", "to-new"], id="cay-ban-moi-anh-cu-da-mat"),
    pytest.param("dung-lai", True, ["to-old", "to-new"], id="cay-ban-moi-anh-cu-con"),
    pytest.param("sau", False, ["to-old", "to-new"], id="cay-ban-sau-anh-cu-da-mat"),
    pytest.param("sau", False, ["to-new"], id="cay-ban-sau-anh-cu-da-mat-ve-thang-ban-moi"),
    pytest.param("sau", True, ["to-old", "to-new"], id="cay-ban-sau-anh-cu-con"),
])
def test_doi_ban_nginx_da_bi_dung_lai_tu_cay_nao_cung_ve_lai_duoc_ban_moi(tmp_path, cay, anh_cu_con, cac_lenh):
    """§6.1b dựng lại ảnh nginx từ cây của HEAD rồi áp: marker vẫn ghi ảnh trước đó. HEAD có khi đã sang một bản bị từ chối, nên ảnh đang
    chạy không phải của bản nào trong hai bản. Ảnh mà marker ghi hết tên thì Docker gỡ mất, trừ khi còn một tag khác giữ nó."""
    may = _MayGia(tmp_path)
    if cay == "sau":
        may.head_sang_ban_sau()
    may.dat_kho_anh("cu", "moi", cay)
    may.dat_container(cay, "nginx")
    may.gan_tag("qlts-nginx:local", cay, "nginx")
    if anh_cu_con:
        may.gan_tag("qlts-nginx:tag-khac", "moi", "nginx")
    else:
        may.go_anh("moi", "nginx")
        may.anh["moi"]["nginx"] = "script-dung-nginx"
    _ghi_tep(tmp_path / "ops" / f"kept-{may.sha['moi']}" / "nginx-build" / "nginx" / "templates" / "la.template", "một lượt trước bị ngắt để lại")
    so_lan_dung = []
    for lenh in cac_lenh:
        kq = _phai_dat(may, lenh)
        so_lan_dung.append(may.goi.count("compose build nginx"))
        assert (f"đang dựng lại nó từ nginx/ của bản {may.sha['moi']}" in kq.stdout) == bool(so_lan_dung[-1]), _ra(kq)
    assert so_lan_dung == [0 if anh_cu_con else 1, 0][: len(cac_lenh)], "chỉ dựng khi thiếu, và dựng một lần là giữ được"
    assert may.anh_cua_tag("qlts-nginx:local") == [f"{cay}-nginx"], "lượt gạt cần hay deploy sau còn dùng tên ấy"


_SUA_TAY = [pytest.param("./nginx.conf sua-tay\n", id="sua-mot-tep"), pytest.param("./templates/sua-tay.template x\n", id="them-mot-tep")]


def _dung_nginx_tu_cay_sua_tay(may: _MayGia, ban: str, phan_sua: str) -> None:
    """Ảnh nginx của `ban` có phần không nằm trong `nginx/` của nó trong git."""
    tep = may.goc / "may" / "noi-dung" / may.anh[ban]["nginx"]
    _ghi_tep(tep, "".join(d for d in _doc(tep).splitlines(True) if d.split()[0] != phan_sua.split()[0]) + phan_sua)


@_can_bash_va_git
@pytest.mark.parametrize("phan_sua", _SUA_TAY)
@pytest.mark.parametrize("dang_do", [False, True], ids=["may-con-nguyen", "deploy-do-giua-chung"])
def test_doi_ban_anh_nginx_ban_cu_khac_git_thi_khong_doi_dich_vu_nao(tmp_path, dang_do, phan_sua):
    """`nginx-apply.sh` chỉ nhận ảnh khớp `nginx/` của bản đích. Tới lượt nó mới biết thì bốn dịch vụ ứng dụng đã đổi xong."""
    may = _MayGia(tmp_path)
    _dung_nginx_tu_cay_sua_tay(may, "cu", phan_sua)
    if dang_do:
        may.dat_container("moi", *_BA_DICH_VU_GHI, trang_thai="exited")
    for s in _HAI_CSDL:  # biết được từ trước khi bật lại CSDL
        _ghi_tep(tmp_path / "may" / s, "exited goc\n")
    kq = _phai_dung_khi_chua_doi_gi(may, f"ảnh nginx của bản {may.sha['cu']} không khớp nginx/ của nó trong git", "to-old")
    assert "đang dở thì chạy to-new" in kq.stderr, _ra(kq)
    _phai_dat(may, "to-new")


@_can_bash_va_git
@pytest.mark.parametrize("con_anh_nen", [True, False], ids=["con-anh-nen", "anh-nen-da-bi-don"])
@pytest.mark.parametrize("phan_sua", _SUA_TAY)
def test_doi_ban_anh_nginx_ban_moi_khac_git_thi_giu_anh_dung_lai_tu_git(tmp_path, phan_sua, con_anh_nen):
    """Thiếu ảnh nền của bản mới thì phép so không thấy được tệp thừa. Giữ nhầm ảnh ấy là `to-new` về sau từ chối chính nó."""
    may = _MayGia(tmp_path)
    _dung_nginx_tu_cay_sua_tay(may, "moi", phan_sua)
    _ghi_tep(tmp_path / "may" / "anh-nen", "nen-moi\n" * con_anh_nen)
    kq = _phai_dat(may, "to-old")
    assert "phần sửa tay ấy KHÔNG theo sang" in kq.stderr and may.goi.count("compose build nginx") == 1, f"{may.goi}\n{_ra(kq)}"
    may.anh["moi"]["nginx"] = "script-dung-nginx"
    for lenh in ("to-new", "to-old", "to-new"):
        _phai_dat(may, lenh)
        assert "compose build nginx" not in may.goi, may.goi


@_can_bash_va_git
def test_doi_ban_anh_nginx_ban_moi_khac_git_ma_khong_dung_lai_duoc_thi_van_lui_duoc(tmp_path):
    """Đường về bản cũ là đường cấp cứu. Còn `to-new` về sau thì bị từ chối trước khi đổi gì, và có lối đi tiếp."""
    may = _MayGia(tmp_path)
    _dung_nginx_tu_cay_sua_tay(may, "moi", "./nginx.conf sua-tay\n")
    may.hong("dung-nginx", "do")
    kq = _phai_dat(may, "to-old")
    assert "giữ ảnh cũ: to-new sẽ từ chối nó" in kq.stderr, _ra(kq)
    may.het_hong()
    kq = _phai_dung_khi_chua_doi_gi(may, f"ảnh nginx giữ cho bản {may.sha['moi']} không khớp nginx/ của nó trong git", "to-new")
    assert "Về trọn bản cũ bằng to-old" in kq.stderr, _ra(kq)
    _phai_dat(may, "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("hong", [
    pytest.param(lambda m: m.hong("so-anh-moi-nginx", "do"), id="phep-so-do"),
    pytest.param(lambda m: m.hong(f"lay-nginx-{m.sha['moi']}", "do"), id="git-khong-ra-duoc-cay"),
    pytest.param(lambda m: [_ghi_tep(m.goc / "may" / "anh-nen", ""), m.hong("keo-nen-moi", "do")], id="khong-keo-lai-duoc-anh-nen"),
])
def test_doi_ban_khong_so_duoc_anh_nginx_ban_moi_thi_van_lui_va_giu_dung_anh_ay(tmp_path, hong):
    """Không so được khác với LỆCH: chưa có gì nói ảnh ấy hỏng, nên không thay nó bằng ảnh khác."""
    may = _MayGia(tmp_path)
    hong(may)
    kq = _phai_dat(may, "to-old")
    assert "Không so được ảnh nginx của bản mới" in kq.stderr and "to-new có thể từ chối nó" in kq.stderr, _ra(kq)
    assert "compose build nginx" not in may.goi and may.anh_cua_tag(f"qlts-nginx:kept-{may.sha['moi']}") == ["moi-nginx"], may.goi
    may.het_hong()
    _phai_dat(may, "to-new")


@_can_bash_va_git
@pytest.mark.parametrize("canh, dat", [
    pytest.param(lambda m: None, True, id="khop"),
    pytest.param(lambda m: _dung_nginx_tu_cay_sua_tay(m, "cu", "./nginx.conf sua-tay\n"), False, id="khac-git"),
    pytest.param(lambda m: m.go_anh("cu", "nginx"), False, id="anh-khong-con-tren-may"),
    pytest.param(lambda m: m.hong("anh-nen", "do"), False, id="khong-keo-duoc-anh-nen"),
    pytest.param(lambda m: _ghi_tep(m.ban_ke, _doc(m.ban_ke).replace(m.sha["cu"], "c" * 40)), False, id="git-khong-ra-duoc-cay"),
    pytest.param(lambda m: _ghi_tep(m.ban_ke, re.sub(r"(?m)^nginx\t.*\n", "", _doc(m.ban_ke))), True, id="ban-ke-v1-khong-ghi-anh-nginx"),
    pytest.param(None, False, id="ban-ke-khong-o-thu-muc-nay"),
])
def test_doi_ban_8_1_so_anh_nginx_truoc_khi_cham_csdl(tmp_path, canh, dat):
    """§8.1 đổi nginx sau cùng: tới lúc ấy mới bị từ chối thì CSDL và ứng dụng đã lùi xong. Thiếu bản kê mà coi như bản kê v1 thì cũng vậy:
    Step 5 đọc chính tệp ấy ở chính thư mục này."""
    truoc_step_3 = _doc(_RUNBOOK).split("\n### 8.1. ", 1)[1].split("\n# Step 3: Restore DB", 1)[0]
    khoi = truoc_step_3.split("|| exit 1\n\n# Ảnh nginx trong bản kê", 1)[1].split("\n\n", 1)[0].split("\n", 1)[1]
    may = _MayGia(tmp_path)
    if canh is not None:
        canh(may)
        shutil.copy(may.ban_ke, may.repo)
    (tmp_path / "tam").mkdir()
    kq = subprocess.run([_BASH, "-c", f'PATH="$(cd ../bin && pwd):$PATH"\n{khoi}\necho di-tiep'], cwd=str(may.repo), capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=60,
                        env={**os.environ, "QLTS_ROLLBACK_TAG": _TAG_LUI, "TMPDIR": (tmp_path / "tam").as_posix()})
    assert ("di-tiep" in kq.stdout) == dat == (kq.returncode == 0) == ("CSDL còn nguyên — DỪNG" not in kq.stdout), _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_khong_so_duoc_anh_nginx_ban_dich_thi_dung_truoc_khi_doi_gi(tmp_path, lenh):
    may = _may_con_phai_doi_ban(tmp_path, lenh)
    ban = _BAN_CUA_LENH[lenh]
    may.hong(f"so-anh-{ban}-nginx", "do")
    _phai_dung_khi_chua_doi_gi(may, f"không so được ảnh nginx của bản {may.sha[ban]} với nginx/ của nó trong git", lenh)
    may.het_hong()
    _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_lan_lui_sau_giu_anh_dang_chay_chu_khong_phai_anh_lan_truoc(tmp_path):
    """Cùng một commit được deploy lại sau lần lùi đầu: bản kê cũ còn đó, nhưng máy nay chạy bộ ảnh khác."""
    may = _MayGia(tmp_path)
    for lenh in _BAN_CUA_LENH:
        _phai_dat(may, lenh)
    may.dat_kho_anh("cu", "moi", "dung-lai")
    may.dat_container("dung-lai", *_NAM_DICH_VU)
    may.ghi_marker("dung-lai")
    may.anh["moi"] = may.anh["dung-lai"]
    for lenh in _BAN_CUA_LENH:
        _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_hai_tag_cua_cung_mot_ban_thi_dung_tag_nao_cung_ve_duoc(tmp_path):
    """Lượt deploy đầu đỏ, lượt sau đạt: hai tag cùng ghi một bản cũ, một bản mới."""
    may = _MayGia(tmp_path)
    may.tag_lui(_TAG_LUOT_SAU)
    _phai_dat(may, "to-old")
    _phai_dat(may, "to-new", QLTS_ROLLBACK_TAG=_TAG_LUOT_SAU)


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_may_do_dang_thi_tag_nao_cua_cung_hai_ban_cung_dung_duoc(tmp_path, lenh):
    """Người trực cầm tag của lượt đầu. Từ chối nó rồi chỉ sang tag lượt sau thì cũng ra đúng hai bản ấy."""
    may = _MayGia(tmp_path)
    may.tag_lui(f"{_TAG_LUI[:26]}-20990102T210000Z")
    may.dat_container("moi", *_BA_DICH_VU_GHI, trang_thai="exited")
    kq = _phai_dat(may, lenh)
    assert "Sau tag này còn lượt" not in kq.stderr, _ra(kq)


@_can_bash_va_git
def test_doi_ban_hai_tag_cung_ban_moi_ma_khac_ban_cu_thi_la_hai_luot(tmp_path):
    """Bản mới lên thay bản cũ, bị lùi, rồi lên thay một bản khác: `to-old` của hai tag ấy đưa về hai bản khác nhau."""
    may = _MayGia(tmp_path)
    tag = f"{_TAG_LUI[:12]}-from-0ccccccc-20990102T210000Z"
    may.tag_lui(tag)
    may.dat_container("moi", *_BA_DICH_VU_GHI, trang_thai="exited")
    _phai_dung_khi_chua_doi_gi(may, f"chỉ nhận tag của lượt gần nhất: {tag}. ", "to-old")


@_can_bash_va_git
@pytest.mark.parametrize("dich_vu", ["backend", "nginx"])
def test_doi_ban_khong_giu_duoc_ban_moi_thi_dung_va_noi_cach_van_lui(tmp_path, dich_vu):
    """Ảnh nginx thì dựng lại được, trừ khi không kéo được ảnh nền. Tag giữ bản mới của một lượt trước không thay được cho nó: chưa ai so nó
    với cây của bản mới."""
    may = _MayGia(tmp_path)
    may.go_anh("moi", dich_vu)
    if dich_vu == "nginx":
        may.dat_kho_anh("cu", "moi", "sau")
        may.go_anh("moi", dich_vu)
        may.gan_tag(f"qlts-nginx:kept-{may.sha['moi']}", "sau", "nginx")
        may.hong("dung-nginx", "do")
    kq = _phai_dung_khi_chua_doi_gi(may, f"không giữ được ảnh {dich_vu} của bản mới", "to-old")
    assert f"đổi tên {may.marker.as_posix()} rồi chạy lại" in kq.stderr, _ra(kq)
    may.marker.rename(f"{may.marker}.stale-tay")
    _phai_dat(may, "to-old")
    _phai_dung_khi_chua_doi_gi(may, "chưa lần nào giữ được ảnh của bản mới", "to-new")


@_can_bash_va_git
@pytest.mark.parametrize("cho, cach", [("gan-tag", "do"), ("gan-tag", "chet"), ("ghi-ban-ke", "do"), ("ghi-ban-ke", "chet")])
def test_doi_ban_dut_giua_luc_giu_ban_moi_thi_chua_doi_gi_va_chay_lai_duoc(tmp_path, cho, cach):
    may = _MayGia(tmp_path)
    may.hong(cho, cach)
    truoc = may.trang_thai()
    kq = may.chay("to-old")
    assert kq.returncode != 0 and may.trang_thai() == truoc, _ra(kq)
    assert may.goi in ([], ["nginx-anh-nen chuan-bi toi-da-60", "so-anh-nginx moi-nginx"]), _ra(kq)
    assert cach == "chet" or "Lượt này CHƯA đổi gì." in kq.stderr, _ra(kq)
    may.het_hong()
    for lenh in _BAN_CUA_LENH:
        _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_anh_ban_moi_bi_don_tay_thi_dung_truoc_khi_doi_gi(tmp_path):
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    may.go_anh("moi", "frontend")
    _phai_dung_khi_chua_doi_gi(may, "giả: mất ảnh frontend", "to-new")


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_ten_noi_giu_ban_moi_khong_phai_la_tag_lui(tmp_path, lenh):
    """Nó nằm cùng chỗ với các tag lùi nên người trực chép nhầm được, mà nó chỉ ghi một bản."""
    may = _MayGia(tmp_path)
    _phai_dat(may, "to-old")
    _phai_dung_khi_chua_doi_gi(may, "phải ghi hai commit của kho này", lenh, QLTS_ROLLBACK_TAG=f"kept-{may.sha['moi']}")


# --- Năm dịch vụ và hai CSDL phải chạy liền được một lúc ------------------------------------------------------------------------
def _may_con_phai_doi_ban(goc: Path, lenh: str, **han: int) -> _MayGia:
    """Máy mà `lenh` còn phải thay đủ năm container mới xong. Ca nào đặt STEADY khác 0 cũng phải chạy cho cả hai lệnh."""
    may = _MayGia(goc)
    if lenh == "to-new":
        _phai_dat(may, "to-old")
    may.dat_script(**han)
    return may


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
@pytest.mark.parametrize("dich_vu", ["celery-worker", "celery-beat", "nginx"])
def test_doi_ban_dich_vu_chet_lap_thi_khong_bao_xong(tmp_path, dich_vu, lenh):
    """Không có healthcheck thì `up --wait` trả về ngay khi container vừa chạy, và hỏi lúc nào cũng thấy nó đang chạy. Docker đợi 2 giây
    mới trả lời: 2 giây ấy không phải là thời gian dịch vụ đã chạy."""
    may = _may_con_phai_doi_ban(tmp_path, lenh, STEADY=2)
    may.hong(f"chet-lap-{dich_vu}", "2")
    kq = may.chay(lenh)
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout and f"{dich_vu} không chạy liền được 2 giây" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, lenh)
    assert may.goi == [], "hết chết lặp thì không còn gì phải đổi"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_dich_vu_vua_len_thi_doi_no_chay_lien_du_lau_moi_bao_xong(tmp_path, lenh):
    may = _may_con_phai_doi_ban(tmp_path, lenh, STEADY=5)
    _phai_dat(may, lenh)
    vua_len = max((tmp_path / "may" / s).stat().st_mtime for s in _NAM_DICH_VU)
    assert time.time() - vua_len > 4, "script đếm theo giây nguyên, nên liền 5 giây là trên 4 giây thật"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_dich_vu_da_dat_khoi_dong_lai_trong_luc_doi_dich_vu_khac_thi_doi_lai_no(tmp_path, lenh):
    """celery-worker chạy liền đủ lâu rồi, script còn đợi frontend thì nó khởi động lại: phải thấy nó chạy liền đủ lâu thêm lần nữa."""
    may = _may_con_phai_doi_ban(tmp_path, lenh, STEADY=6)
    may.hong("khoi-dong-lai-luc-doi", "celery-worker frontend\n")
    _phai_dat(may, lenh)
    assert not (tmp_path / "hong" / "khoi-dong-lai-luc-doi").exists(), "tiền đề sai: chưa dịch vụ nào khởi động lại"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
@pytest.mark.parametrize("luc, dich_vu, ket", [
    ("truoc-ung-dung", "nginx", "exited"), ("sau-do-trang", "celery-worker", "running"), ("sau-do-trang", "nginx", "running"),
    ("sau-do-trang", "nginx", "exited"), ("sau-do-trang", "redis", "running"), ("sau-do-trang", "postgres", "running"),
    ("hoi-csdl", "celery-worker", "running"), ("hoi-csdl", "nginx", "exited")])
def test_doi_ban_dich_vu_chet_giua_lan_do_cuoi_thi_chua_bao_xong(tmp_path, luc, dich_vu, ket, lenh):
    """Phép đo trước vừa đạt xong thì nó chết: phép đo ấy không nói được gì về nó nữa."""
    may = _may_con_phai_doi_ban(tmp_path, lenh, STEADY=5)
    may.hong(f"doi-luc-{luc}", f"{dich_vu} {ket}\n")
    kq = may.chay(lenh)
    assert _doc(tmp_path / "may" / dich_vu).startswith(ket), "tiền đề sai: chưa có dịch vụ nào chết"
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout and f"{dich_vu} không chạy liền được 5 giây" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, lenh)
    if (dich_vu, ket) != ("nginx", "exited"):
        assert may.goi == [], "không còn gì phải đổi, chỉ còn phải đo lại"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
@pytest.mark.parametrize("cho, cach, ra", [
    # Vừa được thấy là chạy liền đủ lâu thì nó thôi trả lời.
    pytest.param("hong-luc-truoc-ung-dung", "khong-khoe-postgres \n", '"database":{"status":"down"}', id="postgres-treo"),
    pytest.param("hong-luc-truoc-ung-dung", "khong-khoe-redis \n", '"redis_cache":{"status":"down"}', id="redis-treo"),
    pytest.param("hong-luc-truoc-ung-dung", "khong-khoe-redis LOADING Redis is loading the dataset in memory\n", '"redis_cache":{"status":"down"}',
                 id="redis-dang-nap-du-lieu"),
    # Hỏi ngay trong container thì vẫn trả lời.
    pytest.param("mat-mang-postgres", "", '"database":{"status":"down"}', id="postgres-dut-khoi-mang"),
    pytest.param("mat-mang-redis", "", '"redis_cache":{"status":"down"}', id="redis-dut-khoi-mang"),
    pytest.param("mat-mang-celery-worker", "", '"celery_broker":{"status":"down"}', id="celery-worker-dut-khoi-mang"),
    pytest.param("502-detailed", "", "ra 502", id="khong-toi-duoc-backend"),
    pytest.param("dut-detailed", "", "ra 200", id="dut-khi-dang-tra-loi"),
])
def test_doi_ban_ung_dung_chua_toi_duoc_phan_nao_thi_chua_bao_xong(tmp_path, cho, cach, ra, lenh):
    """Container nào cũng đang chạy, `/health` và `/login` vẫn 200 vì không hỏi tới phần ấy, còn Docker thì không biết, hay gần một phút nữa mới biết."""
    may = _may_con_phai_doi_ban(tmp_path, lenh)
    may.hong(cho, cach)
    kq = may.chay(lenh)
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout, _ra(kq)
    assert re.search(rf"DỪNG: ứng dụng chưa tới được đủ postgres, redis và celery-worker: /health/detailed .*{re.escape(ra)}", kq.stderr), _ra(kq)
    may.het_hong()
    _phai_dat(may, lenh)
    assert may.goi == [], "không còn gì phải đổi, chỉ còn phải đo lại"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
@pytest.mark.parametrize("cho, cach, vi", [
    # Ứng dụng dùng lại kết nối đã mở nên vẫn đáp là tới được, tới lúc cần thêm kết nối mới hỏng.
    pytest.param("hong-luc-sau-ung-dung", "khong-khoe-postgres", "postgres không trả lời được", id="postgres-thoi-nhan-ket-noi-moi"),
    pytest.param("hong-luc-sau-ung-dung", "khong-khoe-redis ERR max number of clients reached", "redis không trả lời được", id="redis-thoi-nhan-ket-noi-moi"),
    pytest.param("hong-luc-sau-ung-dung", "502-login", "/login ra '502'", id="giao-dien-treo"),
    pytest.param("doi-luc-sau-ung-dung", "celery-beat exited", "năm dịch vụ và marker chưa ở trọn bản", id="celery-beat-chet"),
])
def test_doi_ban_hong_trong_luc_doi_ung_dung_thi_chua_bao_xong(tmp_path, cho, cach, vi, lenh):
    """Đợi ứng dụng có khi tới hai phút: thứ gì chỉ được đo trước lần đợi ấy, hay chỉ hỏi qua ứng dụng, thì hỏng lúc ấy không ai thấy."""
    may = _may_con_phai_doi_ban(tmp_path, lenh)
    may.hong(cho, f"{cach}\n")
    kq = may.chay(lenh)
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout and f"DỪNG: {vi}" in kq.stderr, _ra(kq)
    may.het_hong()
    _phai_dat(may, lenh)
    if cho == "hong-luc-sau-ung-dung":
        assert may.goi == [], "không còn gì phải đổi, chỉ còn phải đo lại"


@_can_bash_va_git
@pytest.mark.parametrize("lenh", ["to-old", "to-new"])
def test_doi_ban_mat_redis_keo_celery_beat_chet_theo_thi_van_noi_la_redis(tmp_path, lenh):
    """Mất redis thì celery-beat tự chết rồi được Docker dựng lên. Gọi tên nó là chỉ người trực xem sai chỗ: ứng dụng đã đáp redis `down`."""
    may = _may_con_phai_doi_ban(tmp_path, lenh, STEADY=5)
    may.hong("mat-mang-redis")
    may.hong("doi-luc-sau-ung-dung", "celery-beat running\n")
    kq = may.chay(lenh)
    assert kq.returncode != 0 and "HOÀN TẤT" not in kq.stdout and "không chạy liền được" not in kq.stderr, _ra(kq)
    assert re.search(r'DỪNG: ứng dụng chưa tới được đủ .*"redis_cache":\{"status":"down"\}', kq.stderr), _ra(kq)


@_can_bash_va_git
def test_doi_ban_celery_worker_tra_loi_cham_vai_lan_thi_hoi_lai_chu_khong_bao_do(tmp_path):
    """Ứng dụng chỉ đợi celery-worker một giây, mà nó đang bận thì trả lời chậm hơn thế: báo đỏ ngay là đỏ oan giữa lúc lùi bản."""
    may = _may_con_phai_doi_ban(tmp_path, "to-old", READY_LIMIT=60)
    may.hong("tre-celery-worker", "2\n")
    _phai_dat(may, "to-old")
    assert _doc(tmp_path / "hong" / "tre-celery-worker") == "0\n", "tiền đề sai: nó chưa trả lời chậm lần nào"


# Hỏi CSDL không được mà nói tới khôi phục thì phải nói rõ ai mới được khôi phục: làm theo khi nó đang lành là mất dữ liệu.
_CHUA_KHOI_PHUC = "không đọc được mốc lược đồ của CSDL, hoặc nó đang khôi phục dở dang. Chưa ai khôi phục nó thì đừng khôi phục: "


@_can_bash_va_git
@pytest.mark.parametrize("dung_canh, vi, lenh, cua_so", [
    pytest.param(lambda m: m.hong("sai-cum"), "không thấy container postgres", ["to-old"], {}, id="sai-cum"),
    pytest.param(None, "chưa export QLTS_ROLLBACK_TAG", ["to-old"], {"QLTS_ROLLBACK_TAG": ""}, id="chua-dat-tag"),
    pytest.param(None, "không có bản kê", ["to-old"], {"QLTS_ROLLBACK_TAG": "pre-la"}, id="tag-la"),
    pytest.param(None, "cách dùng", [], {}, id="thieu-lenh"),
    pytest.param(None, "cách dùng", ["lui"], {}, id="lenh-la"),
    pytest.param(None, "cách dùng", ["to-old", "backend"], {}, id="thua-doi-so"),
    pytest.param(lambda m: _ghi_tep(m.ban_ke, _doc(m.ban_ke).replace(m.sha["cu"], m.sha["moi"])), "không có bản cũ nào để về. Lượt ấy đỏ giữa chừng thì chạy to-new bằng tag",
                 ["to-old"], {}, id="tag-cua-luot-deploy-lai-dung-ban-ay"),
    *(pytest.param(lambda m, b=ban: _ghi_tep(m.ban_ke, _doc(m.ban_ke).replace(m.sha[b], "c" * 40)), "phải ghi hai commit của kho này",
                   ["to-old"], {}, id=f"ban-ke-ghi-sha-la-cho-ban-{ban}") for ban in ("cu", "moi")),
    pytest.param(lambda m: _ghi_tep(m.ban_ke, re.sub(r"(?m)^nginx\t.*\n", "", _doc(m.ban_ke))), "không có ảnh nginx",
                 ["to-old"], {}, id="ban-ke-khong-co-nginx"),
    pytest.param(lambda m: _ghi_tep(m.ban_ke, re.sub(r"(?m)^(?!#|nginx).*\n", "", _doc(m.ban_ke))), "không có dịch vụ ứng dụng",
                 ["to-old"], {}, id="ban-ke-khong-co-ung-dung"),
    pytest.param(lambda m: _ghi_tep(m.env, "RUN_MIGRATIONS_ON_STARTUP=true\n"), "thiếu DOMAIN", ["to-old"], {},
                 id="tep-env-thieu-domain"),
    pytest.param(lambda m: m.hong("keo-nen-cu", "do"), "giả: keo-nen-cu đỏ", ["to-old"], {}, id="khong-keo-duoc-anh-nen"),
    *(pytest.param(lambda m, c=cho: m.hong(c, "do"), "không dựng được cây riêng", ["to-old"], {}, id=f"git-khong-ra-duoc-{cho}")
      for cho in ("lay-nginx", "lay-compose")),
    *(pytest.param(lambda m, s=s: m.hong(f"bat-{s}", "do"), f"không bật lại được container {s}", ["to-old"], {}, id=f"csdl-khong-len-{s}")
      for s in _HAI_CSDL),
    *(pytest.param(lambda m, s=s: _ghi_tep(m.goc / "may" / "do-dang", f"{s}\n"), f"có hơn một container {s}", ["to-old"], {}, id=f"hai-container-{s}")
      for s in _HAI_CSDL),
    pytest.param(lambda m: m.hong("hoi-container-redis", "do"), "không hỏi được Docker về container của redis", ["to-old"], {},
                 id="khong-hoi-duoc-container-redis"),
    pytest.param(lambda m: m.hong("doc-moc", "do"), _CHUA_KHOI_PHUC, ["to-old"], {}, id="khong-doc-duoc-moc"),
    pytest.param(lambda m: m.dat_moc(), _CHUA_KHOI_PHUC, ["to-old"], {}, id="bang-moc-khong-co-dong-nao"),
    pytest.param(lambda m: m.hong("doc-migration", "do"), "không đọc được các migration của bản", ["to-old"], {}, id="khong-doc-duoc-migration"),
    pytest.param(lambda m: m.hong("hoi-tao-do", "do"), "không hỏi được Docker có container nào tạo dở", ["to-old"], {},
                 id="khong-hoi-duoc-container-tao-do"),
    pytest.param(lambda m: m.hong("ten-cum", "do"), "không đọc được tên cụm Compose", ["to-old"], {}, id="khong-doc-duoc-ten-cum"),
    pytest.param(lambda m: m.hong("hoi-mot-lan", "do"), "không hỏi được Docker có migration nào còn chạy", ["to-old"], {},
                 id="khong-hoi-duoc-migration"),
    pytest.param(lambda m: [m.tag_lui(_TAG_SAU_CUNG), m.hong("hoi-container-backend", "do")], "không hỏi được Docker về container của backend", ["to-old"], {},
                 id="khong-hoi-duoc-may-con-nguyen"),
    pytest.param(lambda m: (m.goc / "ops" / "last-switch").mkdir(), "không ghi được", ["to-old"], {}, id="khong-ghi-duoc-luot-doi-ban"),
    pytest.param(None, "cách dùng", ["before-deploy"], {}, id="lenh-da-bo"),
])
def test_doi_ban_dung_truoc_khi_doi_gi(tmp_path, dung_canh, vi, lenh, cua_so):
    may = _MayGia(tmp_path)
    if dung_canh is not None:
        dung_canh(may)
    _phai_dung_khi_chua_doi_gi(may, vi, *lenh, **cua_so)


@_can_bash_va_git
def test_doi_ban_khoa_vua_ban_ma_nay_khong_con_ai_giu(tmp_path):
    """Không có ai để dừng thì đừng nói đang dừng ai: người trực sẽ đi tìm một lượt không hề có."""
    may = _MayGia(tmp_path)
    may.hong("khoa")
    kq = _phai_dung_khi_chua_doi_gi(may, "Chạy lại đúng lệnh này", "to-old")
    assert "dừng nó" not in kq.stderr, _ra(kq)


@_can_bash_va_git
@pytest.mark.parametrize("tep", [("",), (".sha256",), ("", ".sha256")], ids=["tat-may-chua-kip-niem-phong", "chi-con-niem-phong", "niem-phong-lech"])
def test_doi_ban_ke_hoach_do_cua_luot_truoc_thi_lap_lai(tmp_path, tep):
    """`plan` không ghi đè, `apply` luôn từ chối kế hoạch hỏng: để nguyên thì chạy lại bao nhiêu lần cũng đỏ."""
    may = _MayGia(tmp_path)
    for lenh, tag in (("to-old", _TAG_LUI), ("to-new", f"kept-{may.sha['moi']}")):
        for duoi in tep:
            _ghi_tep(may.cay_rieng / f"rollback_plan_{tag}.txt{duoi}", "do\n")
        _phai_dat(may, lenh)


# --- Kho: đang có gì dở trong đó cũng đổi bản được, và để nguyên -------------------------------------------------------------
def _stage_khac_tep_tren_dia(may: _MayGia) -> None:
    _ghi_tep(may.repo / "nginx" / "nginx.conf", "phan da git add")
    _git_8_5(may.repo, "add", "--", "nginx/nginx.conf")
    _ghi_tep(may.repo / "nginx" / "nginx.conf", "phan tren dia")


@_can_bash_va_git
@pytest.mark.parametrize("dang_do", [
    pytest.param(_stage_khac_tep_tren_dia, id="sua-tay-va-git-add-khac-nhau"),
    pytest.param(lambda m: shutil.rmtree(m.repo / "nginx"), id="mat-ca-thu-muc-nginx"),
    pytest.param(lambda m: [_ghi_tep(m.repo / "nginx" / t, "la") for t in ("templates/la.template", "nginx-test.env")], id="tep-ngoai-git"),
    pytest.param(lambda m: _ghi_tep(m.repo / ".git" / "index.lock", ""), id="git-dang-bi-khoa"),
    pytest.param(lambda m: _ghi_tep(m.repo / "docker-compose.yml", "dang sua"), id="tep-compose-sua-tay"),
    pytest.param(lambda m: _ghi_tep(m.env, _doc(m.env) + "RUN_MIGRATIONS_ON_STARTUP=True\n"), id="tep-env-hai-dong-co"),
    pytest.param(lambda m: _ghi_tep(m.env, "DOMAIN=nginx-test.local"), id="tep-env-khong-co-co"),
])
def test_doi_ban_khong_phu_thuoc_va_khong_dung_toi_phan_dang_do_trong_kho(tmp_path, dang_do):
    """`chay()` so kho trước với sau ở mọi lượt; ca này lo vế còn lại: phần dở dang không cản được việc lùi."""
    may = _MayGia(tmp_path)
    dang_do(may)
    for lenh in _BAN_CUA_LENH:
        _phai_dat(may, lenh)


@_can_bash_va_git
def test_doi_ban_nguon_nginx_con_sot_cua_luot_truoc_thi_lay_lai_tu_dau(tmp_path):
    """Lượt trước bị ngắt khi đang chép, hay có người thêm tệp vào: lấy đè lên thì tệp thừa ở lại và cổng nội dung từ chối mãi."""
    may = _MayGia(tmp_path)
    _ghi_tep(may.cay_rieng / "nginx" / "templates" / "la.template", "la")
    _phai_dat(may, "to-old")


@_can_khoa_that
def test_doi_ban_cay_rieng_chi_tro_toi_tep_env_chu_khong_chep_ra(tmp_path):
    """Chép ra thì mỗi tag lùi giữ một bản mật khẩu, và lượt sau đọc bản đã cũ."""
    may = _MayGia(tmp_path, khoa_that=True)
    _phai_dat(may, "to-old")
    tep = may.cay_rieng / ".env.production"
    assert tep.is_symlink() and tep.resolve() == may.env.resolve()


def _muc_8_5() -> str:
    return _doc(_GOC / _TAI_LIEU_CHAM_PRODUCTION[0]).split("\n### 8.5. ", 1)[1].split("\n## ", 1)[0]


def test_muc_8_5_chi_dung_lenh_ma_script_nhan():
    """Người trực chép lệnh từ sổ: sổ nhắc lệnh mà script không nhận, hay thiếu một lệnh, là hỏng đúng lúc cần."""
    muc = _muc_8_5()
    nhan = re.search(r"^case \"\$ACTION\" in\n    ([a-z| -]+)\) ;;$", _doc(_GOC / "scripts" / "rollback-keep-data.sh"), re.M)
    assert nhan, "không đọc được danh sách lệnh trong script"
    assert set(re.findall(r"scripts/rollback-keep-data\.sh ([\w-]+)", muc)) == set(nhan[1].split(" | "))


def test_muc_8_5_loi_bao_nao_duoc_giai_thich_cung_la_loi_script_dang_in():
    """Người trực tìm trong sổ đúng những chữ vừa hiện ra: đổi câu ở script mà quên sổ thì gạch ấy không ai tìm thấy nữa."""
    script = _doc(_GOC / "scripts" / "rollback-keep-data.sh")
    script = script.replace("$STEADY", re.search(r"(?m)^STEADY=(\d+)", script)[1])
    loi = re.findall(r"(?m)^- (?:Báo|`to-new` báo)[^`\n]*`([^`]+)` ⇒", _muc_8_5())
    assert len(loi) == 14, loi
    la = [c for c in loi if not re.search(".*".join(re.escape(k) for k in c.split("…")), script)]
    assert not la, f"script không in câu nào như vậy: {la}"
    deploy = _doc(_GOC / "scripts" / "deploy.sh")
    loi = re.findall(r"`(mở lại container cũ [^`]+)`", _muc_8_5())
    assert len(loi) == 2 and all(c in deploy for c in loi), f"deploy.sh không in câu nào như vậy: {loi}"


def test_so_dan_dung_celery_worker_thi_xem_viec_dang_chay_ca_truoc_lan_sau():
    """Dừng celery-worker là mất việc nó đang chạy dở. Trước khi dừng: xem nhật ký rồi chờ, đủ lâu cho việc dài nhất, không chen lượt chạy nào vào
    giữa, vì trong lúc chạy nó nhận thêm việc mà không ai xem. Dừng rồi: xem lại, ghi việc đã mất, rồi mới bật lên và chạy lại lệnh đổi bản. Lệnh
    kia xoá container ấy cùng nhật ký, nên trước nó cũng dừng và ghi. Không dùng `restart`: chưa ai kịp xem thì nó đã nhận việc tiếp."""
    app = _GOC / "Backend_FastAPI" / "app"
    han = [int(s) for tep in (app / "celery_app.py", *(app / "tasks").glob("*.py"))
           for s in re.findall(r"(?m)^ *(?:TASK_TIME_LIMIT_SECONDS = |(?:task_)?time_limit=)(\d+)", _doc(tep))]
    dung = "`docker stop qlts-celery-worker-1`"
    gach = [d for ten in _TAI_LIEU_VAN_HANH for d in _doc(_GOC / ten).splitlines()
            if re.search(r"docker (container )?(stop|restart|kill) [^`]*celery-worker", d)]
    assert len(han) >= 3 and gach, "tiền đề sai: không đọc được hạn của việc, hay sổ không còn chỗ nào dặn như vậy"
    for d in gach:
        assert not re.search(r"docker (container )?(restart|kill) [^`]*celery-worker", d), "phải dừng hẳn rồi mới xem lại được"
        truoc, co_dung, sau = d.partition(dung)
        _, co_xem, doi = truoc.rpartition("xem `docker logs --since 1h qlts-celery-worker-1`")
        assert co_dung and co_xem and "`received`" in doi, truoc[-300:]
        assert int(re.search(r"lâu nhất (\d+) phút", doi)[1]) * 60 >= max(han), doi
        assert "chạy lại" not in doi, doi
        xem_lai, co_chay_lai, roi = sau.partition("chạy lại đúng lệnh")
        assert co_chay_lai and "xem lại nhật ký" in xem_lai and "vào biên bản" in xem_lai, sau[:400]
        assert "vào biên bản" in xem_lai.partition("docker start")[0], "bật lên rồi mới ghi thì việc mới lẫn vào"
        truoc_lenh_kia, co_lenh_kia, cuoi = roi.partition("chạy lệnh kia")
        assert co_lenh_kia and re.search(re.escape(dung) + ".*xem lại và ghi", truoc_lenh_kia), roi[:300]
        assert "Bản kia cũng vậy thì báo owner" in cuoi, "thiếu lối ra cuối thì người trực đổi qua đổi lại mãi"


# ---------------------------------------------------------------------------
# Cổng phải là LỆNH CHẶN, không phải một dòng chữ
# ---------------------------------------------------------------------------
_THOAT_SAU_HOAC = re.compile(r"\bexit\b\s*(?P<ma>[^\s;}\"']*)")


def _la_lenh_chan(dong: str) -> bool:
    """Nhánh THẤT BẠI của dòng này có thoát KHÁC 0 không.

    Bốn hình dạng đều trượt, và cả bốn đều đã gặp ngoài đời:

      * `A && echo "…"` — chỉ chạy khi A THÀNH CÔNG. A hỏng thì im lặng hoàn
        toàn. Đây đúng là ca `valid-until-phai-la-lenh-chan`: cổng in đủ chữ để
        người đọc tin là đã chặn, trong khi nó chưa chặn lần nào (approval trễ
        17 giây vì thế).
      * `A || echo "…"` — có nhánh hỏng, nhưng nhánh đó IN RỒI ĐI TIẾP. Tinh vi
        hơn hẳn ca `&&` vì nó *trông* như một cổng.
      * `A` trần — chỉ đặt mã thoát cho dòng CUỐI của script.
      * `A || { …; exit 0; }` — dừng và báo THÀNH CÔNG. Tệ hơn không có cổng,
        vì nó dừng đúng lúc rồi in ra màu xanh.

    Cố ý KHÔNG nhận `git status --porcelain` làm cổng dù nó là dòng người ta hay
    viết ra: nó chỉ in. Toàn bộ quyết định ② của owner nằm ở chỗ ấy.
    """
    if "||" not in dong:
        return False
    sau = dong.split("||", 1)[1]
    m = _THOAT_SAU_HOAC.search(sau)
    if m is None:
        return False
    return m.group("ma") != "0"


# Những phép hỏi TRẠNG THÁI mà tài liệu dùng làm cổng. Mỗi mẫu ở đây là một câu
# hỏi mà câu trả lời "không đạt" PHẢI dừng quy trình.
#
# `git rev-parse` cố ý hẹp lại thành `--verify`: `git rev-parse HEAD` ở §5.4 là
# một phép ĐỌC để ghi manifest, không phải cổng, và bắt nó `|| exit 1` là vô
# nghĩa. `git status` KHÔNG có mặt — nó chỉ in, và đó là cả vấn đề.
_CONG_TRANG_THAI_CAY = [
    (
        re.compile(r"\bgit\s+diff\s+--quiet\b"),
        "so cây làm việc với một mốc git",
    ),
    (
        re.compile(r"\bgit\s+ls-files\s+--others\b"),
        "hỏi tệp untracked (thứ `git diff` KHÔNG BAO GIỜ thấy)",
    ),
    (
        re.compile(r"\bgit\s+rev-parse\s+--verify\b"),
        "kiểm một ref còn phân giải được",
    ),
    (
        re.compile(r"\bdocker\s+image\s+inspect\b[^\n]*\{\{\.Id\}\}"),
        "đối chiếu image ID thật",
    ),
]

# Sàn §11: guard phải NHÌN THẤY thứ nó canh. Xoá sạch cổng rồi guard xanh vì
# "không có dòng nào vi phạm" là đúng cái bẫy mà mục này tồn tại để chặn.
_SAN_CONG_TRANG_THAI = 10


def test_moi_cong_trang_thai_deu_la_lenh_chan_khong_phai_dong_chu():
    """Đổi `|| { … exit 1; }` thành `&& echo …` (hoặc `|| echo …`) phải ĐỎ.

    Owner chốt vòng 2: điều kiện trước Step 7 và cổng git-status phải là **lệnh
    chặn thật**, không phải chú thích và không phải một dòng in. Test này canh
    đúng HÌNH DẠNG ấy, tách khỏi câu hỏi "cổng có tồn tại không" (test kế bên)
    để mỗi bất biến có một đột biến giết riêng.
    """
    pham = []
    da_thay = 0
    for ten in _TAI_LIEU_CHAM_PRODUCTION:
        d = _GOC / ten
        if not d.is_file():
            continue
        for so, dong in _lenh_ghep_trong_tai_lieu(d):
            for mau, mo_ta in _CONG_TRANG_THAI_CAY:
                if not mau.search(dong):
                    continue
                da_thay += 1
                if not _la_lenh_chan(dong):
                    pham.append(
                        f"{ten}:{so}: cổng «{mo_ta}» KHÔNG chặn — nhánh thất "
                        f"bại không `exit` khác 0: {dong.strip()[:100]}"
                    )
    assert da_thay >= _SAN_CONG_TRANG_THAI, (
        f"chỉ thấy {da_thay} cổng trạng thái trong tài liệu chạm production "
        f"(sàn {_SAN_CONG_TRANG_THAI}) — cổng đã bị xoá bớt, hoặc bộ đọc lệnh "
        "không còn nhìn thấy chúng. Guard xanh ở đây là xanh vô nghĩa."
    )
    assert not pham, (
        "cổng chỉ IN ra chứ không chặn — quy trình chạy tiếp như thể đã đạt:\n  "
        + "\n  ".join(pham)
    )


# `build nginx` dựng từ CÂY LÀM VIỆC. Cây bẩn ⇒ phần trôi lên thẳng production.
# Nên mọi `build nginx` phải có CẢ HAI cổng đứng trước, vì chúng mù ở hai chỗ
# khác nhau: `git diff` không thấy untracked, `git ls-files --others` không thấy
# tệp được theo dõi đã bị sửa.
_CAP_CONG_TRUOC_BUILD = [
    (
        re.compile(r"\bgit\s+diff\s+--quiet\b"),
        "`git diff --quiet <mốc> -- nginx/ …` (tệp được theo dõi bị sửa/xoá)",
    ),
    (
        re.compile(r"\bgit\s+ls-files\s+--others\b[^\n]*nginx/"),
        "`git ls-files --others -- nginx/` (tệp untracked — `COPY` nhặt, "
        "`git diff` không thấy)",
    ),
]

# CỐ Ý chỉ một tệp. `PRODUCTION_DEPLOY_GUIDE.md:149` cũng có `build nginx` +
# `nginx-apply.sh` mà KHÔNG có cổng cây sạch — đã đo. Nó nằm ngoài phạm vi sửa
# của đợt này (một lát khác đang giữ tệp), nên thay vì nới luật cho vừa hiện
# trạng, nợ được ghim bằng một phép kiểm NGƯỢC ở cuối test: ngày cổng được thêm
# vào guide, CI đỏ và bảo đưa tên nó sang danh sách trên.
_TAI_LIEU_BAT_BUOC_CONG_CAY_SACH = [
    "Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md",
]
_TAI_LIEU_CON_NO_CONG_CAY_SACH = [
    "Documents/PRODUCTION_DEPLOY_GUIDE.md",
]


def test_moi_build_nginx_deu_co_cong_cay_sach_chan_truoc():
    """Xoá cổng mà giữ `build nginx` = dựng cây bẩn lên production, im lặng.

    Hiệu lực của một cổng hết khi gặp MỘT trong hai mốc — cùng luật với
    `test_moi_loi_goi_nginx_apply_deu_co_build_nginx_dung_truoc`:
      * hết khối ``` (khối là đơn vị người trực chép ra chạy);
      * một lệnh git VIẾT LẠI CÂY (`_GIT_VIET_LAI_CAY`) — sau `git checkout
        "$PRE_SHA" -- nginx/` thì phép so cũ nói về một cây không còn tồn tại.

    Vế thứ hai chính là chỗ HAI LUỒNG tách nhau, và guard cố ý KHÔNG ép chúng
    dùng chung một lệnh: luồng bình thường so với `HEAD`, luồng rollback (sau
    `git checkout`) so với `$PRE_SHA`. Ép `HEAD` vào Step 5 sẽ đỏ ở đúng ca đang
    làm đúng, và người trực sẽ học cách bỏ qua cổng.
    """
    pham = []
    da_soi = 0
    for ten in _TAI_LIEU_BAT_BUOC_CONG_CAY_SACH:
        d = _GOC / ten
        assert d.is_file(), f"{ten}: không còn tệp — guard mất đối tượng"
        khoi_cua = _chi_so_khoi(d)
        # (chỉ số cổng) ➜ {khối đã có cổng ấy còn hiệu lực}
        con_hieu_luc: dict[int, set[int]] = {i: set() for i in range(len(_CAP_CONG_TRUOC_BUILD))}
        thay_build = 0
        for so, dong in _lenh_ghep_trong_tai_lieu(d):
            khoi = khoi_cua.get(so)
            if _GIT_VIET_LAI_CAY.search(_bo_chuoi(dong)):
                for tap in con_hieu_luc.values():
                    tap.clear()
            for i, (mau, _) in enumerate(_CAP_CONG_TRUOC_BUILD):
                if mau.search(dong) and _la_lenh_chan(dong):
                    con_hieu_luc[i].add(khoi)
            if not _la_build_nginx(dong):
                continue
            thay_build += 1
            for i, (_, ten_cong) in enumerate(_CAP_CONG_TRUOC_BUILD):
                if khoi not in con_hieu_luc[i]:
                    pham.append(
                        f"{ten}:{so}: `build nginx` chạy mà chưa có cổng CHẶN "
                        f"{ten_cong} nào còn hiệu lực đứng trước (cùng khối "
                        f"```, sau mốc git gần nhất)"
                    )
        assert thay_build, (
            f"{ten}: không thấy `build nginx` nào — guard đang canh hụt, không "
            "phải tài liệu đã sạch"
        )
        da_soi += 1
    assert da_soi == len(_TAI_LIEU_BAT_BUOC_CONG_CAY_SACH)
    assert not pham, (
        "`build nginx` dựng từ CÂY LÀM VIỆC; thiếu cổng là đưa phần trôi lên "
        "production giữa cửa sổ đóng băng:\n  " + "\n  ".join(pham)
    )

    # Ratchet cho món nợ đã đo, không phải một ngoại lệ vĩnh viễn.
    for ten in _TAI_LIEU_CON_NO_CONG_CAY_SACH:
        d = _GOC / ten
        if not d.is_file():
            continue
        co_cong = any(
            mau.search(dong) and _la_lenh_chan(dong)
            for so, dong in _lenh_ghep_trong_tai_lieu(d)
            for mau, _ in _CAP_CONG_TRUOC_BUILD
        )
        assert not co_cong, (
            f"{ten} nay ĐÃ có cổng cây sạch dạng lệnh chặn — chuyển tên nó từ "
            "_TAI_LIEU_CON_NO_CONG_CAY_SACH sang _TAI_LIEU_BAT_BUOC_CONG_CAY_SACH "
            "để luật áp thật. Đây là tin tốt, không phải hồi quy."
        )


def test_claude_md_khong_day_lenh_production_cham_nginx():
    """CLAUDE.md tự mâu thuẫn thì phần đọc trước sẽ thắng.

    Mục Docker ở đầu tệp dạy `--profile production up -d` trần, trong khi mục
    "Nginx & Deploy" ở cuối nói nginx chỉ được áp qua `nginx-apply.sh`. Phần
    được đọc trước là phần đầu — và nó cuốn nginx vào, thay thẳng container
    đang phục vụ bằng một cấu hình chưa đo lần nào.

    Chỉ soi dòng CHẠM PRODUCTION: mục dev cố ý dùng `docker compose up -d` với
    override, áp luật production lên đó là bẻ gãy hướng dẫn đúng.
    """
    if not _CLAUDE_MD.is_file():
        pytest.skip("không có CLAUDE.md")
    pham = _up_d_cham_nginx(_CLAUDE_MD, chi_production=True)
    assert not pham, (
        "CLAUDE.md dạy lệnh production chạm thẳng nginx:\n  " + "\n  ".join(pham)
    )
    assert "nginx-apply.sh" in _doc(_CLAUDE_MD), (
        "CLAUDE.md phải chỉ đường áp nginx qua cổng candidate"
    )


# Tệp hướng dẫn mà agent đọc NGUYÊN VĂN rồi làm theo — lệnh production dạy sai ở
# đây đi thẳng ra máy chủ. Guard trước chỉ soi CLAUDE.md gốc, trong khi AGENTS.md
# dạy `docker compose --profile production up -d` trần suốt nhiều tháng mà CI vẫn
# xanh. Danh sách TƯỜNG MINH chứ không rglob: cây làm việc tại máy có thể chứa
# worktree lồng và node_modules mang CLAUDE.md/AGENTS.md không thuộc kho này.
_TEP_HUONG_DAN_AGENT = [
    "CLAUDE.md",
    "AGENTS.md",
    "Backend_FastAPI/CLAUDE.md",
    "frontend/CLAUDE.md",
]

# Dấu hiệu một lệnh CHẠM PRODUCTION. Mục DEV cố ý dùng `docker compose up -d`
# với override — áp luật production lên đó là bẻ gãy hướng dẫn đúng.
_DAU_HIEU_PRODUCTION = ("--profile production", ".env.production")


def _lenh_production_thieu_f(duong: Path) -> list[str]:
    r"""Lệnh compose CHẠM PRODUCTION trong khối ``` mà thiếu `-f docker-compose.yml`.

    Đi qua `_lenh_ghep_trong_tai_lieu` nên: dòng nối `\` được ghép thành MỘT
    lệnh; chú thích cuối dòng bị cắt (chữ `-f docker-compose.yml` nằm trong lời
    nhắc không được tính là đã ghim); dòng chú thích, dòng ngoài khối và dòng có
    van `CO-Y-LENH-CHET` không bị soi — đó là chỗ để viết câu CẤM.
    """
    return [
        f"{so}: {d.strip()[:90]}"
        for so, d in _lenh_ghep_trong_tai_lieu(duong)
        if any(dau in d for dau in _DAU_HIEU_PRODUCTION)
        and _co_lenh_compose(d)
        and "-f docker-compose.yml" not in d
    ]


def test_claude_md_lenh_production_ghim_docker_compose_yml():
    """Thiếu `-f docker-compose.yml` là Compose tự nạp override DEV lên production.

    Soi MỌI tệp trong `_TEP_HUONG_DAN_AGENT`, không chỉ CLAUDE.md gốc.
    """
    if not _CLAUDE_MD.is_file():
        pytest.skip("không có CLAUDE.md")
    # Có CLAUDE.md gốc tức là đang đứng trên cả cây kho; khi ấy một tệp trong danh
    # sách mà vắng là ĐỎ, không lặng lẽ bỏ qua — đổi tên AGENTS.md mà guard vẫn
    # xanh là guard đã thôi canh nó.
    vang = [t for t in _TEP_HUONG_DAN_AGENT if not (_GOC / t).is_file()]
    assert not vang, (
        f"tệp hướng dẫn agent trong danh sách không tồn tại: {vang} — "
        "sửa `_TEP_HUONG_DAN_AGENT` cùng lúc với việc đổi tên/xoá tệp"
    )
    tep = [_GOC / t for t in _TEP_HUONG_DAN_AGENT]
    assert _CLAUDE_MD in tep, (
        "danh sách tệp hướng dẫn không còn chứa CLAUDE.md gốc — guard đang canh hụt"
    )
    pham = [
        f"{p.relative_to(_GOC).as_posix()}:{x}"
        for p in tep
        for x in _lenh_production_thieu_f(p)
    ]
    assert not pham, (
        "lệnh production trong tệp hướng dẫn agent thiếu `-f docker-compose.yml`:\n  "
        + "\n  ".join(pham)
    )


def _tep_md(tmp_path: Path, *dong: str) -> Path:
    p = tmp_path / "HUONG_DAN.md"
    p.write_text("\n".join(dong) + "\n", encoding="utf-8")
    return p


# Mỗi ca vi phạm ĐÚNG MỘT bất biến (CLAUDE.md §3), và mỗi ca ĐỎ có một ca đối
# chứng XANH chỉ khác nó đúng chỗ ấy — nếu không thì không biết guard đỏ vì gì.
@pytest.mark.parametrize(
    "ten_ca, dong",
    [
        (
            "production_thieu_f",
            [
                "```bash",
                "docker compose --env-file .env.production --profile production up -d --wait backend",
                "```",
            ],
        ),
        # Biến thể tinh vi: dòng 1 có `docker compose` mà không có dấu hiệu
        # production, dòng 2 có dấu hiệu mà không có `docker compose` — kiểm
        # từng dòng thì không thấy gì cả.
        (
            "production_thieu_f_noi_dong",
            [
                "```bash",
                "docker compose \\",
                "    --env-file .env.production up -d --wait backend",
                "```",
            ],
        ),
        # Chữ `-f docker-compose.yml` chỉ nằm trong chú thích cuối dòng.
        (
            "f_chi_nam_trong_chu_thich",
            [
                "```bash",
                "docker compose --env-file .env.production up -d --wait backend  # -f docker-compose.yml",
                "```",
            ],
        ),
        # Nợ Codex K3 (08-12) — bộ đọc CŨ bỏ dòng chú thích / dòng trống rồi nối xuyên, và cắt chú thích TRƯỚC khi xét `\`:
        # cả năm hàng dưới đây từng XANH sai (guard thấy `-f docker-compose.yml` mà bash không chạy nó cùng lệnh).
        # `-f` đứng SAU chú thích chen giữa lệnh nối: bash đóng lệnh ở chú thích.
        (
            "production_thieu_f_chu_thich_chen_giua_noi_dong",
            [
                "```bash",
                "docker compose --env-file .env.production \\",
                "# ghi chú: cờ dưới đây KHÔNG thuộc lệnh trên",
                "    -f docker-compose.yml up -d --wait backend",
                "```",
            ],
        ),
        # `… # ghi chú \`: `\` nằm TRONG chú thích, không nối ⇒ dòng sau là lệnh khác (thiếu `-f`).
        (
            "production_thieu_f_chu_thich_cuoi_dong_ket_thuc_bang_gach",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production up -d --wait backend  # ghi chú \\",
                "docker compose --env-file .env.production up -d --wait frontend",
                "```",
            ],
        ),
        # Hai khối ``` liền nhau: `\` cuối khối trước không nối sang khối sau.
        (
            "production_thieu_f_hai_khoi_lien_nhau_khong_noi_xuyen",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production \\",
                "```",
                "```bash",
                "docker compose --env-file .env.production up -d --wait backend",
                "```",
            ],
        ),
        # Nợ Codex K4(1): `#` TRONG nháy không phải chú thích — bản cũ cắt nửa dòng nên không thấy `docker compose`.
        (
            "production_thieu_f_sau_nhay_chua_thang",
            [
                "```bash",
                'echo "b1  # x" && docker compose --env-file .env.production up -d --wait backend',
                "```",
            ],
        ),
        # Nợ Codex K4(2): `\\` cuối dòng là một dấu `\` đã thoát — bash KHÔNG nối `-f …` ở dòng sau.
        (
            "production_thieu_f_hai_gach_cuoi_dong_khong_noi",
            [
                "```bash",
                "docker compose --env-file .env.production up -d --wait backend \\\\",
                "    -f docker-compose.yml",
                "```",
            ],
        ),
    ],
)
def test_guard_huong_dan_agent_bat_lenh_production_thieu_f(
    tmp_path: Path, ten_ca: str, dong: list[str]
) -> None:
    pham = _lenh_production_thieu_f(_tep_md(tmp_path, *dong))
    assert len(pham) == 1, f"{ten_ca}: guard phải bắt đúng MỘT lệnh, được {pham}"


@pytest.mark.parametrize(
    "ten_ca, dong",
    [
        (
            "doi_chung_co_f",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --wait backend",
                "```",
            ],
        ),
        (
            "doi_chung_co_f_noi_dong",
            [
                "```bash",
                "docker compose -f docker-compose.yml \\",
                "    --env-file .env.production up -d --wait backend",
                "```",
            ],
        ),
        # Đối chứng của `f_chi_nam_trong_chu_thich`: CÙNG dòng, chỉ chuyển
        # `-f docker-compose.yml` từ chú thích vào lệnh.
        (
            "doi_chung_f_chuyen_tu_chu_thich_vao_lenh",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production up -d --wait backend",
                "```",
            ],
        ),
        (
            "lenh_dev_khong_dau_hieu_production",
            [
                "```bash",
                "docker compose up -d",
                "docker compose exec backend python -m pytest -q",
                "```",
            ],
        ),
        # Câu CẤM — ba chỗ quy ước cho phép nhắc lệnh sai mà không bị soi.
        (
            "cau_cam_ngoai_khoi_lenh",
            ["| `docker compose --env-file .env.production restart nginx` | không đọc lại env |"],
        ),
        (
            "cau_cam_la_dong_chu_thich",
            ["```bash", "# ❌ docker compose --env-file .env.production up -d", "```"],
        ),
        (
            "cau_cam_mang_van_thoat",
            [
                "```bash",
                "docker compose --env-file .env.production up -d  # CO-Y-LENH-CHET: ca đối chứng",
                "```",
            ],
        ),
        # Đối chứng XANH của năm hàng ĐỎ mới ở trên — mỗi hàng chỉ khác hàng đỏ đúng chỗ ấy.
        (
            "doi_chung_chu_thich_chen_giua_sau_f",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production \\",
                "# ghi chú",
                "    up -d --wait backend",
                "```",
            ],
        ),
        (
            "doi_chung_chu_thich_cuoi_dong_ca_hai_lenh_co_f",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production up -d --wait backend  # ghi chú \\",
                "docker compose -f docker-compose.yml --env-file .env.production up -d --wait frontend",
                "```",
            ],
        ),
        (
            "doi_chung_hai_khoi_deu_co_f",
            [
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production \\",
                "```",
                "```bash",
                "docker compose -f docker-compose.yml --env-file .env.production up -d --wait backend",
                "```",
            ],
        ),
        (
            "doi_chung_nhay_chua_thang_lenh_co_f",
            [
                "```bash",
                'echo "b1  # x" && docker compose -f docker-compose.yml --env-file .env.production up -d --wait backend',
                "```",
            ],
        ),
        # Ba dấu `\` = `\\` (dấu `\` đã thoát) rồi `\` nối dòng ⇒ `-f …` thuộc cùng lệnh.
        (
            "doi_chung_ba_gach_cuoi_dong_van_noi",
            [
                "```bash",
                "docker compose --env-file .env.production up -d --wait backend \\\\\\",
                "    -f docker-compose.yml",
                "```",
            ],
        ),
    ],
)
def test_guard_huong_dan_agent_khong_bat_nham(
    tmp_path: Path, ten_ca: str, dong: list[str]
) -> None:
    pham = _lenh_production_thieu_f(_tep_md(tmp_path, *dong))
    assert pham == [], f"{ten_ca}: guard bắt nhầm {pham}"


# =============================================================================
# Offsite provider — bản kê phải ra được khỏi máy KHÔNG phụ thuộc `aws`
# =============================================================================
#
# Đo trên prod 25-08-2026: máy chủ KHÔNG có `aws` CLI, nhưng CÓ `rclone` với
# remote `gdrive-crypt:` mà cron backup CSDL đã dùng và đã đo end-to-end. Bản
# trước của cả §5.4 lẫn preflight đóng cứng vào `aws s3 cp`, nên đường off-host
# **chưa từng chạy nổi một lần** trên chính máy nó sinh ra để phục vụ — và điều
# đó không lộ ra, vì nhánh `QLTS_ROLLBACK_LOCAL_ONLY=1` vẫn ĐẠT.

def _khoi_offsite_loai() -> list[str]:
    """Các nhánh `case` của `_offsite_loai`, theo ĐÚNG thứ tự trong script.

    Kiểm tĩnh chứ không `subprocess bash`: trên Windows, `bash` mà Python tìm
    thấy có thể là launcher WSL, và nó treo thay vì chạy — guard khi ấy đỏ vì
    môi trường chứ không vì mã. Thứ tự nhánh là thứ duy nhất cần khẳng định, và
    nó đọc được tất định từ chính script.
    """
    ma = _doc(_PREFLIGHT)
    i = ma.index("_offsite_loai() {")
    j = ma.index("esac", i)
    return [d.strip() for d in ma[i:j].splitlines() if ")" in d and ";;" in d]


def test_preflight_nhan_dien_provider_dung_thu_tu():
    """`s3://x` cũng khớp mẫu `?*:*` — thứ tự `case` là bản chất, không phải khẩu vị.

    Để nhánh rclone lên trước thì MỌI đường S3 bị gọi bằng rclone. Và `https://`
    phải rơi vào "không nhận ra" chứ không được đoán bừa là rclone: đoán sai
    provider chỉ làm thông báo lỗi trỏ sai hướng đúng vào lúc cần nó nhất.
    """
    nhanh = _khoi_offsite_loai()
    assert nhanh, "không đọc được các nhánh `case` của _offsite_loai"

    def vi_tri(mau: str) -> int:
        return next((k for k, d in enumerate(nhanh) if d.startswith(mau)), -1)

    vt_s3 = vi_tri("s3://*)")
    vt_scheme = vi_tri("*://*)")
    vt_rclone = vi_tri("?*:*)")
    assert vt_s3 != -1, "thiếu nhánh nhận diện `s3://`"
    assert vt_scheme != -1, (
        "thiếu nhánh chặn URL có scheme khác — `https://…` sẽ bị coi là rclone"
    )
    assert vt_rclone != -1, "thiếu nhánh nhận diện remote rclone `<remote>:<path>`"
    assert vt_s3 < vt_rclone, (
        "nhánh `?*:*` (rclone) đứng TRƯỚC `s3://*` — mọi đường S3 sẽ bị gọi bằng rclone"
    )
    assert vt_scheme < vt_rclone, (
        "nhánh `*://*` đứng SAU `?*:*` — `https://…` sẽ bị nhận nhầm là remote rclone"
    )
    assert "aws" in nhanh[vt_s3] and "rclone" in nhanh[vt_rclone], (
        "nhánh nhận diện không trả đúng tên provider"
    )


def test_preflight_ho_tro_rclone_khong_doi_aws_cho_moi_dich():
    """Máy prod không có `aws`. Đòi nó cho một đích rclone là chặn nhầm.

    Bản trước gọi `command -v aws || error` NGAY khi vào nhánh offsite, trước cả
    khi biết đường dẫn thuộc provider nào — nên trên chính máy production, cổng
    rollback không thể ĐẠT bằng bất kỳ cách nào ngoài LOCAL_ONLY.
    """
    ma = _ma_lenh(_PREFLIGHT)
    assert "rclone copyto" in ma, (
        "preflight chưa hỗ trợ rclone — trên máy không có `aws` thì bản kê "
        "offsite KHÔNG kiểm được, và cổng rollback thành vô dụng đúng lúc cần"
    )
    assert "_offsite_lay" in ma, "không có hàm điều phối provider"
    # `command -v aws` chỉ được phép nằm SAU khi đã nhận diện provider.
    for dong in ma.splitlines():
        if "command -v aws" in dong:
            assert "aws)" in ma, (
                "còn kiểm `aws` mà không có nhánh provider — nghĩa là vẫn đòi "
                "aws cho mọi đích offsite, kể cả rclone"
            )


def test_offsite_dung_copyto_khong_dung_copy():
    """`rclone copy` coi đích là THƯ MỤC và giữ nguyên tên nguồn.

    Tệp khi ấy nằm ở `$2/<tên gốc>`, mọi phép đọc sau đó trượt — trong khi lệnh
    vẫn trả 0. Đúng loại lỗi "exit 0 mà việc không xảy ra".
    """
    for ten, ma in (("preflight", _ma_lenh(_PREFLIGHT)), ("§5.4", _lenh_5_4())):
        pham = [
            d.strip()[:80]
            for d in ma.splitlines()
            if re.search(r"\brclone\s+copy\s", d)
        ]
        assert not pham, (
            ten + " dùng `rclone copy` cho một tệp — phải `copyto`, nếu không "
            "tệp rơi vào thư mục con và mọi phép so sau đó trượt: " + str(pham)
        )


def test_preflight_tu_choi_trang_thai_nua_voi_offsite_ma_thieu_digest():
    """"Đã lưu bản kê nhưng chưa push đủ ảnh" KHÔNG được coi là ĐẠT.

    Hai nửa của tài sản rollback phải đi cùng nhau. Có `# offsite` mà thiếu
    digest nghĩa là bản kê đã ra ngoài máy trong khi ta không chứng minh được
    những ảnh ấy đã lên registry.
    """
    ma = _ma_lenh(_PREFLIGHT)
    # Neo vào CẤU TRÚC + VỊ TRÍ, không vào tên biến: bản đầu của guard này chỉ
    # kiểm `"thieu_digest" in ma`, mà tên ấy xuất hiện ở BỐN dòng — đổi tên ở
    # dòng khai báo thì ba dòng còn lại vẫn giữ chuỗi, guard xanh trong khi
    # script đã vỡ. Đo được: mutation đổi tên cho 83/83 XANH.
    i = ma.index('QLTS_ROLLBACK_LOCAL_ONLY:-0}" != "1"')
    j = ma.index('_offsite_lay "$OFFSITE"', i)
    khoi = ma[i:j]
    assert re.search(r"\$1==s \{print \$5\}", khoi), (
        "trước khi tải bản kê offsite, preflight phải đọc cột digest (cột 5) của "
        "từng service — thiếu nó thì 'đã lưu bản kê nhưng chưa push đủ ảnh' vẫn ĐẠT"
    )
    assert re.search(r"for S in \"\$\{DICH_VU\[@\]\}\"", khoi), (
        "phải duyệt ĐỦ bốn service, không kiểm mẫu một cái"
    )
    assert "error" in khoi, (
        "phát hiện thiếu digest mà không `error` thì chỉ là một dòng log"
    )


def test_5_4_khong_dong_cung_dich_offsite_vao_s3():
    """Đích offsite phải khai qua biến — máy này không có `aws`."""
    lenh = _lenh_5_4()
    assert "QLTS_OFFSITE_URL" in lenh, (
        "§5.4 còn đóng cứng đích offsite; phải cho khai qua QLTS_OFFSITE_URL"
    )
    assert "gdrive-crypt:" in lenh, (
        "mặc định nên trỏ remote rclone đã có sẵn và đã đo (gdrive-crypt), thay "
        "vì đòi cài thêm một CLI chỉ để chạy được đường cứu hộ"
    )


# =============================================================================
# Runbook Pha B — bật writer v2
# =============================================================================


def _khoi_pha_b(noi_dung: str) -> str:
    """Khối lệnh của "### Pha B", cắt theo MỐC chứ không theo độ dài cố định.

    Bản trước cắt `[i:i+4000]`. Khối dài thêm vài dòng chú thích là truy vấn
    BASELINE SAU rơi ra ngoài cửa sổ, và guard đỏ vì lý do không liên quan tới
    thứ nó canh — một guard mong manh theo đúng nghĩa đen.
    """
    i = noi_dung.index("### Pha B")
    j = noi_dung.index("### Sau khi pha B", i)
    return noi_dung[i:j]


def test_pha_b_kiem_co_tren_CA_BA_container():
    """`up -d` trả 0 không chứng minh cả ba service đã nhận cờ mới.

    Compose chỉ recreate service nào có model lệch. Một service không recreate
    giữ `writer=false` trong khi hai service kia đã bật ⇒ ghi legacy hay v2 tuỳ
    tiến trình nào phục vụ. Lệch âm thầm, không log nào báo.
    """
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    noi_dung = _doc(_GUIDE)
    khoi = _khoi_pha_b(noi_dung)
    for c in ("qlts-backend-1", "qlts-celery-worker-1", "qlts-celery-beat-1"):
        assert c in khoi, "Pha B không kiểm cờ trên " + c
    assert "docker inspect" in khoi and "MFA_BACKUP_CODE_V2_WRITER_ENABLED" in khoi, (
        "phải đọc cờ ĐÃ NƯỚNG vào container, không suy từ tệp .env"
    )
    # Ba điều dưới đây là thứ biến "lời nhắc" thành CỔNG. Bản trước chỉ
    # `grep '^VAR='` — khớp cả `=false` — rồi `|| echo 'DUNG LAI'`, mà `echo`
    # trả 0 nên quy trình đi tiếp. Guard cũng chỉ đòi có mặt tên biến, nên nó
    # xanh cho một cổng fail-OPEN.
    assert re.search(r'!=\s*"true"|=\s*"true"|-eq\s+1', khoi), (
        "cổng chỉ tìm TÊN biến chứ không so GIÁ TRỊ — `grep '^VAR='` khớp cả "
        "`=false`, nên một container chưa recreate vẫn lọt"
    )
    assert re.search(r"\bexit 1\b", khoi), (
        "cổng không `exit 1` — dòng chữ 'DỪNG LẠI' không dừng được gì khi người "
        "trực dán cả khối vào terminal; lệnh sau vẫn chạy"
    )
    assert re.search(r"so_khai|-ne 1", khoi), (
        "không bắt ca biến khai TRÙNG: >1 dòng thì giá trị nào thắng là tuỳ thứ "
        "tự nạp — phải coi là hỏng, không đoán"
    )
    # Đếm phải làm trên output THÔ, TRƯỚC khi tách giá trị. Đếm sau khi tách là
    # sai: command substitution xoá newline cuối và `grep -c .` bỏ dòng rỗng,
    # nên `VAR=true` + `VAR=` cho ra `so_dong=1` và LỌT. Đã đo đúng cặp ấy.
    assert re.search(r"grep -c '\^MFA_BACKUP_CODE_V2_WRITER_ENABLED='", khoi), (
        "đếm số dòng khai báo phải grep trên output THÔ của `docker inspect`; "
        "đếm sau khi `sed` tách giá trị thì `VAR=true` + `VAR=` vẫn cho 1 và lọt"
    )
    # `up --wait` hỏng phải DỪNG, và "dừng" nghĩa là `exit`, không phải `echo`.
    #
    # ⚠️ Bản trước chỉ hỏi "có `||` gần lệnh Compose không". Đổi guard thật
    # thành `|| echo "DUNG LAI"` — ĐÚNG cái lỗi fail-open đang vá — mà test vẫn
    # xanh. Neo phải vào NHÁNH LỖI: phần ngay sau `||` phải chứa `exit`.
    vt_up = khoi.find("up -d")
    assert vt_up != -1, "Pha B không còn bước dựng lại service?"
    cua_so = khoi[vt_up:vt_up + 320]
    vt_or = cua_so.find("||")
    assert vt_or != -1, (
        "`docker compose up --wait` không có `||` chặn lỗi — một lượt dựng hỏng "
        "vẫn để khối đọc cờ trên container CŨ còn sống, thấy true, rồi đi tiếp"
    )
    nhanh_loi = cua_so[vt_or:vt_or + 160]
    assert re.search(r"\bexit\b", nhanh_loi), (
        "nhánh lỗi của `up --wait` không `exit` — `|| echo 'DUNG LAI'` trả 0 nên "
        f"khối vẫn chạy tiếp. Nhánh hiện tại: {nhanh_loi.strip()[:90]!r}"
    )


def test_pha_b_co_baseline_DB_truoc_va_sau():
    """"Có 1 bản ghi v2" không phân biệt được "vừa sinh" với "đã có từ trước"."""
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    noi_dung = _doc(_GUIDE)
    khoi = _khoi_pha_b(noi_dung)
    assert "v2_truoc" in khoi, "Pha B thiếu baseline DB TRƯỚC khi bật cờ"
    # "BASELINE SAU" là CHỮ, không phải phép đo. Bản trước guard xanh chỉ vì tìm
    # thấy chuỗi ấy trong một dòng chú thích — trong khi không có truy vấn thứ
    # hai nào để so, nên "v2 +1, legacy −1" không thể chứng minh được.
    assert khoi.count('FROM "user"') >= 2, (
        "chỉ có MỘT truy vấn — không có số liệu SAU thì không tính được delta; "
        "'BASELINE SAU' đang là chú thích chứ không phải phép đo"
    )
    assert re.search(r"v2_sau|d_v2", khoi), "không đọc số liệu SAU vào biến"

    # Trích RIÊNG nhánh so delta rồi mới khẳng định — không quét cả khối.
    #
    # ⚠️ Bản trước tìm `exit 1` trên TOÀN khối Pha B. Khối ấy có sẵn ba `exit 1`
    # khác (baseline không đọc được, `up --wait` hỏng, cờ writer sai), nên xoá
    # riêng `exit 1` của nhánh delta vẫn xanh — guard canh hụt đúng chỗ nó sinh
    # ra để canh.
    vt_if = khoi.find('if [ "$d_v2"')
    assert vt_if != -1, (
        "không tìm thấy nhánh `if` so delta — delta phải được KIỂM bằng máy, "
        "không phải in ra cho người đọc"
    )
    vt_fi = khoi.find("\nfi", vt_if)
    assert vt_fi != -1, "nhánh so delta không đóng bằng `fi`?"
    nhanh_delta = khoi[vt_if:vt_fi]
    assert re.search(r"-ne 1\b", nhanh_delta) and re.search(r"-ne -1\b", nhanh_delta), (
        "nhánh delta không so đủ (+1 / −1) — đọc hai bảng số bằng mắt là chỗ "
        "sai sót vào lúc 3 giờ sáng"
    )
    assert re.search(r"\bexit 1\b", nhanh_delta), (
        "delta lệch mà nhánh ấy không `exit 1` thì chỉ là một dòng cảnh báo — "
        f"nhánh hiện tại: {nhanh_delta.strip()[:110]!r}"
    )


def test_pha_b_uu_tien_rollback_moi_hon_e84e0cd8():
    """"Đọc được v2" KHÔNG còn là tiêu chí đủ để chọn ảnh lùi.

    `e84e0cd8` đọc được v2 nhưng là bản TRƯỚC #576, nên lùi về đó mở lại hai
    race MFA đã vá (TOTP replay + mfa_token reuse, cả hai fail-open).
    """
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    noi_dung = _doc(_GUIDE)
    i = noi_dung.index("### Sau khi pha B đã phát mã")
    khoi = noi_dung[i:i + 3000]
    assert "811cdf17" in khoi, (
        "runbook chưa nêu ảnh ưu tiên sau #576; người trực sẽ lùi về ảnh pha A "
        "và mở lại hai race vừa vá"
    )
    vt_moi = khoi.index("811cdf17")
    vt_cu = khoi.index("e84e0cd8")
    assert vt_moi < vt_cu, (
        "e84e0cd8 được nêu TRƯỚC 811cdf17 — thứ tự đọc dẫn người trực chọn nhầm"
    )


def test_pha_b_co_ke_hoach_cap_lai_ma_khi_doi_pepper():
    """Đổi pepper = vô hiệu MỌI mã v2 đã phát, không tính lại được từ hash."""
    if not _GUIDE.is_file():
        pytest.skip("không có PRODUCTION_DEPLOY_GUIDE.md")
    noi_dung = _doc(_GUIDE)
    assert "Nếu buộc phải đổi pepper" in noi_dung, (
        "chỉ cảnh báo 'đổi pepper là vô hiệu mã' mà không có KẾ HOẠCH thì lúc "
        "buộc phải đổi vẫn không ai biết làm gì"
    )
    i = noi_dung.index("Nếu buộc phải đổi pepper")
    khoi = noi_dung[i:i + 2000]
    assert "count(*)" in khoi, "thiếu bước đếm phạm vi người dùng đang giữ mã v2"
    assert re.search(r"[Cc]ấp lại mã", khoi), "thiếu bước cấp lại mã"


# ---------------------------------------------------------------------------
# GHCR: đăng nhập TRƯỚC preflight, logout SAU CÙNG, và KHÔNG kết luận quá tay
#
# Vì sao nhóm guard này tồn tại: package rollback là PRIVATE. Đo thật 25-08-2026 —
# sau `docker logout ghcr.io`, preflight non-local trả RC=1 với "KHÔNG phân giải
# được <digest> trên registry", tức CÙNG thông báo dùng cho ca "ảnh đã bị dọn
# mất". Người trực lúc 3 giờ sáng rất dễ đọc cái đỏ đó thành "mất đường lùi".
#
# ⚠️ Guard TĨNH (tìm chuỗi trong mã) KHÔNG đủ cho nhóm này. Bản nháp đầu chỉ tìm
# tên helper và tên thông báo, nên ba lỗi fail-open lọt qua nguyên vẹn:
#   1. lệnh cứu hộ render ra `echo "\$PAT"` — copy vào chạy sẽ gửi CHUỖI `$PAT`;
#   2. "có khoá trong config.json" bị coi là "đã đăng nhập hợp lệ";
#   3. verifier logout bắt mọi Exception rồi coi config hỏng là "auths rỗng".
# Nên bên dưới có cả guard RENDER: chạy thật đoạn mã rồi đọc kết quả.
# ---------------------------------------------------------------------------


def _khoi_ba_trang_thai() -> str:
    """Đoạn xử lý `docker manifest inspect` thất bại trong preflight."""
    ma = _doc(_PREFLIGHT)
    i = ma.index('if ! docker manifest inspect "$DIGEST"')
    # Phải lấy CẢ `fi` đóng khối: cắt trước nó thì đoạn trích mất cân bằng và
    # bash chết bằng "unexpected end of file" — guard khi ấy đỏ vì đoạn trích
    # hỏng chứ không phải vì mã sai. Đã vấp.
    moc = "\n        fi"
    j = ma.index(moc, i) + len(moc)
    return ma[i:j]


def _render_nhanh(ma_tra_ve: int) -> str:
    """CHẠY THẬT khối ba-trạng-thái, với helper được ép trả `ma_tra_ve`.

    Guard tĩnh không thấy được lỗi escape: chuỗi trong mã nguồn trông hợp lý,
    chỉ khi bash render mới lộ ra `\\$PAT` thay vì `$PAT`. Phải chạy mới biết.
    """
    # ⚠️ PHẢI bật `set -euo pipefail` y như script thật. Bản nháp của chính guard
    # này KHÔNG bật, nên nó XANH trong khi script thật im lặng chết trước khi tới
    # `case`: dưới `set -e`, một lời gọi hàm trần trả khác 0 giết shell ngay, và
    # hai thông báo quan trọng nhất không bao giờ in ra. Guard render mà chạy
    # trong môi trường dễ dãi hơn bản thật thì nó canh một thứ không tồn tại.
    kich_ban = (
        "set -euo pipefail\n"
        "RED=''; NC=''\n"
        'error() { echo -e "${RED}[ERROR]${NC} $1" >&2; }\n'
        "REPO=ghcr.io/favouritekid/qlts-backend\n"
        "DIGEST=ghcr.io/favouritekid/qlts-backend@sha256:abc\n"
        "S=backend\n"
        "_co_cau_hinh_credential() { return " + str(ma_tra_ve) + "; }\n"
        + _khoi_ba_trang_thai()
        + "\n"
    )
    with tempfile.NamedTemporaryFile(
        "w", suffix=".sh", delete=False, encoding="utf-8", newline="\n"
    ) as f:
        f.write(kich_ban)
        duong = f.name
    try:
        r = subprocess.run(
            [_BASH, duong], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        return r.stdout + r.stderr
    finally:
        os.unlink(duong)


@pytest.mark.skipif(_BASH is None, reason="cần bash để render thật")
def test_lenh_cuu_ho_in_ra_phai_chay_duoc():
    """Lệnh gợi ý trong thông báo lỗi phải COPY VÀO CHẠY ĐƯỢC.

    Đã đo: bản nháp đầu render ra `echo "\\$PAT"`. Người trực copy sẽ gửi chuỗi
    `$PAT` làm mật khẩu — thất bại theo kiểu trông như đã làm đúng.
    """
    ra = _render_nhanh(1)
    dong = [d.strip() for d in ra.split("\n") if "docker login" in d]
    assert dong, "thông báo không in ra lệnh đăng nhập nào"
    lenh = dong[0]

    assert "\\$PAT" not in lenh, (
        "lệnh render ra còn escape thừa — copy vào chạy sẽ gửi chuỗi $PAT "
        "thay vì token: " + lenh
    )
    assert "--password-stdin" in lenh, "token phải qua stdin, không qua argv"
    assert "printf" in lenh, (
        "dùng `printf %s` chứ không `echo`: echo của một số shell diễn giải dấu "
        "gạch chéo ngược và làm hỏng token"
    )
    assert "unset PAT" in lenh, "không xoá PAT khỏi môi trường sau khi dùng"
    assert "rc=$?" in lenh, (
        "`; unset PAT` nuốt mã thoát của login (unset luôn trả 0) — phải bắt "
        "`rc=$?` ngay sau login thì người trực mới biết login hỏng"
    )
    assert "<" not in lenh, (
        "placeholder dạng <user> KHÔNG copy-paste được: bash đọc `<` là chuyển "
        "hướng nhập và báo 'No such file or directory': " + lenh
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để render thật")
@pytest.mark.parametrize(
    "ma, phai_co",
    [
        # Không có credential ⇒ kết luận CHẮC CHẮN: chưa cấu hình đăng nhập.
        (1, ["CHƯA CẤU HÌNH ĐĂNG NHẬP", "KHÔNG PHẢI"]),
        # Config không đọc được ⇒ KHÔNG biết gì, không đoán về phía nào.
        (2, ["KHÔNG ĐỌC ĐƯỢC"]),
        # CÓ credential mà inspect vẫn hỏng ⇒ token hết hạn / thiếu scope /
        # mạng lỗi / ảnh mất. KHÔNG được tuyên bố ảnh đã mất.
        (0, ["KHÔNG XÁC ĐỊNH", "hết hạn", "thiếu scope"]),
    ],
)
def test_ba_trang_thai_khong_ket_luan_qua_tay(ma, phai_co):
    """Mỗi trạng thái phải nói ĐÚNG mức chắc chắn mà bằng chứng cho phép."""
    ra = _render_nhanh(ma)
    for s in phai_co:
        assert s in ra, "nhánh mã %d thiếu '%s'; ra: %s" % (ma, s, ra[:400])

    if ma == 0:
        # Ca nguy hiểm nhất: CÓ credential nhưng inspect hỏng. Trước khi loại
        # trừ token/mạng thì KHÔNG được nói ảnh không còn.
        assert "không còn ở ngoài máy" not in ra, (
            "có credential mà inspect hỏng vẫn tuyên bố ảnh mất — đúng kết luận "
            "sai mà nhóm guard này sinh ra để loại bỏ"
        )
        assert "KHÔNG kết luận" in ra, "không cảnh báo người trực đừng kết luận vội"


def test_helper_khong_tu_nhan_la_chung_minh_dang_nhap():
    """Helper chỉ đọc config.json ⇒ tên và ngữ nghĩa phải nói đúng chừng ấy."""
    ma = _doc(_PREFLIGHT)

    assert "_co_cau_hinh_credential()" in ma, "thiếu helper kiểm cấu hình credential"
    assert "_da_dang_nhap()" not in ma, (
        "tên `_da_dang_nhap` hứa nhiều hơn thứ hàm chứng minh được: token hết "
        "hạn / thiếu scope / bị thu hồi vẫn để nguyên khoá trong `auths`"
    )

    i = ma.index("_co_cau_hinh_credential()")
    j = ma.index("\n}", i)
    than = ma[i:j]

    # Trích RIÊNG nhánh `except`. Kiểm `"sys.exit(2)" in than` là chưa đủ: thân
    # hàm còn một `sys.exit(2)` khác (nhánh `not isinstance`), nên đổi riêng
    # nhánh except sang `sys.exit(1)` vẫn XANH. Đã đo bằng mutation.
    k = than.index("except Exception:")
    nhanh_except = than[k:than.index("host = sys.argv", k)]
    assert "sys.exit(2)" in nhanh_except, (
        "config không đọc được phải có mã thoát RIÊNG (2 = không biết); gộp vào "
        "1 = 'chắc chắn không có credential' là fail-open — một config.json "
        "hỏng sẽ được đọc thành 'chưa đăng nhập' và che mất chính lỗi cần sửa"
    )
    assert 'd.get("credsStore")' in than or "d.get('credsStore')" in than, (
        "bỏ sót `credsStore`: credential khi ấy nằm NGOÀI config.json. Kiểm "
        "bằng chuỗi 'credsStore' thôi là chưa đủ — nó còn xuất hiện ở chú thích"
    )

    lenh = "\n".join(d for d in than.split("\n") if not d.lstrip().startswith("#"))
    assert 'python3 -c "pass"' in lenh, "phải THỬ CHẠY python3 rồi mới tin"
    assert "command -v python3" not in lenh, (
        "`command -v python3` chỉ chứng minh tệp có mặt — trên Windows nó là "
        "stub Microsoft Store, in 'Python was not found' rồi exit 0"
    )


def _lenh_khoi_rollback() -> list:
    """Các LỆNH trong §8.1, đã bỏ dòng chú thích.

    Bỏ comment là bản chất: `docker login` và `rollback-preflight.sh` còn xuất
    hiện trong chú thích giải thích, nên phép đo thứ tự trên văn bản thô cho
    kết quả SAI. Đã đo: login=134 preflight=151 logout=140 trên bản thô, trong
    khi thứ tự lệnh thật là 8 < 10 < 51.
    """
    return [(n, d) for n, d in _khoi_rollback() if not d.lstrip().startswith("#")]


def test_runbook_dang_nhap_registry_truoc_khi_chay_preflight():
    """§8.1 phải `docker login` TRƯỚC lời gọi preflight, không phải sau."""
    lenh = _lenh_khoi_rollback()

    vt_login = next((i for i, (_, d) in enumerate(lenh) if "docker login" in d), -1)
    vt_pf = next(
        (i for i, (_, d) in enumerate(lenh) if "rollback-preflight.sh" in d), -1
    )
    assert vt_pf != -1, "§8.1 không gọi rollback-preflight.sh"
    assert vt_login != -1, (
        "§8.1 không có bước `docker login` — package rollback là PRIVATE và quy "
        "trình CỐ Ý logout sau mỗi lần dùng, nên trạng thái bình thường của máy "
        "chủ là chưa đăng nhập; preflight sẽ đỏ ngay"
    )
    assert vt_login < vt_pf, (
        "`docker login` nằm SAU preflight thì vô dụng: preflight đã đỏ và dừng"
    )

    dl = lenh[vt_login][1]
    assert "--password-stdin" in dl, "token qua argv sẽ lộ trong `ps` và history"
    assert "read -rs" in dl, "phải đọc token bằng `read -rs`"
    # `unset PAT` KHÔNG kiểm ở đây: lệnh an toàn trải nhiều dòng
    # (`if … then / unset PAT / else … fi`) nên phép kiểm theo TỪNG DÒNG không
    # thấy nó — đúng lớp lỗi "lệnh nhiều dòng làm guard mù". Việc đó thuộc
    # `test_lenh_login_trong_runbook_giong_lenh_preflight_in_ra`, guard ấy xét
    # cả khối và còn đòi `unset PAT` xuất hiện ở CẢ HAI nhánh.


def test_runbook_logout_o_buoc_cuoi_va_nghiem_thu_fail_closed():
    """§8.1 phải logout sau cùng, và verifier phải ĐỎ khi không đọc được config."""
    lenh = _lenh_khoi_rollback()

    vt_logout = next((i for i, (_, d) in enumerate(lenh) if "docker logout" in d), -1)
    vt_pf = next(
        (i for i, (_, d) in enumerate(lenh) if "rollback-preflight.sh" in d), -1
    )
    assert vt_logout != -1, (
        "§8.1 không logout — token nằm base64 KHÔNG mã hoá trong config.json"
    )
    assert vt_logout > vt_pf, (
        "logout TRƯỚC preflight là tự làm đỏ chính phép kiểm mình vừa cần"
    )

    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 8.1")
    khoi_tho = noi_dung[i:noi_dung.index("### 8.2", i)]
    # CHỈ xét dòng lệnh: chính chú thích giải thích vì sao KHÔNG được dùng
    # `a = []` lại chứa đúng chuỗi ấy, nên bản nháp của guard này đỏ trên mã
    # ĐÚNG. Lần thứ hai vấp cùng một lỗi trong PR này — quét mã thì phải bỏ
    # comment trước, không có ngoại lệ.
    khoi = "\n".join(
        d for d in khoi_tho.split("\n") if not d.lstrip().startswith("#")
    )

    assert "sys.exit(" in khoi, (
        "verifier logout phải THOÁT KHÁC 0 khi có vấn đề; bản nháp đầu bắt mọi "
        "Exception rồi gán danh sách rỗng nên config.json HỎNG cho XANH GIẢ"
    )
    assert "a = []" not in khoi, (
        "gán danh sách rỗng khi đọc lỗi = coi config hỏng là 'đã sạch'"
    )
    # Phải neo vào phép ĐỌC THẬT (`d.get(...)`), không vào tên xuất hiện đâu đó.
    # Mutation `store = d.get("credsStore")` → `store = None` giữ nguyên chuỗi
    # "credsStore" ở thông báo lỗi nên guard theo tên vẫn XANH. Đã đo.
    for k in ("credHelpers", "credsStore"):
        assert ('d.get("%s")' % k) in khoi or ("d.get('%s')" % k) in khoi, (
            "verifier bỏ sót phép đọc `%s`: credential có thể không nằm trong "
            "`auths`, và một tên chỉ xuất hiện trong thông báo lỗi thì không "
            "chứng minh nó được kiểm" % k
        )


def _chay_lenh_login(lenh: str, docker_rc: int) -> tuple:
    """CHẠY THẬT lệnh login đã render, với `docker` giả trả `docker_rc`.

    Trả (mã thoát của cả khối, PAT còn sót hay không).

    Guard tĩnh "có `rc=$?` trong lệnh" là chưa đủ: bản trước kết thúc bằng
    `echo "docker login rc=$rc"`, mà `echo` trả 0 nên CẢ DÒNG vẫn thành công khi
    login hỏng. Chỉ chạy mới thấy.
    """
    # ⚠️ Phải đo bằng `trap … EXIT`, không phải bằng một dòng `echo` đặt SAU lệnh.
    # Nhánh thất bại kết thúc bằng `exit "$rc"`, nên dòng đặt sau KHÔNG BAO GIỜ
    # chạy: guard khi ấy đọc được "PAT không còn sót" cho mọi bản, kể cả bản đã
    # gỡ hẳn `unset PAT` khỏi nhánh lỗi. Đã đo — mutation đó lọt qua nguyên vẹn.
    # `trap … EXIT` chạy kể cả khi script thoát bằng `exit`.
    kich_ban = (
        'trap \'echo "PAT_CON_SOT=${PAT+co}"\' EXIT\n'
        "docker() { cat >/dev/null; return " + str(docker_rc) + "; }\n"
        + lenh
        + "\n"
    )
    with tempfile.NamedTemporaryFile(
        "w", suffix=".sh", delete=False, encoding="utf-8", newline="\n"
    ) as f:
        f.write(kich_ban)
        duong = f.name
    try:
        r = subprocess.run(
            [_BASH, duong], input="TOKEN-GIA\n", capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        return r.returncode, ("PAT_CON_SOT=co" in r.stdout)
    finally:
        os.unlink(duong)


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
@pytest.mark.parametrize("docker_rc", [0, 1])
def test_lenh_login_fail_closed_va_luon_unset_pat(docker_rc):
    """Lệnh login phải trả ĐÚNG mã lỗi của `docker login`, và luôn xoá PAT.

    `…; unset PAT` và `…; echo "rc=$rc"` đều trả 0 dù login hỏng — người trực
    chạy trong script sẽ đi tiếp như thể đã đăng nhập. Đã đo cả hai bản.
    """
    ra = _render_nhanh(1)
    dong = [d.strip() for d in ra.split("\n") if "docker login" in d]
    assert dong, "thông báo không in ra lệnh đăng nhập nào"

    rc, con_sot = _chay_lenh_login(dong[0], docker_rc)
    assert rc == docker_rc, (
        f"docker login trả {docker_rc} mà cả khối trả {rc} — lệnh KHÔNG "
        f"fail-closed, mã lỗi bị nuốt: {dong[0]}"
    )
    assert not con_sot, (
        f"PAT còn trong môi trường sau khi login trả {docker_rc} — token phải "
        f"được unset ở CẢ HAI nhánh"
    )


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_lenh_login_trong_runbook_giong_lenh_preflight_in_ra():
    """§8.1 và thông báo preflight phải dùng CÙNG một lệnh an toàn.

    Hai nơi lệch nhau thì một trong hai sẽ hỏng, và nơi hỏng là nơi ít được
    đọc. Bản trước sửa lệnh trong preflight nhưng để nguyên §8.1 với `echo
    "$PAT"`, `-u <user>` và mã lỗi bị nuốt.
    """
    noi_dung = _doc(_RUNBOOK)
    i = noi_dung.index("### 8.1")
    khoi_tho = noi_dung[i:noi_dung.index("### 8.2", i)]
    lenh_rb = "\n".join(
        d for d in khoi_tho.split("\n") if not d.lstrip().startswith("#")
    )

    assert 'echo "$PAT"' not in lenh_rb, (
        "§8.1 còn dùng `echo \"$PAT\"`: echo của một số shell diễn giải dấu "
        "gạch chéo ngược và làm hỏng token"
    )
    assert "-u <" not in lenh_rb, (
        "§8.1 còn placeholder `-u <user>`: bash đọc `<` là chuyển hướng nhập, "
        "lệnh copy vào chạy sẽ báo 'No such file or directory'"
    )
    assert "printf %s" in lenh_rb, "§8.1 phải dùng `printf %s` để đưa token qua stdin"
    assert re.search(r"rc=\$\?;\s*unset PAT;\s*exit", lenh_rb), (
        "§8.1 phải trả đúng mã lỗi của login: `; unset PAT` nuốt mã thoát vì "
        "unset luôn trả 0"
    )
    assert lenh_rb.count("unset PAT") >= 2, (
        "`unset PAT` phải có ở CẢ HAI nhánh (login thành công và thất bại)"
    )


def test_helper_goi_trong_ngu_canh_dieu_kien_vi_set_e():
    """Dưới `set -euo pipefail`, gọi helper trần rồi đọc `$?` là chết im lặng."""
    ma = _doc(_PREFLIGHT)
    assert "set -euo pipefail" in ma, "script không còn bật set -euo pipefail?"

    khoi = _khoi_ba_trang_thai()
    lenh = "\n".join(d for d in khoi.split("\n") if not d.lstrip().startswith("#"))

    assert not re.search(
        r"^\s*_co_cau_hinh_credential\s+\"\$_REG\"\s*$", lenh, re.M
    ), (
        "gọi helper TRẦN dưới `set -e`: mã thoát khác 0 giết shell NGAY, `case` "
        "không bao giờ chạy và hai thông báo 'CHƯA CẤU HÌNH' / 'KHÔNG ĐỌC ĐƯỢC' "
        "không tới được người trực. Đặt vào `if …; then`"
    )
    assert re.search(r"if\s+_co_cau_hinh_credential\s+\"\$_REG\"\s*;\s*then", lenh), (
        "helper phải được gọi trong ngữ cảnh điều kiện — `set -e` không can "
        "thiệp ở đó"
    )
    assert "_CRED_RC" in lenh, "phải giữ mã thoát vào biến rồi mới `case`"


def test_fallback_grep_khong_nhan_vo_chac_chan():
    """Không có python3 thì `grep` KHÔNG chứng minh được JSON hợp lệ."""
    ma = _doc(_PREFLIGHT)
    i = ma.index("_co_cau_hinh_credential()")
    j = ma.index("\n}", i)
    than = ma[i:j]

    k = than.index("grep -q")
    duoi = than[k:]
    lenh = "\n".join(d for d in duoi.split("\n") if not d.lstrip().startswith("#"))
    assert re.search(r"return\s+2\s*$", lenh.strip()), (
        "nhánh fallback grep không tìm thấy credential phải trả 2 ('không "
        "biết'), không phải 1 ('chắc chắn chưa cấu hình'): grep không phân biệt "
        "được 'JSON hợp lệ và không có credential' với 'JSON hỏng nên không khớp'"
    )


# ---------------------------------------------------------------------------
# Retention offsite: chỉ được xoá DB dump ở TẦNG GỐC remote
# ---------------------------------------------------------------------------
#
# Sự cố 11-09-2026: `rclone delete gdrive-crypt: --min-age 14d` không mang bộ
# lọc nào nên nó quét TOÀN BỘ remote. Nó đã xoá thật hai bản kê rollback thế hệ
# 27-08 lúc 03:00 — thứ duy nhất ánh xạ tag rollback → digest ảnh trên GHCR.
# Ảnh vẫn còn nguyên trên registry, nhưng không còn gì nói ảnh nào ứng với tag
# nào, nên đường lùi coi như mất.

_BACKUP = _GOC / "scripts" / "backup-with-offsite.sh"


def _lenh_rclone_delete() -> list[str]:
    r"""Các dòng LỆNH `rclone delete` — không phải mọi dòng NHẮC TỚI nó.

    Hai lớp lọc, vì mỗi lớp một mình đều hụt:

    1. `_ma_lenh` bỏ DÒNG chú thích — script có ba câu chú thích nhắc lại nguyên
       văn lệnh cũ để giải thích sự cố.
    2. `re.match` neo vào ĐẦU dòng, vì `_ma_lenh` **không** bỏ chuỗi nằm trong
       lệnh. Khối hậu kiểm có một dòng `log "… kiểm '--include' của lệnh rclone
       delete."`, và bản nháp đầu của chính guard này đã đếm nó thành lệnh thứ
       hai — đo được: nó báo 2 ≠ 1. Đúng cái bẫy "khớp trúng dòng thông báo thay
       vì dòng lệnh".

    Lệnh viết khác đi (`sudo rclone delete`, `rclone --config x delete`) sẽ cho
    danh sách rỗng và làm guard ĐỎ, chứ không lọt — fail-closed.
    """
    return [
        d.strip()
        for d in _ma_lenh(_BACKUP).splitlines()
        if re.match(r"\s*rclone\s+delete\b", d)
    ]


def _khoi_hau_kiem() -> str:
    """Khối hậu kiểm sau lệnh xoá, trích NGUYÊN VĂN từ script.

    Phải lấy CẢ HAI `fi` đóng khối: cắt trước chúng thì đoạn trích mất cân bằng
    và bash chết bằng "unexpected end of file" — guard khi ấy đỏ vì đoạn trích
    hỏng chứ không phải vì mã sai.
    """
    ma = _doc(_BACKUP)
    i = ma.index("RESIDUE_RC=0")
    moc = "\n    fi\nfi\n"
    j = ma.index(moc, i) + len(moc)
    return ma[i:j]


def test_retention_co_dung_mot_lenh_xoa():
    """Nhiều lệnh xoá thì mỗi guard dưới đây chỉ canh được một cái."""
    assert _BACKUP.is_file(), f"thiếu {_BACKUP.relative_to(_GOC)}"
    lenh = _lenh_rclone_delete()
    assert len(lenh) == 1, (
        f"kỳ vọng đúng một lệnh `rclone delete`, thấy {len(lenh)}: {lenh}"
    )


def test_retention_neo_vao_tang_goc_va_dung_duoi_sql_gz():
    """Mẫu lọc phải neo `/` vào gốc remote và khớp đúng đuôi `.sql.gz`.

    Thiếu dấu `/` đầu mẫu thì rclone khớp ở MỌI độ sâu — đã đo trên cả 1.60.1
    lẫn 1.74.4, kể cả qua remote crypt: `qlts-rollback/qlts_old.sql.gz` bị xoá
    theo. Sai đuôi (`.sql` thay vì `.sql.gz`) thì không khớp gì, `rclone delete`
    trả 0 IM LẶNG và retention chết mà không ai biết.
    """
    lenh = _lenh_rclone_delete()[0]

    assert not re.search(r"--include\s+[^'\"\s]", lenh), (
        "mẫu `--include` phải nằm trong dấu nháy: để trần thì bash bung glob "
        "theo thư mục làm việc của cron TRƯỚC khi rclone nhìn thấy nó, và "
        f"rclone nhận một tên tệp cục bộ làm bộ lọc: {lenh}"
    )
    m = re.search(r"--include\s+(?P<q>['\"])(?P<mau>[^'\"]+)(?P=q)", lenh)
    assert m, f"lệnh retention KHÔNG có `--include` — nó đang quét cả remote: {lenh}"

    mau = m.group("mau")
    assert mau.startswith("/"), (
        f"mẫu {mau!r} không neo vào gốc remote: thiếu dấu `/` đầu mẫu thì nó "
        "khớp ở mọi độ sâu và xoá cả bản kê rollback trong thư mục con"
    )
    assert mau.endswith(".sql.gz"), (
        f"mẫu {mau!r} không kết thúc bằng `.sql.gz`: bản dump thật tên là "
        "`qlts_<ngày>.sql.gz`, sai đuôi thì lệnh xoá thành công RỖNG và im"
    )
    assert mau.startswith("/qlts_"), (
        f"mẫu {mau!r} không giới hạn vào tiền tố `qlts_` của DB dump"
    )


def test_retention_gioi_han_do_sau_mot_tang():
    """`--max-depth 1` là hàng rào THỨ HAI, độc lập với dấu `/` đầu mẫu.

    Dư thừa có chủ ý: mỗi hàng rào một mình đã đủ giữ thư mục con an toàn, nên
    một lần lỡ tay gỡ dấu `/` vẫn không thành sự cố mất bản kê.
    """
    lenh = _lenh_rclone_delete()[0]
    assert re.search(r"--max-depth\s+1\b", lenh), (
        f"thiếu `--max-depth 1` — mất hàng rào thứ hai chặn thư mục con: {lenh}"
    )


def test_retention_giu_nguong_14_ngay_va_khong_dung_rmdirs():
    lenh = _lenh_rclone_delete()[0]
    assert re.search(r"--min-age\s+14d\b", lenh), (
        f"mất ngưỡng `--min-age 14d`: lệnh sẽ xoá cả bản vừa upload xong: {lenh}"
    )
    assert "--rmdirs" not in lenh, (
        "KHÔNG dùng `--rmdirs`: đo trực tiếp thấy rclone 1.60.1 và 1.74.4 hành "
        "xử khác nhau với cờ này, mà phiên bản rclone trên máy chủ không được "
        f"ghim ở đâu cả: {lenh}"
    )


def test_retention_khong_co_co_thu_hai_am_tham_noi_rong():
    """Một cờ THỨ HAI nới phạm vi trong khi cờ thứ nhất vẫn còn nguyên vẹn.

    Đây là lớp đột biến mà guard đọc "lần xuất hiện đầu tiên" hoàn toàn mù. Hậu
    quả đo được thật với rclone 1.74.4:

      · `--min-age 14d … --min-age 0s`      xoá luôn bản vừa upload HÔM NAY
      · `--include '/qlts_*.sql.gz' --include '/**'`
                                            xoá lại bản kê rollback, tức TÁI
                                            HIỆN ĐÚNG sự cố tệp này chặn
      · `--max-depth 1 … --max-depth 9`     gỡ im lặng hàng rào thứ hai

    rclone CỘNG DỒN `--include` và lấy cờ CUỐI cho `--min-age`/`--max-depth`.
    `_ma_lenh` đã nối các dòng nối tiếp `\\`, nên viết cờ thứ hai xuống dòng
    cũng không né được phép đếm này.
    """
    lenh = _lenh_rclone_delete()[0]
    for co in ("--include", "--min-age", "--max-depth"):
        n = len(re.findall(re.escape(co) + r"(?![\w-])", lenh))
        assert n == 1, (
            f"`{co}` xuất hiện {n} lần: rclone cộng dồn `--include` và lấy cờ "
            f"CUỐI cho `--min-age`/`--max-depth`, nên cờ thứ hai nới phạm vi "
            f"trong khi cờ đầu vẫn trông hoàn toàn đúng: {lenh}"
        )
    for co in ("--filter", "--exclude", "--files-from", "--include-from",
               "--filter-from", "--exclude-from"):
        assert not re.search(re.escape(co) + r"(?![\w-])", lenh), (
            f"`{co}` đổi hẳn ngữ nghĩa lọc và có thể nới lại phạm vi mà phép "
            f"đếm `--include` không thấy: {lenh}"
        )


def test_retention_tro_dung_goc_remote():
    """Đổi đối số remote nới phạm vi mà mọi guard về CỜ đều mù.

    `gdrive-crypt:qlts-rollback` giữ nguyên từng cờ một mà vẫn xoá đúng thư mục
    đang cần bảo vệ.
    """
    lenh = _lenh_rclone_delete()[0]
    m = re.match(r"rclone\s+delete\s+(\S+)", lenh)
    assert m, f"không đọc được đối số remote của lệnh xoá: {lenh}"
    assert m.group(1) == "gdrive-crypt:", (
        f"lệnh xoá trỏ vào {m.group(1)!r} chứ không phải GỐC remote "
        f"`gdrive-crypt:`: {lenh}"
    )


def test_script_khong_dung_cu_phap_rieng_cua_bash():
    """Kho KHÔNG chứa crontab máy chủ ⇒ không có gì chứng minh cron gọi `bash`.

    Nếu cron gọi `sh` (dash trên Debian/Ubuntu) thì một bashism giết script ngay
    ở thì PHÂN TÍCH CÚ PHÁP — `bash scripts/backup-cron.sh` ở dòng 19 không bao
    giờ chạy, và mất luôn backup CỤC BỘ chứ không riêng offsite.

    ⚠️ Đừng tin `set -o pipefail` ở dòng 12 là đã ghim bash: đã đo, dash hiện
    đại CHẤP NHẬN cờ này và chạy tiếp bình thường.

    Đọc qua `_ma_lenh` chứ không phải nội dung thô: chú thích trong script có
    nhắc tới `<<<` để giải thích vì sao không dùng nó, và bản nháp đầu của guard
    này đã báo đỏ vì chính câu chú thích ấy.
    """
    ma = _ma_lenh(_BACKUP)
    assert "<<<" not in ma, (
        "here-string `<<<` là cú pháp riêng của bash: dash báo `Syntax error: "
        "redirection unexpected` ngay lúc phân tích, trước cả lệnh đầu tiên"
    )
    assert "[[" not in ma, "`[[ ]]` là cú pháp riêng của bash — dùng `[ ]`"


def test_retention_hong_van_lam_script_thoat_khac_0():
    """Dọn dẹp hỏng phải đẩy ra mã thoát, nếu không cron hiểu là thành công."""
    ma = _ma_lenh(_BACKUP)
    assert re.search(r'RETENTION_RC"?\s*-eq\s*0\s*\]\s*\|\|\s*exit\s+1', ma), (
        'mất dòng `[ "$RETENTION_RC" -eq 0 ] || exit 1` — lớp offsite có thể '
        "chết hàng tháng mà cron vẫn ghi nhận thành công"
    )
    assert re.search(r"rclone\s+delete[^\n]*\|\|\s*RETENTION_RC=\$\?", ma), (
        "mã thoát của `rclone delete` không được bắt vào `RETENTION_RC` — dưới "
        "`set -e` thì hoặc script chết câm, hoặc lỗi bị nuốt"
    )


def test_hau_kiem_khong_dung_lai_chinh_bo_loc_cua_rclone():
    """Hậu kiểm phải dùng CƠ CHẾ KHÁC, nếu không nó mù đúng lúc cần thấy.

    Đây là bất biến dễ bị "dọn cho gọn" nhất: dùng lại `--include` của lệnh xoá
    thì khi mẫu ấy sai, phép liệt kê cũng trả rỗng và hậu kiểm báo SẠCH. Một
    phép kiểm không bao giờ đỏ được thì không canh gì cả.
    """
    khoi = _khoi_hau_kiem()
    dong_lsf = [d for d in khoi.splitlines() if "rclone lsf" in d]
    assert len(dong_lsf) == 1, f"kỳ vọng đúng một lệnh `rclone lsf`: {dong_lsf}"
    assert "--include" not in dong_lsf[0], (
        "hậu kiểm dùng lại `--include` của lệnh xoá ⇒ mẫu sai thì cả hai cùng "
        f"trả rỗng và nó báo SẠCH cho một retention đã chết: {dong_lsf[0]}"
    )
    m = re.search(r"grep -E '([^']+)'", khoi)
    assert m, (
        "hậu kiểm phải tự khớp tên bằng `grep -E` — đó chính là cơ chế độc lập "
        "với bộ lọc của rclone"
    )
    mau = m.group(1)
    assert mau.startswith("^") and mau.endswith("$"), (
        f"mẫu hậu kiểm {mau!r} không neo hai đầu: `grep` không neo thì một tên "
        "như `xxqlts_1.sql.gzyy` cũng khớp"
    )
    assert "[^/]" in mau, (
        f"mẫu hậu kiểm {mau!r} không loại ký tự `/`: một tên có đường dẫn (tức "
        "nằm trong thư mục con) sẽ bị tính nhầm thành bản dump ở tầng gốc và "
        "gây báo động giả mỗi đêm nếu `--max-depth 1` của lệnh liệt kê bị gỡ"
    )


def _chay_lenh_xoa(lenh: str) -> list[str]:
    """CHẠY THẬT lệnh xoá với `rclone` giả, trả về argv mà nó NHẬN ĐƯỢC.

    Guard tĩnh đọc mã nguồn; bash đọc mã nguồn RỒI BUNG GLOB. Hai thứ đó khác
    nhau đúng ở chỗ nguy hiểm nhất, nên phải chạy mới biết. Thư mục làm việc
    được gieo sẵn tệp mồi tên `qlts_*.sql.gz`: mẫu nào không được bảo vệ bằng
    dấu nháy sẽ TỰ LỘ bằng cách biến thành tên tệp mồi trong argv.
    """
    with tempfile.TemporaryDirectory() as thu_muc:
        for moi in ("qlts_moi_nhu.sql.gz", "qlts_moi_khac.sql.gz"):
            Path(thu_muc, moi).write_text("moi", encoding="utf-8")
        kich_ban = (
            "set -euo pipefail\n"
            "log() { :; }\n"
            "RETENTION_RC=0\n"
            "rclone() { printf '%s\\n' \"$@\" > argv.txt; return 0; }\n"
            + lenh
            + "\n"
        )
        kb = Path(thu_muc, "chay.sh")
        kb.write_text(kich_ban, encoding="utf-8", newline="\n")
        r = subprocess.run(
            [_BASH, str(kb)], cwd=thu_muc, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        assert r.returncode == 0, f"kịch bản đổ: {r.stdout}{r.stderr}"
        return Path(thu_muc, "argv.txt").read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_bash_truyen_dung_mau_cho_rclone_khong_bung_glob():
    """Thứ rclone NHẬN ĐƯỢC mới là bộ lọc thật, không phải thứ ta viết ra."""
    argv = _chay_lenh_xoa(_lenh_rclone_delete()[0])

    assert "--include" in argv, f"argv không có `--include`: {argv}"
    mau = argv[argv.index("--include") + 1]
    assert mau.startswith("/qlts_") and mau.endswith(".sql.gz"), (
        f"rclone nhận bộ lọc {mau!r} — không phải mẫu neo gốc mà script viết ra; "
        f"nhiều khả năng bash đã bung glob: {argv}"
    )
    assert not any(d.endswith("moi_nhu.sql.gz") for d in argv), (
        f"bash đã bung mẫu thành tên tệp trong thư mục làm việc: {argv}"
    )
    assert "--max-depth" in argv and argv[argv.index("--max-depth") + 1] == "1", (
        f"rclone không nhận được `--max-depth 1`: {argv}"
    )
    assert "--min-age" in argv and argv[argv.index("--min-age") + 1] == "14d", (
        f"rclone không nhận được `--min-age 14d`: {argv}"
    )


def _chay_hau_kiem(danh_sach: str, lsf_rc: int = 0) -> tuple:
    """CHẠY THẬT khối hậu kiểm với `rclone lsf` giả.

    Trả `(RETENTION_RC, log, argv mà rclone nhận được)`.

    Danh sách giả đi qua BIẾN MÔI TRƯỜNG chứ không nhúng vào kịch bản, để một
    tên tệp có ký tự lạ không bao giờ đổi được cấu trúc kịch bản.

    ⚠️ Bản nháp đầu của stub này BỎ QUA argv, nên mọi tham số của chính lệnh
    `lsf` — remote, `--min-age` — không hề được canh. Đo được: đổi `--min-age
    14d` thành `400d` làm hậu kiểm MÙ HOÀN TOÀN mà cả bộ test vẫn xanh. Hậu
    kiểm là lưới đỡ CUỐI CÙNG, nên tham số của nó phải được canh chặt như tham
    số của lệnh xoá.
    """
    with tempfile.TemporaryDirectory() as thu_muc:
        kich_ban = (
            "set -euo pipefail\n"
            'log() { echo "LOG $*"; }\n'
            "RETENTION_RC=0\n"
            "rclone() {\n"
            "  printf '%s\\n' \"$@\" > argv.txt\n"
            '  if [ "${1:-}" != "lsf" ]; then echo "STUB GOI SAI: $*" >&2; return 9; fi\n'
            '  printf %s "${DS_GIA:-}"\n'
            "  return " + str(lsf_rc) + "\n"
            "}\n"
            + _khoi_hau_kiem()
            + '\necho "RETENTION_RC=$RETENTION_RC"\n'
        )
        kb = Path(thu_muc, "chay.sh")
        kb.write_text(kich_ban, encoding="utf-8", newline="\n")
        r = subprocess.run(
            [_BASH, str(kb)], cwd=thu_muc, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            env={**os.environ, "DS_GIA": danh_sach},
        )
        ra = r.stdout + r.stderr
        m = re.search(r"RETENTION_RC=(\d+)", ra)
        assert m, f"khối hậu kiểm không chạy tới cuối: {ra}"
        p = Path(thu_muc, "argv.txt")
        argv = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        return int(m.group(1)), ra, argv


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_hau_kiem_goi_lsf_dung_pham_vi():
    """Tham số của CHÍNH lệnh hậu kiểm cũng phải được canh.

    Đo được: `--min-age 400d`, hay đổi remote sang `gdrive-crypt:qlts-rollback`,
    làm hậu kiểm mù hoàn toàn — nó báo SẠCH cho một retention đã chết. Bỏ hẳn
    `--min-age` thì hỏng theo chiều ngược lại: báo động giả mỗi đêm, rồi người
    trực tắt cảnh báo đi.
    """
    _, _, argv = _chay_hau_kiem("")
    assert argv and argv[0] == "lsf", f"khối hậu kiểm không gọi `rclone lsf`: {argv}"
    assert "gdrive-crypt:" in argv, (
        f"hậu kiểm không liệt kê GỐC remote — nó đang soi chỗ khác: {argv}"
    )
    assert argv.count("--min-age") == 1 and argv[argv.index("--min-age") + 1] == "14d", (
        f"hậu kiểm phải soi đúng ngưỡng 14d: lớn hơn thì mù, không có thì báo "
        f"động giả mỗi đêm: {argv}"
    )
    assert argv.count("--max-depth") == 1 and argv[argv.index("--max-depth") + 1] == "1", (
        f"hậu kiểm phải giới hạn ở tầng gốc: {argv}"
    )
    for co in ("--include", "--filter", "--exclude"):
        assert co not in argv, (
            f"hậu kiểm dùng `{co}` là dùng lại bộ lọc của rclone ⇒ mẫu sai thì "
            f"cả hai cùng trả rỗng và nó báo SẠCH: {argv}"
        )


_BAN_KE = "rollback_manifest_pre-24ec658b-from-a4dab746-20260910T151546Z.offsite.txt"


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_hau_kiem_bat_duoc_retention_chet_lang():
    """Mẫu sai ⇒ `rclone delete` trả 0 và xoá rỗng. Hậu kiểm phải kêu.

    Đây là lý do tồn tại của cả khối: mã thoát 0 KHÔNG phân biệt được "mẫu sai"
    với "không có gì để xoá".
    """
    rc, ra, _ = _chay_hau_kiem("qlts_20260820_030000.sql.gz\n" + _BAN_KE + "\n")
    assert rc != 0, (
        "còn bản dump quá hạn ở gốc remote mà hậu kiểm vẫn để RETENTION_RC=0 — "
        f"một retention chết lặng vẫn được báo là thành công:\n{ra}"
    )
    assert "VẪN CÒN" in ra, f"hậu kiểm không in cảnh báo nào:\n{ra}"


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
@pytest.mark.parametrize(
    "danh_sach",
    [
        "",
        _BAN_KE + "\n",
        _BAN_KE + "\nconfig_backup_20260820_manifest.txt\n",
        "qlts_20260820_030000.sql.gz.sha256\n",
        "ghi_chu_van_hanh.txt\n",
        # Bản dump nằm trong thư mục con: nếu `--max-depth 1` của lệnh liệt kê
        # bị gỡ thì tên này sẽ xuất hiện kèm đường dẫn, và một mẫu không loại
        # `/` sẽ tính nhầm nó thành bản sót ở gốc rồi kêu mỗi đêm.
        "qlts-rollback/qlts_20260820_030000.sql.gz\n",
    ],
)
def test_hau_kiem_khong_bao_dong_gia(danh_sach):
    """Bản kê, checksum và object lạ ở gốc KHÔNG được tính là bản dump sót.

    Guard này khoá đúng phạm vi: nới `case` thành `qlts*` hay `*.gz` thì đêm nào
    retention cũng bị coi là hỏng, cảnh báo thành tiếng ồn, rồi người trực tắt.
    """
    rc, ra, _ = _chay_hau_kiem(danh_sach)
    assert rc == 0, f"báo động giả cho danh sách {danh_sach!r}:\n{ra}"
    assert "VẪN CÒN" not in ra, f"cảnh báo sai cho {danh_sach!r}:\n{ra}"


@pytest.mark.skipif(_BASH is None, reason="cần bash để chạy thật")
def test_hau_kiem_khong_liet_ke_duoc_thi_cung_phai_keu():
    """Không liệt kê được nghĩa là KHÔNG BIẾT, không phải là SẠCH."""
    rc, ra, _ = _chay_hau_kiem("", lsf_rc=7)
    assert rc == 7, (
        f"`rclone lsf` hỏng (mã 7) mà RETENTION_RC={rc} — script sẽ thoát 0 và "
        f"báo HOÀN TẤT cho một lượt dọn dẹp chưa hề được xác minh:\n{ra}"
    )


# ---------------------------------------------------------------------------
# V6 — ĐẦU DÒ TOKEN trong `scripts/nginx-verify.sh` (cổng nginx-apply)
# ---------------------------------------------------------------------------
# Chạy THẬT `nginx-verify.sh` trên `docker` giả của sân khấu `_san_khau_ngx`.
# `docker run` giả ghi lại `UA=`/`GIA=` của request đầu dò; `docker logs` giả trả
# access log theo cần gạt `STUB_LOG_TOKEN` (`che` | `rong` | `lo`). Hành vi với
# nginx THẬT (access_log off ⇒ mất dòng, log_format `$request` thô ⇒ lộ) được
# chứng minh ở E2E `tests-e2e/nginx-packaging/kiem-log-che-token.sh`.


def _chay_verify_dau_do(
    tmp_path, che_do: str, rc_nguon: int = 0, grep_loi: bool = False
) -> subprocess.CompletedProcess:
    repo, anh = _san_khau_ngx(tmp_path)
    nhat_ky = repo.parent / "lenh.log"
    nhat_ky.write_text("", encoding="utf-8")
    if grep_loi:
        # `grep` giả HỎNG (rc=2) đúng khi được gọi với token giả của đầu dò —
        # phân biệt "tìm kiếm lỗi" với "không khớp" (F36 vòng 5).
        grep_that = shutil.which("grep")
        assert grep_that, "HẠ TẦNG: không thấy grep thật"
        gia = repo.parent / "bin" / "grep"
        gia.write_text(
            "#!/usr/bin/env bash\n"
            'for _a in "$@"; do case "$_a" in qltsgia*) exit 2 ;; esac; done\n'
            f'exec "{Path(grep_that).as_posix()}" "$@"\n',
            encoding="utf-8", newline="\n",
        )
        gia.chmod(0o755)
    moi_truong = {
        **os.environ,
        "MSYS_NO_PATHCONV": "1",
        "PATH": str(repo.parent / "bin") + os.pathsep + os.environ.get("PATH", ""),
        **_bien_mo_hinh_anh(repo / "nginx", anh.parent),
        "QLTS_STUB_LOG": str(nhat_ky).replace("\\", "/"),
        "STUB_ANH_CANDIDATE": _ANH_A,
        "STUB_LOG_TOKEN": che_do,
        "STUB_LOG_RC": str(rc_nguon),
    }
    return subprocess.run(
        [_BASH, str(repo / "scripts" / "nginx-verify.sh"), "cand1111", "nginx-test.local"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=moi_truong, cwd=str(repo), timeout=120,
    )


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_token_xanh_khi_co_dong_da_che(tmp_path):
    """Đối chứng: access log có dòng của CẢ BA đầu dò token (đường dẫn, query,
    Referer) và của đầu dò query thường N17.04, đã che ⇒ verify ĐẠT với đúng ba
    dòng ✓ token và hai dòng ✓ query (request, Referer)."""
    kq = _chay_verify_dau_do(tmp_path, "che")
    assert (
        kq.returncode == 0
        and kq.stdout.count("✓ đầu dò token") == 3
        and kq.stdout.count("✓ đầu dò query") == 2
    ), f"ca đối chứng phải XANH:\n{kq.stdout}\n{kq.stderr}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_token_do_khi_access_log_mat_dong(tmp_path):
    """`access_log off` cho "0 dòng lộ" — đầu dò phải ĐỎ vì MẤT DÒNG, không xanh."""
    kq = _chay_verify_dau_do(tmp_path, "rong")
    assert kq.returncode != 0 and "KHÔNG thấy dòng access log" in kq.stdout, (
        f"verify phải ĐỎ khi không có dòng log của đầu dò:\n{kq.stdout}\n{kq.stderr}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_token_do_khi_access_log_lo_token(tmp_path):
    """Khuôn log ghi `$request` thô ⇒ dòng mang token giả ⇒ verify phải ĐỎ vì LỘ."""
    kq = _chay_verify_dau_do(tmp_path, "lo")
    assert kq.returncode != 0 and "LỘ token giả" in kq.stdout, (
        f"verify phải ĐỎ khi access log mang token giả:\n{kq.stdout}\n{kq.stderr}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_nguon_loi_co_dau_ra_van_do(tmp_path):
    """F36: `docker logs` in đủ ba dòng ĐÃ CHE rồi thoát lỗi ⇒ verify phải ĐỎ — mã
    thoát nguồn không được bị bộ lọc (`| grep … || true`) nuốt mất."""
    kq = _chay_verify_dau_do(tmp_path, "che", rc_nguon=3)
    assert kq.returncode != 0 and "docker logs rc=3" in kq.stdout, (
        f"verify phải ĐỎ khi nguồn access log lỗi dù có đầu ra:\n{kq.stdout}\n{kq.stderr}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_lo_som_trong_log_dai_thi_do(tmp_path):
    """F36 vòng 5: dòng đầu dò VỪA có ``<redacted>`` VỪA còn token thô, phía sau
    đệm 4 MiB ⇒ phải ĐỎ. ``printf … | grep -q`` dưới ``pipefail``: grep thoát ở
    dòng khớp đầu, printf nhận SIGPIPE (141) ⇒ pipeline "không khớp" ⇒ xanh sai."""
    kq = _chay_verify_dau_do(tmp_path, "lo_som_dem_4mib")
    assert kq.returncode != 0 and "đầu dò token đường dẫn: access log LỘ" in kq.stdout, (
        f"verify phải ĐỎ khi token lộ sớm trong access log dài:\n{kq.stdout[-3000:]}\n{kq.stderr[-2000:]}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_tim_kiem_loi_khong_coi_la_khong_lo(tmp_path):
    """F36 vòng 5: phép tìm token giả LỖI (grep rc=2) KHÔNG được hiểu là "không
    lộ" — phải ĐỎ và nói rõ là lỗi."""
    kq = _chay_verify_dau_do(tmp_path, "che", grep_loi=True)
    assert kq.returncode != 0 and "LỖI khi tìm token giả" in kq.stdout, (
        f"verify phải ĐỎ khi phép tìm token lỗi:\n{kq.stdout}\n{kq.stderr}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_chi_query_lo_thi_do(tmp_path):
    """Đầu dò ĐỘC LẬP: chỉ vị trí query lộ token (đường dẫn, Referer che đúng) ⇒ ĐỎ
    và chỉ đúng đầu dò query."""
    kq = _chay_verify_dau_do(tmp_path, "lo_query")
    assert kq.returncode != 0 and "đầu dò token query: access log LỘ" in kq.stdout, (
        f"verify phải ĐỎ ở đầu dò query:\n{kq.stdout}\n{kq.stderr}")


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_thieu_dong_referer_thi_do(tmp_path):
    """Đầu dò ĐỘC LẬP: thiếu đúng dòng của request đầu dò Referer ⇒ ĐỎ — một dòng
    của đầu dò khác không được "đứng thay"."""
    kq = _chay_verify_dau_do(tmp_path, "thieu_referer")
    assert kq.returncode != 0 and "đầu dò token Referer: KHÔNG thấy dòng" in kq.stdout, (
        f"verify phải ĐỎ ở đầu dò Referer:\n{kq.stdout}\n{kq.stderr}")


# --- Đầu dò query thường N17.04 (cùng sân khấu) -----------------------------
# Mỗi ca vi phạm ĐÚNG MỘT bất biến; ba đầu dò token luôn che đúng trong các ca
# này, nên ĐỎ chỉ có thể đến từ đầu dò query.


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_n17_04_do_khi_cau_hinh_chi_che_token(tmp_path):
    """Đối chứng ĐỎ của N17.04: cấu hình trước bản vá (chỉ che token) ghi nguyên
    query thường ⇒ ba đầu dò token VẪN xanh, verify phải ĐỎ ở đầu dò query — đúng
    lỗ mà ba đầu dò token không khoá được."""
    kq = _chay_verify_dau_do(tmp_path, "lo_n17")
    assert (
        kq.returncode != 0
        and kq.stdout.count("✓ đầu dò token") == 3
        and "đầu dò query request (N17.04): access log LỘ giá trị giả" in kq.stdout
        and "đầu dò query Referer (N17.04): access log LỘ giá trị giả" in kq.stdout
        and "đầu dò token rc=0, đầu dò query rc=1" in kq.stdout
    ), f"verify phải ĐỎ ở đầu dò query (token vẫn xanh):\n{kq.stdout}\n{kq.stderr}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_n17_04_chi_referer_lo_thi_do(tmp_path):
    """Hai vị trí ĐỘC LẬP: request đã che, chỉ Referer còn query thô ⇒ ĐỎ đúng ở
    vế Referer; vế request vẫn ✓."""
    kq = _chay_verify_dau_do(tmp_path, "lo_n17_referer")
    assert (
        kq.returncode != 0
        and "✓ đầu dò query request (N17.04)" in kq.stdout
        and "đầu dò query Referer (N17.04): access log LỘ giá trị giả" in kq.stdout
    ), f"verify phải ĐỎ ở vế Referer:\n{kq.stdout}\n{kq.stderr}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_n17_04_dau_che_kiem_dung_vi_tri(tmp_path):
    """Referer bị bỏ query khỏi dòng log (không lộ gì) trong khi request vẫn mang
    `?<redacted>` ⇒ vế Referer phải ĐỎ vì THIẾU dấu che ở đúng vị trí của nó. Kiểm
    dấu chung `?<redacted>` sẽ để dấu của request "đứng thay" cho Referer."""
    kq = _chay_verify_dau_do(tmp_path, "n17_referer_khong_dau")
    assert (
        kq.returncode != 0
        and "✓ đầu dò query request (N17.04)" in kq.stdout
        and "đầu dò query Referer (N17.04): dòng log của đầu dò không mang dấu" in kq.stdout
    ), f"verify phải ĐỎ ở vế Referer (thiếu dấu che đúng vị trí):\n{kq.stdout}\n{kq.stderr}"


@_bo_qua_neu_khong_chay_duoc_bash
def test_verify_dau_do_n17_04_thieu_dong_thi_do(tmp_path):
    """Thiếu dòng access log của request N17.04 (ba đầu dò token đủ dòng) ⇒ ĐỎ —
    "không lộ" vì không có dòng thì không phải bằng chứng."""
    kq = _chay_verify_dau_do(tmp_path, "thieu_n17")
    assert (
        kq.returncode != 0
        and kq.stdout.count("✓ đầu dò token") == 3
        and "đầu dò query request (N17.04): KHÔNG thấy dòng" in kq.stdout
    ), f"verify phải ĐỎ khi thiếu dòng của đầu dò query:\n{kq.stdout}\n{kq.stderr}"


# ---------------------------------------------------------------------------
# Upstream KHÔNG cache kết nối — giữ hành vi của nginx 1.27 sau khi nâng 1.30.6
# ---------------------------------------------------------------------------
# Từ 1.29.7 nginx mặc định `keepalive 32 local` + `proxy_http_version 1.1`;
# gunicorn (`keepalive = 5`) và Next/Node đóng kết nối rảnh sau ~5 s. Đợt nâng
# vì CVE chủ ý KHÔNG đổi cách quản lý kết nối ⇒ MỌI khối `upstream` khai đúng
# một `keepalive 0;` và không tinh chỉnh keepalive nào khác. Đo hành vi thật
# (số kết nối TCP được tái dùng) là việc của E2E; ca ở đây khoá cấu hình.


def _khoi_upstream(van_ban: str) -> dict[str, list[str]]:
    """Chỉ thị (đã bỏ chú thích) của từng khối `upstream <tên> { … }`."""
    sach = re.sub(r"#[^\n]*", "", van_ban)
    khoi: dict[str, list[str]] = {}
    for m in re.finditer(r"\bupstream\s+(\S+)\s*\{([^{}]*)\}", sach):
        assert m.group(1) not in khoi, f"upstream {m.group(1)!r} khai hai lần"
        khoi[m.group(1)] = [
            " ".join(d.split()) for d in m.group(2).split(";") if d.strip()
        ]
    return khoi


def _kiem_upstream_tat_keepalive(van_ban: str) -> None:
    khoi = _khoi_upstream(van_ban)
    assert {"backend", "frontend"} <= set(khoi), (
        f"nginx.conf phải có upstream backend và frontend, thấy {sorted(khoi)}"
    )
    for ten, chi_thi in khoi.items():
        ka = [d for d in chi_thi if d.split()[0] == "keepalive"]
        assert ka == ["keepalive 0"], (
            f"upstream {ten}: phải khai đúng một `keepalive 0;` (giữ hành vi 1.27), "
            f"thấy {ka}"
        )
        khac = [d for d in chi_thi if d.split()[0].startswith("keepalive_")]
        assert not khac, f"upstream {ten}: không tinh chỉnh keepalive khi đã tắt: {khac}"


def test_upstream_tat_keepalive_giu_hanh_vi_1_27():
    _kiem_upstream_tat_keepalive(_doc(_THU_MUC_NGINX / "nginx.conf"))


@pytest.mark.parametrize(
    ("ca", "cu", "moi"),
    [
        # tinh vi nhất: chỉ MỘT trong hai khối mất dòng
        ("frontend_mat_dong", "server frontend:3000;\n        keepalive 0;",
         "server frontend:3000;"),
        ("backend_bi_chu_thich", "server backend:8000;\n        keepalive 0;",
         "server backend:8000;\n        # keepalive 0;"),
        ("backend_khac_0", "server backend:8000;\n        keepalive 0;",
         "server backend:8000;\n        keepalive 1;"),
        ("frontend_them_timeout", "server frontend:3000;\n        keepalive 0;",
         "server frontend:3000;\n        keepalive 0;\n        keepalive_timeout 4s;"),
        ("upstream_moi_thieu_dong", "    upstream frontend {",
         "    upstream api2 {\n        server api2:9000;\n    }\n\n    upstream frontend {"),
    ],
)
def test_dot_bien_upstream_keepalive_thi_DO(ca, cu, moi):
    van_ban = _doc(_THU_MUC_NGINX / "nginx.conf")
    assert van_ban.count(cu) == 1, f"{ca}: neo đột biến phải khớp đúng một lần"
    with pytest.raises(AssertionError):
        _kiem_upstream_tat_keepalive(van_ban.replace(cu, moi, 1))


def test_tran_tai_len_hoi_dong_duoi_tran_nginx():
    """Review max PR #724 (R1, owner 15-11 "hạ trần app xuống 9 MB"): mọi trần tải lên của Văn bản Hội đồng
    (scan Quyết định, mẫu .docx) — kể cả CẬN TRÊN mà biến môi trường đặt được — phải nhỏ hơn
    ``client_max_body_size`` NHỎ NHẤT của nginx, chừa phần đầu multipart. Không thì nginx trả 413 HTML trước,
    câu tiếng Việt của app không bao giờ tới (trước sửa: scan 20 MiB, cận 100 MiB vs nginx 10M).
    Quét nginx.conf + mọi template: một khối ``location`` hạ trần cũng phải lộ ra ở đây."""
    import re

    from app.config import Settings

    don_vi = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}
    tran = []
    for tep in [_THU_MUC_NGINX / "nginx.conf", *sorted((_THU_MUC_NGINX / "templates").glob("*"))]:
        for m in re.finditer(
            r"^\s*client_max_body_size\s+([0-9]+)([kKmMgG]?)\s*;", _doc(tep), re.M
        ):
            tran.append(int(m.group(1)) * don_vi[m.group(2).lower()])
    assert tran, "không thấy client_max_body_size nào trong nginx/"
    tran_nginx = min(tran)
    du_phong_multipart = 512 * 1024
    for ten in ("COUNCIL_DECISION_SCAN_MAX_BYTES", "COUNCIL_TEMPLATE_MAX_BYTES"):
        truong = Settings.model_fields[ten]
        can_tren = [m.le for m in truong.metadata if getattr(m, "le", None) is not None]
        assert len(can_tren) == 1, (ten, truong.metadata)
        assert can_tren[0] + du_phong_multipart <= tran_nginx, (ten, can_tren[0], tran_nginx)
        assert truong.default <= can_tren[0], (ten, truong.default)


# =============================================================================
# S-IP (owner W3, 16-12-2026) — khoá nginx–máy chủ ở `location /socket.io/`
# =============================================================================
# Kế hoạch: bản 1 §D (N-1, N-2), sửa vòng 1 mục 3.4 (N-1 mọi khối, N-1R, N-1S), sửa vòng 2 mục 5.1 (tên thứ năm, N-2a/b,
# N-4, N-5, N-6b/c, K-EQ, N-7). Mỗi ca MỘT bất biến.
#
# Bộ phân tích template là bộ SẴN CÓ của `test_che_log_token_nginx.py` (`_sach`, `_cac_khoi`, `_cap_dau`,
# `_https_locations`, `_location_chon`) — không viết bộ thứ hai (§7). Một chỗ phải xử lý: `_sach` thay MỌI chuỗi trong
# ngoặc bằng `''`, nên `""` (xoá khoá) và `"${SOCKET_PROXY_KEY}"` (khoá thật) trông như nhau. Vì vậy văn bản được
# TIỀN-RENDER trước khi phân tích: đúng nguyên chữ `"${SOCKET_PROXY_KEY}"` (kể cả ngoặc kép) ⇒ `_KHOA_RENDER`. Viết lệch
# (không ngoặc, `$SOCKET_PROXY_KEY`, giá trị khác) thì không thành `_KHOA_RENDER` ⇒ ca đòi khoá thật ĐỎ.
# Rà (giao việc §4): KHÔNG ca nào của tệp này chạy guard `10-qlts-kiem-bien.sh` với template THẬT (các ca Docker chỉ hỏi
# `docker compose config`, nội suy `${SOCKET_PROXY_KEY:-}` thành rỗng mà không đòi gì) ⇒ không ca cũ nào cần khoá thử.
import contextlib as _contextlib  # noqa: E402
import secrets as _secrets  # noqa: E402
from unittest import mock as _mock  # noqa: E402

import tests.unit.test_che_log_token_nginx as _bo_nginx  # noqa: E402
from tests._khoa_proxy_thu import NHAN_KHOA_PROXY, tra_khoa_proxy  # noqa: E402

_TEMPLATE_THAT = _bo_nginx.TEMPLATE
_KHOA_RENDER = "QLTS_KHOA_PROXY_RENDER"
#: Dạng `_sach` của giá trị `""` (dòng XOÁ khoá).
_GIA_XOA = "''"
#: Bốn header chuẩn cấp server (tên thường ⇒ giá trị) — mốc của N-1 / N-1R.
_HEADER_CHUAN = {
    "host": "$host",
    "x-real-ip": "$remote_addr",
    "x-forwarded-for": "$proxy_add_x_forwarded_for",
    "x-forwarded-proto": "$scheme",
}
_TEN_KHOA = "x-qlts-proxy-key"


def _tien_render(text: str) -> str:
    return text.replace('"${SOCKET_PROXY_KEY}"', _KHOA_RENDER)


@_contextlib.contextmanager
def _template_tam(text: str):
    """Trỏ `TEMPLATE` của bộ phân tích sẵn có vào một tệp tạm chứa `text` ĐÃ tiền-render."""
    with tempfile.TemporaryDirectory() as thu_muc:
        p = Path(thu_muc) / "default.conf.template"
        p.write_text(_tien_render(text), encoding="utf-8")
        with _mock.patch.object(_bo_nginx, "TEMPLATE", p):
            yield


def _header_cap_dau(than: str) -> dict:
    """`{tên thường: giá trị gọn}` của các `proxy_set_header` CẤP ĐẦU của một thân khối đã `_sach`."""
    return {
        m.group(1).lower(): " ".join(m.group(2).split())
        for m in re.finditer(r"\bproxy_set_header\s+([^\s;]+)\s+([^;]*);", _bo_nginx._cap_dau(than))
    }


def _than_location_socket(text: str) -> str:
    """Thân (đã `_sach`, tiền-render) của location mà THUẬT TOÁN CHỌN của nginx chọn cho `/socket.io/`."""
    with _template_tam(text):
        return _bo_nginx._location_chon("/socket.io/")[2]


def _vi_pham_proxy_set_header(text: str) -> list:
    """Hàm thuần của N-1 / N-1S: mỗi phần tử là MỘT khối vi phạm.

    * Cấp server 443 có tên: phải khai đủ bốn header chuẩn + `X-QLTS-Proxy-Key ""`.
    * MỌI khối ở MỌI độ sâu trong server ấy (location, location lồng, `if`) mà khai BẤT KỲ `proxy_set_header` (nginx: khi
      đó KHÔNG kế thừa cấp trên): phải khai đủ bốn header với giá trị chuẩn, và `X-QLTS-Proxy-Key` = `""` — trừ đúng
      location được chọn cho `/socket.io/`, nơi giá trị phải là khoá thật `"${SOCKET_PROXY_KEY}"`.
    """
    with _template_tam(text):
        than_server, _ = _bo_nginx._https_locations()
        than_socket = _bo_nginx._location_chon("/socket.io/")[2]
        sach = _bo_nginx._sach(_bo_nginx._doc(_bo_nginx.TEMPLATE))
    khoi = _bo_nginx._cac_khoi(sach)
    server = [(b, e, d) for dau, b, e, d in khoi if dau == "server" and sach[b:e] == than_server]
    assert len(server) == 1, "HẠ TẦNG: không định vị được server 443 có tên"
    sb, se, sd = server[0]
    vi_pham = []
    mong_server = {**_HEADER_CHUAN, _TEN_KHOA: _GIA_XOA}
    co = _header_cap_dau(than_server)
    sai = sorted(k for k, v in mong_server.items() if co.get(k) != v)
    if sai:
        vi_pham.append("server: %s" % sai)
    for dau, b, e, d in sorted(khoi, key=lambda k: k[1]):
        if not (sb <= b < se and d > sd):
            continue
        co = _header_cap_dau(sach[b:e])
        if not co:
            continue
        la_socket = d == sd + 1 and dau.startswith("location ") and sach[b:e] == than_socket
        mong = {**_HEADER_CHUAN, _TEN_KHOA: _KHOA_RENDER if la_socket else _GIA_XOA}
        sai = sorted(k for k, v in mong.items() if co.get(k) != v)
        if sai:
            vi_pham.append("%s: %s" % (dau, sai))
    return vi_pham


def test_n1_moi_khoi_tu_khai_proxy_set_header_du_nam_ten():
    """N-1 (IP-3 / IP-11, template THẬT): không khối nào làm rơi bốn header chuẩn hay để lọt khoá client tự gửi."""
    assert _vi_pham_proxy_set_header(_doc(_TEMPLATE_THAT)) == []


def test_n1r_cap_server_dung_bon_header_chuan_va_dong_xoa_khoa():
    """N-1R (mốc): cấp server 443 có tên khai đúng bốn header chuẩn + `X-QLTS-Proxy-Key ""` — mọi location KẾ THỪA khối
    này không chuyển khoá client tự gửi."""
    with _template_tam(_doc(_TEMPLATE_THAT)):
        than_server, _ = _bo_nginx._https_locations()
    co = _header_cap_dau(than_server)
    mong = {**_HEADER_CHUAN, _TEN_KHOA: _GIA_XOA}
    assert {k: co.get(k) for k in mong} == mong, co


_DONG_CHUAN = [
    "proxy_set_header Host $host;",
    "proxy_set_header X-Real-IP $remote_addr;",
    "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
    "proxy_set_header X-Forwarded-Proto $scheme;",
]
_DONG_XOA_KHOA = 'proxy_set_header X-QLTS-Proxy-Key "";'
_DONG_KHOA_THAT = 'proxy_set_header X-QLTS-Proxy-Key "${SOCKET_PROXY_KEY}";'
_DONG_CONNECTION = 'proxy_set_header Connection "";'


def _mau_nginx(server=None, api=None, socket=None, socket_them=""):
    """Mẫu nginx TỔNG HỢP (một server 443 có tên, ba location). Mặc định sạch."""
    server = _DONG_CHUAN + [_DONG_XOA_KHOA] if server is None else server
    api = [_DONG_CONNECTION] + _DONG_CHUAN + [_DONG_XOA_KHOA] if api is None else api
    socket = _DONG_CHUAN + [_DONG_KHOA_THAT, "proxy_set_header Upgrade $http_upgrade;"] if socket is None else socket

    def _dong(ds, thut):
        return "".join(" " * thut + d + "\n" for d in ds)

    return (
        "server {\n    listen 443 ssl;\n    server_name qlts.example;\n" + _dong(server, 4)
        + "    location / {\n        proxy_pass http://frontend;\n    }\n"
        + "    location /api/ {\n        proxy_pass http://backend;\n" + _dong(api, 8) + "    }\n"
        + "    location /socket.io/ {\n        proxy_pass http://backend;\n" + _dong(socket, 8) + socket_them + "    }\n"
        + "}\n"
    )


_MAU_N1S = {
    "i_location_thieu_mot_header": _mau_nginx(api=[_DONG_CONNECTION] + _DONG_CHUAN[1:] + [_DONG_XOA_KHOA]),
    "ii_x_real_ip_lay_gia_tri_client": _mau_nginx(
        api=[_DONG_CONNECTION, _DONG_CHUAN[0], "proxy_set_header X-Real-IP $http_x_real_ip;"] + _DONG_CHUAN[2:]
        + [_DONG_XOA_KHOA]
    ),
    "iii_location_long_chi_khai_x_real_ip": _mau_nginx(
        socket_them="        location /socket.io/x/ {\n            proxy_set_header X-Real-IP $http_x_real_ip;\n        }\n"
    ),
    "iv_if_long_chi_khai_x_real_ip": _mau_nginx(
        socket_them='        if ($http_upgrade = "") {\n            proxy_set_header X-Real-IP $remote_addr;\n        }\n'
    ),
    "v_cap_server_thieu_mot_header": _mau_nginx(server=_DONG_CHUAN[:3] + [_DONG_XOA_KHOA]),
    "vi_khoi_thieu_dong_xoa_khoa": _mau_nginx(api=[_DONG_CONNECTION] + _DONG_CHUAN),
    "vii_khoa_lay_tu_header_client": _mau_nginx(
        api=[_DONG_CONNECTION] + _DONG_CHUAN + ["proxy_set_header X-QLTS-Proxy-Key $http_x_qlts_proxy_key;"]
    ),
}


def test_n1s_mau_sach_khong_vi_pham():
    """N-1S đối chứng: mẫu tổng hợp sạch ⇒ 0 vi phạm (vi phạm ở các mẫu dưới là do CHỖ bị sửa, không do khung mẫu)."""
    assert _vi_pham_proxy_set_header(_mau_nginx()) == []


@pytest.mark.parametrize("ten_mau", sorted(_MAU_N1S))
def test_n1s_moi_mau_xau_dung_mot_vi_pham(ten_mau):
    """N-1S (guard tự thử): mỗi mẫu xấu cho ĐÚNG MỘT vi phạm — kể cả khối LỒNG (location trong location, `if`), thứ một
    guard chỉ duyệt con trực tiếp của server bỏ sót."""
    vi_pham = _vi_pham_proxy_set_header(_MAU_N1S[ten_mau])
    assert len(vi_pham) == 1, vi_pham


def test_n2a_location_socket_gui_dia_chi_do_nginx_do():
    """N-2a: location được CHỌN cho `/socket.io/` khai `X-Real-IP $remote_addr` (địa chỉ nginx đo, ghi đè bản client gửi)."""
    co = _header_cap_dau(_than_location_socket(_doc(_TEMPLATE_THAT)))
    assert co.get("x-real-ip") == "$remote_addr", co


def test_n2b_location_socket_dat_khoa_that_dung_nguyen_chu():
    """N-2b: location được chọn cho `/socket.io/` đặt `X-QLTS-Proxy-Key "${SOCKET_PROXY_KEY}"` ĐÚNG nguyên chữ — không
    `$http_x_qlts_proxy_key` (chuyển giá trị client), không giá trị khác."""
    co = _header_cap_dau(_than_location_socket(_doc(_TEMPLATE_THAT)))
    assert co.get(_TEN_KHOA) == _KHOA_RENDER, co


def test_n4_khoa_that_xuat_hien_mot_lan_va_chi_o_location_socket():
    """N-4: biến khoá xuất hiện ĐÚNG MỘT lần trong template (envsubst thay cả `$TEN` lẫn `${TEN}`) và nằm trong thân
    location được chọn cho `/socket.io/` — khoá không đi tới route HTTP nào."""
    tho = _doc(_TEMPLATE_THAT)
    so_lan = len(re.findall(r"\$\{?SOCKET_PROXY_KEY\b", tho))
    o_socket = _KHOA_RENDER in _bo_nginx._cap_dau(_than_location_socket(tho))
    assert (so_lan, o_socket) == (1, True), (so_lan, o_socket)


def test_n5_khoa_proxy_khong_lam_gay_parse_cua_dev(dv_nginx: dict):
    """N-5: khai báo `SOCKET_PROXY_KEY` của service nginx không dùng `:?` (Compose nội suy toàn tệp trước khi lọc profile ⇒
    `:?` làm gãy cả lệnh dev). Fail-closed thuộc guard entrypoint (N-6c) + preflight (IP-U7)."""
    moi_truong = dv_nginx.get("environment") or {}
    gia_tri = (
        dict(m.split("=", 1) for m in moi_truong if "=" in m)
        if isinstance(moi_truong, list)
        else moi_truong
    )
    khai_bao = str(gia_tri.get("SOCKET_PROXY_KEY", ""))
    assert ":?" not in khai_bao, khai_bao


def _chay_guard_bien(tmp_path: Path, khoa, *, tham_chieu: bool = True) -> subprocess.CompletedProcess:
    """Chạy guard `10-qlts-kiem-bien.sh` THẬT bằng `sh`, trên một thư mục template tạm (`NGINX_ENVSUBST_TEMPLATE_DIR`).
    `tham_chieu` — template có dùng biến khoá (production) hay không (bootstrap). `LC_ALL=C`: dải `[0-9a-f]` theo byte, như
    trong ảnh nginx alpine."""
    sh = shutil.which("sh")
    if sh is None:
        pytest.fail("cần `sh` để chạy guard nginx THẬT — không đo được không phải đạt")
    thu_muc = tmp_path / "templates"
    thu_muc.mkdir(exist_ok=True)
    noi_dung = (
        'location /socket.io/ { proxy_set_header X-QLTS-Proxy-Key "${SOCKET_PROXY_KEY}"; }\n'
        if tham_chieu else "server { listen 80; }\n"
    )
    (thu_muc / "default.conf.template").write_text(noi_dung, encoding="utf-8")
    moi_truong = {
        "PATH": os.environ.get("PATH", ""),
        "LC_ALL": "C",
        "DOMAIN": "qlts.example",
        "NGINX_ADMISSION_FROZEN": "false",
        "NGINX_ENVSUBST_TEMPLATE_DIR": str(thu_muc),
    }
    if khoa is not None:
        moi_truong["SOCKET_PROXY_KEY"] = khoa
    return subprocess.run(
        [sh, str(_GUARD_BIEN)], env=moi_truong, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )


@pytest.mark.parametrize("kieu", ["chu_ngoai_hex", "hex_qua_ngan"])
def test_n6b_guard_tu_choi_khong_in_gia_tri_hay_do_dai_khoa(tmp_path, kieu):
    """N-6b (IP-14): guard từ chối khoá sai định dạng mà KHÔNG in giá trị, KHÔNG in độ dài (log container đi vào
    `nginx-apply.sh` khi hỏng, rồi vào log Deploy công khai). Giá trị giả dễ nhận, sinh lúc chạy."""
    gia = ("GIA-KHOA-N6B-" + _secrets.token_hex(6)) if kieu == "chu_ngoai_hex" else _secrets.token_hex(8)
    kq = _chay_guard_bien(tmp_path, gia)
    ra = kq.stdout + kq.stderr
    assert (kq.returncode, "SOCKET_PROXY_KEY" in ra) == (1, True), "HẠ TẦNG: guard không từ chối đúng lý do (rc=%s)" % kq.returncode
    assert (gia in ra, str(len(gia)) in ra) == (False, False), "guard in giá trị / độ dài khoá"


@pytest.mark.parametrize("tham_chieu,rc_mong", [(True, 1), (False, 0)], ids=["template_dung_bien", "bootstrap_khong_dung"])
def test_n6c_guard_khoa_rong_chi_chan_khi_template_dung_bien(tmp_path, tham_chieu, rc_mong):
    """N-6c (IP-15, phương án A): khoá RỖNG + template có dùng biến ⇒ từ chối khởi động (rc 1); template không dùng
    (container bootstrap) + khoá rỗng ⇒ đi tiếp (rc 0)."""
    kq = _chay_guard_bien(tmp_path, "", tham_chieu=tham_chieu)
    assert kq.returncode == rc_mong, kq.stderr[-600:]


@pytest.mark.parametrize("nhan", [n for n in NHAN_KHOA_PROXY if n != "rong"])
def test_k_eq_validator_python_va_guard_nginx_cung_mot_luat(tmp_path, nhan):
    """K-EQ (IP-13, §7 — hai bản của một luật thì phải có test khoá bằng nhau): CÙNG một giá trị khác rỗng, validator
    `Settings` nhận ⇔ guard nginx nhận. Lệch là backend nhận khoá mà nginx từ chối (hoặc ngược lại) một cách âm thầm."""
    from pydantic import ValidationError

    from app.config import Settings

    gia_tri, _ = tra_khoa_proxy(nhan)
    try:
        Settings(APP_ENV="development", SOCKET_PROXY_KEY=gia_tri)
        python_nhan = True
    except ValidationError:
        python_nhan = False
    guard_nhan = _chay_guard_bien(tmp_path, gia_tri).returncode == 0
    assert python_nhan == guard_nhan, (nhan, python_nhan, guard_nhan)


#: N-7: tệp ĐƯỢC PHÉP chứa tên biến khoá (ngoài tài liệu `*.md` và mọi thư mục `tests*`). `socket_manager.py` có mặt vì
#: nó đọc `settings.SOCKET_PROXY_KEY` để truyền vào `get_socket_client_ip` (kế hoạch liệt `client_ip.py` "nếu cần").
_N7_TEP_CHO_PHEP = {
    "docker-compose.yml",
    "nginx/templates/default.conf.template",
    "nginx/docker-entrypoint.d/10-qlts-kiem-bien.sh",
    ".env.production.example",
    "Backend_FastAPI/app/config.py",
    "Backend_FastAPI/app/core/client_ip.py",
    "Backend_FastAPI/app/socket_manager.py",
    "Backend_FastAPI/scripts/preflight_config.py",
}


def _n7_duoc_phep(duong: str) -> bool:
    if duong in _N7_TEP_CHO_PHEP or duong.endswith(".md"):
        return True
    return any(phan.startswith("tests") for phan in duong.split("/")[:-1])


def test_n7_ten_bien_khoa_chi_o_tep_cho_phep():
    """N-7 (IP-14, tĩnh): tên `SOCKET_PROXY_KEY` chỉ ở danh sách cho phép — nên 0 lần trong `scripts/` và
    `.github/workflows/` (script deploy / workflow công khai là nơi một dòng `log`/`echo` thêm khoá đi thẳng ra log)."""
    goc = _tim_goc()
    kq = subprocess.run(["git", "ls-files", "-z"], cwd=str(goc), capture_output=True, timeout=60)
    assert kq.returncode == 0, "HẠ TẦNG: git ls-files hỏng (rc=%s)" % kq.returncode
    tep = [t for t in kq.stdout.decode("utf-8", "replace").split("\0") if t]
    assert len(tep) > 100, "HẠ TẦNG: git ls-files trả quá ít tệp (%d)" % len(tep)
    sai = []
    for t in tep:
        if _n7_duoc_phep(t):
            continue
        p = goc / t
        if p.is_file() and b"SOCKET_PROXY_KEY" in p.read_bytes():
            sai.append(t)
    assert sai == [], sai


def test_n7_guard_nginx_khong_in_gia_tri_khoa():
    """N-7 (IP-14, tĩnh): trong guard nginx, không lệnh `loi` / `echo` / `printf` nào (gộp dòng tiếp nối `\\`) mở rộng
    giá trị `$SOCKET_PROXY_KEY` / `${SOCKET_PROXY_KEY…}`. Ngoại lệ có tên: `${#SOCKET_PROXY_KEY}` (độ dài, chỉ để SO)."""
    dong_logic, dem = [], ""
    for d in _doc(_GUARD_BIEN).splitlines():
        d = d.split("#", 1)[0] if d.lstrip().startswith("#") else d
        if d.rstrip().endswith("\\"):
            dem += d.rstrip()[:-1] + " "
            continue
        dong_logic.append(dem + d)
        dem = ""
    sai = [
        " ".join(d.split()) for d in dong_logic
        if re.search(r"(^|[\s;|&(])(loi|echo|printf)\b", d)
        and re.search(r"\$SOCKET_PROXY_KEY\b|\$\{SOCKET_PROXY_KEY", d)
    ]
    assert sai == [], sai
