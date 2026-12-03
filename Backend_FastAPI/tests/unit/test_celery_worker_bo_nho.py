# -*- coding: utf-8 -*-
"""Khoá TĨNH bộ nhớ của worker Celery (R135, 03-12-2026).

Việc mà tệp này canh
====================

Phiếu đo production chỉ-đọc 03-12-2026 (``--concurrency=2``, 60 mẫu cgroup trong
30 phút, 180 dòng RSS theo tiến trình):

* cgroup worker chạm đỉnh **488,6 / 512 MiB** (95,4 %) — biên ~23 MiB;
* tiến trình chính ~152 MiB (RSS cao nhất 155.408 KiB);
* con mới sinh ~125 MiB (128.504 KiB), sau vài việc lên 160–235 MiB và giữ
  (cao nhất 240.948 KiB); con được thay sau 50 việc
  (``worker_max_tasks_per_child=50``).

Hai cơ chế đi CẶP, nên tệp này khoá cả hai và khoá cả quan hệ giữa chúng:

1. **Trần container** — ``docker-compose.yml``, service ``celery-worker``,
   ``deploy.resources.limits.memory``: 512M → **768M**.
2. **Ngưỡng thay con** — ``Backend_FastAPI/app/celery_app.py``,
   ``worker_max_memory_per_child`` = **256_000** (ĐƠN VỊ KiB, tức 250 MiB).

Chỉ nâng trần mà để con phình vô hạn thì chỉ dời điểm vỡ; chỉ đặt ngưỡng mà trần
vẫn 512M thì một chính + hai con ở ngưỡng đã vượt trần.

⚠️ ĐƠN VỊ KiB là điểm tinh vi nhất. Đọc từ mã Celery 5.5.3 / billiard 4.2.2 trong
``requirements.txt``: ``billiard/pool.py`` so ``mem_rss()`` (kB) với đúng giá trị
này và in "(<used>KiB / <max>KiB)". Ghi nhầm theo byte (``250 * 1024 * 1024``) thì
cờ vẫn "có mặt" nhưng là 250 GiB ⇒ KHÔNG BAO GIỜ thay con. Phép kiểm "lớn hơn con
mới sinh" KHÔNG bắt được lỗi này (số quá lớn vẫn lớn hơn) — nên có thêm cận trên
ở ca ``test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker``.

Tám ca, mỗi ca MỘT bất biến (CLAUDE.md §3):

* ``test_tran_bo_nho_worker_production_la_768m``
* ``test_lop_compose_khac_khong_dat_lai_tran_worker`` — trần chỉ khai ở MỘT nơi
* ``test_worker_max_memory_per_child_bang_gia_tri_da_chot``
* ``test_worker_max_memory_per_child_cao_hon_rss_con_do_duoc`` — cận dưới
* ``test_worker_max_tasks_per_child_van_la_50``
* ``test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker`` — cận trên
* ``test_lenh_worker_khong_dung_co_cli_de_nguong_bo_nho`` — nguồn chuẩn duy nhất
* ``test_tong_tran_service_production_khong_vuot_6144_mib``

Tại sao đọc TĨNH (yaml + ast), không import ``celery_app``
==========================================================

Ca thuần: không cần Docker, không cần Celery, không cần CSDL/Redis, chạy trong
vài mili-giây. Giá trị cấu hình lấy bằng AST từ ``celery_app.conf.update(...)``;
một khoá bị khai thêm lần nữa (gán thuộc tính, khoá chuỗi, tên) ⇒ ĐỎ thay vì
đoán lần nào thắng.

[GIỚI HẠN] — nói rõ để đừng đọc quá:

* Không đo hành vi THẬT của Celery (con có bị thay ở ngưỡng không) — cần một
  worker chạy; phần ấy dựa vào đọc mã billiard, ghi ở ``celery_app.py``.
* Không thấy ``.env.production`` (tệp bí mật, không có trong kho): biến môi
  trường ``CELERY_WORKER_MAX_*`` đặt ở đó không bị ca ``..._cli_de_...`` phát hiện;
  ca chỉ soi ``command`` và ``environment`` ghi trong compose.
* ``certbot`` không có trần bộ nhớ ⇒ không nằm trong tổng; ngưỡng 6144 MiB chừa
  chỗ cho nó.
"""

from __future__ import annotations

import ast
import pathlib
import re

import yaml

_GOC = pathlib.Path(__file__).resolve().parents[3]
DUONG_COMPOSE = _GOC / "docker-compose.yml"
DUONG_COMPOSE_LOP_KHAC = (
    _GOC / "docker-compose.override.yml",
    _GOC / "docker-compose.rollback.yml",
    _GOC / "docker-compose.ci.yml",
    _GOC / "docker-compose.smoke.yml",
)
DUONG_CELERY_APP = _GOC / "Backend_FastAPI" / "app" / "celery_app.py"

# --- Số đo production chỉ-đọc 03-12-2026 (RSS theo tiến trình, KiB) -----------
#: Con mới sinh (pid 436 lúc vừa thay: 128.504; pid 554: 128.500).
RSS_CON_MOI_SINH_KIB = 128_504
#: Con ở mức giữ ổn định CAO NHẤT trong 30 phút (pid 75).
RSS_CON_GIU_CAO_NHAT_KIB = 240_948
#: Tiến trình chính (cao nhất 155.408; gần như hằng).
RSS_TIEN_TRINH_CHINH_KIB = 155_408

# --- Giá trị đã chốt (R135) --------------------------------------------------
TRAN_WORKER_MIB = 768
#: 250 MiB tính bằng KiB. ĐƠN VỊ KiB (billiard 4.2.2), không phải byte / MiB.
NGUONG_THAY_CON_KIB = 250 * 1024
SO_VIEC_MOI_CON = 50

# --- Cận cho TỔNG trần mọi service production --------------------------------
#: RAM thật của VPS: ``free -m`` ngày 03-12-2026 = 7941 MiB (+ swap 1023 MiB).
RAM_MAY_MIB = 7941
#: 6 GiB. Chừa 1797 MiB (22,6 %) cho nhân, dockerd, sshd, ``certbot`` (không có
#: trần) và bộ đệm tệp. Tổng trần hiện tại 4480 MiB (đếm cả nginx-candidate và
#: nginx-bootstrap — thận trọng, bootstrap không chạy cùng nginx) ⇒ còn ~1664 MiB
#: để nâng. Nâng một service mà vượt ⇒ ĐỎ, để người nâng phải nghĩ tới RAM máy.
TONG_TRAN_TOI_DA_MIB = 6 * 1024
#: Các service lõi phải ĐỌC ĐƯỢC trần — kẻo đổi cấu trúc ``deploy`` làm tổng về 0
#: và ca xanh rỗng.
SERVICE_LOI = frozenset(
    {"postgres", "redis", "backend", "celery-worker", "celery-beat", "frontend", "nginx"}
)

_RE_DON_VI_BO_NHO = re.compile(r"(\d+)([MG])")
_RE_CONCURRENCY = re.compile(r"--concurrency[= ](\d+)")
_RE_CO_CLI_DE = re.compile(r"max[-_](?:memory|tasks)[-_]per[-_]child", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Đọc compose
# ---------------------------------------------------------------------------


def _doc(duong: pathlib.Path) -> str:
    return duong.read_text(encoding="utf-8")


def _compose(duong: pathlib.Path) -> dict:
    # `!reset` / `!override` là thẻ riêng của Compose, `safe_load` không biết. Ở đây
    # chỉ cần cấu trúc khoá nên bỏ thẻ (cùng cách `test_rollback_asset_contract`).
    tho = _doc(duong).replace("!reset ", "").replace("!override ", "")
    return yaml.safe_load(tho)


def _co_tran(dich_vu: dict) -> bool:
    return bool(
        ((dich_vu.get("deploy") or {}).get("resources") or {}).get("limits", {}).get("memory")
    )


def _tran_mib(dich_vu: dict, ten: str) -> int:
    """Trần bộ nhớ của service, đổi ra MiB. Fail-closed với mọi dạng lạ.

    Chỉ nhận ``<số>M`` / ``<số>G`` (đúng dạng đang dùng trong kho). Đo trên
    production: ``512M`` ⇒ ``HostConfig.Memory=536870912`` (= 512 × 1024²) và
    ``1G`` ⇒ ``docker stats`` ghi 1024 MiB ⇒ hệ nhị phân. Dạng khác (``mb``,
    ``gb``, chữ thường, số trần byte) ⇒ ĐỎ thay vì đoán đơn vị.
    """
    tho = ((dich_vu.get("deploy") or {}).get("resources") or {}).get("limits", {}).get("memory")
    assert tho is not None, (
        "service %r không còn khai deploy.resources.limits.memory — không có trần "
        "thì tổng trần cũng không còn nghĩa." % ten
    )
    khop = _RE_DON_VI_BO_NHO.fullmatch(str(tho))
    assert khop is not None, (
        "service %r: trần bộ nhớ %r không đúng dạng <số>M hoặc <số>G. Bộ đọc cố ý "
        "không đoán đơn vị khác — nếu đổi dạng khai, cập nhật bộ đọc kèm phép đo "
        "(docker inspect HostConfig.Memory) rồi mới nới." % (ten, tho)
    )
    so, don_vi = int(khop.group(1)), khop.group(2)
    return so if don_vi == "M" else so * 1024


def _lenh(dich_vu: dict) -> str:
    lenh = dich_vu.get("command")
    if isinstance(lenh, list):
        return " ".join(str(p) for p in lenh)
    return str(lenh or "")


def _khoa_moi_truong(dich_vu: dict) -> list[str]:
    mt = dich_vu.get("environment") or {}
    if isinstance(mt, dict):
        return [str(k) for k in mt]
    return [str(m).split("=", 1)[0] for m in mt]


# ---------------------------------------------------------------------------
# Đọc celery_app.py bằng AST
# ---------------------------------------------------------------------------


def _la_conf_update(ham: ast.expr) -> bool:
    """``celery_app.conf.update``."""
    return (
        isinstance(ham, ast.Attribute)
        and ham.attr == "update"
        and isinstance(ham.value, ast.Attribute)
        and ham.value.attr == "conf"
        and isinstance(ham.value.value, ast.Name)
        and ham.value.value.id == "celery_app"
    )


def _hang_so(nut: ast.expr, khoa: str) -> int:
    """Giá trị nguyên của một biểu thức hằng (cho phép ``+ - * // **`` và dấu âm).

    Cho phép biểu thức vì ``250 * 1024`` là cách viết tự nhiên của "250 MiB";
    và vì biến thể sai đơn vị ``250 * 1024 * 1024`` PHẢI được đọc ra thành số thật
    chứ không được lọt qua như "không đọc được".
    """
    if isinstance(nut, ast.Constant) and isinstance(nut.value, int) and not isinstance(nut.value, bool):
        return nut.value
    if isinstance(nut, ast.UnaryOp) and isinstance(nut.op, ast.USub):
        return -_hang_so(nut.operand, khoa)
    if isinstance(nut, ast.BinOp):
        trai, phai = _hang_so(nut.left, khoa), _hang_so(nut.right, khoa)
        if isinstance(nut.op, ast.Add):
            return trai + phai
        if isinstance(nut.op, ast.Sub):
            return trai - phai
        if isinstance(nut.op, ast.Mult):
            return trai * phai
        if isinstance(nut.op, ast.FloorDiv):
            return trai // phai
        if isinstance(nut.op, ast.Pow) and 0 <= phai <= 64:
            return trai**phai
    raise AssertionError(
        "%s phải là hằng số nguyên viết thẳng (cho phép + - * // ** giữa các số). "
        "Đọc được dạng khác (tên biến, gọi hàm, biến môi trường) là phải đo lại "
        "giá trị THẬT mà worker nhận — bộ đọc tĩnh này cố ý không đoán."
        % khoa
    )


def _gia_tri_celery(khoa: str) -> int:
    """Giá trị của một khoá cấu hình Celery, đọc từ ``celery_app.conf.update(...)``.

    Mỗi khoá chỉ được xuất hiện ĐÚNG MỘT lần trong tệp, và lần ấy phải là đối số
    từ khoá của ``celery_app.conf.update``. Gán thêm kiểu
    ``celery_app.conf.<khoa> = ...`` ở chỗ khác (thắng bằng thứ tự chạy) là một
    nguồn thứ hai — ĐỎ, không đoán lần nào thắng.
    """
    cay = ast.parse(_doc(DUONG_CELERY_APP))
    cac_cho: list[tuple[str, ast.AST]] = []
    for nut in ast.walk(cay):
        if isinstance(nut, ast.keyword) and nut.arg == khoa:
            cac_cho.append(("đối số từ khoá", nut.value))
        elif isinstance(nut, ast.Attribute) and nut.attr == khoa:
            cac_cho.append(("thuộc tính", nut))
        elif isinstance(nut, ast.Name) and nut.id == khoa:
            cac_cho.append(("tên", nut))
        elif isinstance(nut, ast.Constant) and nut.value == khoa:
            cac_cho.append(("khoá chuỗi", nut))
    assert len(cac_cho) == 1, (
        "celery_app.py phải khai %s ĐÚNG MỘT lần (trong celery_app.conf.update), "
        "thấy %d lần: %s." % (khoa, len(cac_cho), [c[0] for c in cac_cho])
    )
    loai, nut = cac_cho[0]
    trong_update = any(
        isinstance(c, ast.Call)
        and _la_conf_update(c.func)
        and any(k.arg == khoa and k.value is nut for k in c.keywords)
        for c in ast.walk(cay)
    )
    assert loai == "đối số từ khoá" and trong_update, (
        "%s phải là đối số từ khoá của celery_app.conf.update(...), không phải "
        "%s ở chỗ khác." % (khoa, loai)
    )
    return _hang_so(nut, khoa)


# ---------------------------------------------------------------------------
# Trần container
# ---------------------------------------------------------------------------


def test_tran_bo_nho_worker_production_la_768m() -> None:
    """Bất biến: ``celery-worker`` trong compose production có trần đúng 768 MiB."""
    dich_vu = _compose(DUONG_COMPOSE)["services"]["celery-worker"]
    tran = _tran_mib(dich_vu, "celery-worker")
    assert tran == TRAN_WORKER_MIB, (
        "trần bộ nhớ celery-worker = %d MiB, đã chốt %d MiB (R135). Đổi số này là "
        "đổi cả bất đẳng thức một-chính-cộng-các-con ở "
        "test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker — đo lại trước."
        % (tran, TRAN_WORKER_MIB)
    )


def test_lop_compose_khac_khong_dat_lai_tran_worker() -> None:
    """Bất biến: trần worker chỉ khai ở ``docker-compose.yml`` (một nguồn chuẩn).

    ``-f docker-compose.rollback.yml`` (rollback) hay override / ci / smoke đặt
    chồng lên tệp gốc: một lớp tự khai trần cho ``celery-worker`` sẽ thay 768M
    bằng số khác mà không ai thấy ở tệp gốc — đúng kiểu lớp rollback quay về 512M.
    """
    vi_pham: list[str] = []
    for duong in DUONG_COMPOSE_LOP_KHAC:
        dich_vu = (_compose(duong).get("services") or {}).get("celery-worker") or {}
        if _co_tran(dich_vu):
            vi_pham.append("%s: deploy.resources.limits.memory" % duong.name)
        for khoa in ("mem_limit", "memswap_limit", "mem_reservation"):
            if khoa in dich_vu:
                vi_pham.append("%s: %s" % (duong.name, khoa))
    assert not vi_pham, (
        "lớp compose khác đặt lại giới hạn bộ nhớ cho celery-worker (%s). Trần chỉ "
        "khai ở docker-compose.yml." % "; ".join(vi_pham)
    )


# ---------------------------------------------------------------------------
# Ngưỡng thay con
# ---------------------------------------------------------------------------


def test_worker_max_memory_per_child_bang_gia_tri_da_chot() -> None:
    """Bất biến: ngưỡng = 256_000 KiB (250 MiB) — số đã chốt ở R135."""
    gia_tri = _gia_tri_celery("worker_max_memory_per_child")
    assert gia_tri == NGUONG_THAY_CON_KIB, (
        "worker_max_memory_per_child = %d, đã chốt %d (KiB — billiard 4.2.2; KHÔNG "
        "phải byte / MiB). Đổi số ⇒ đo lại RSS con trên production và cập nhật hằng "
        "RSS_* + chú thích ở celery_app.py cùng lượt." % (gia_tri, NGUONG_THAY_CON_KIB)
    )


def test_worker_max_memory_per_child_cao_hon_rss_con_do_duoc() -> None:
    """Bất biến: ngưỡng cao hơn mức RSS con giữ ổn định cao nhất đã đo.

    Thấp hơn ⇒ con đang chạy bình thường (160–235 MiB) bị thay sau MỖI việc rồi
    sinh lại ~125 MiB, rồi lại phình: bộ nhớ nhấp nhô và CPU đốt vô ích. Mức giữ
    cao nhất (240.948 KiB) đã lớn hơn mức con mới sinh (128.504 KiB), nên cận này
    gồm luôn ý "cao hơn con mới sinh".
    """
    gia_tri = _gia_tri_celery("worker_max_memory_per_child")
    assert gia_tri > RSS_CON_GIU_CAO_NHAT_KIB, (
        "worker_max_memory_per_child = %d KiB ≤ mức RSS con giữ cao nhất đã đo "
        "(%d KiB; con mới sinh %d KiB) ⇒ con bị thay liên tục."
        % (gia_tri, RSS_CON_GIU_CAO_NHAT_KIB, RSS_CON_MOI_SINH_KIB)
    )


def test_worker_max_tasks_per_child_van_la_50() -> None:
    """Bất biến: ``worker_max_tasks_per_child`` không đổi (50) — R135 chỉ THÊM ngưỡng bộ nhớ."""
    gia_tri = _gia_tri_celery("worker_max_tasks_per_child")
    assert gia_tri == SO_VIEC_MOI_CON, (
        "worker_max_tasks_per_child = %d, phải giữ %d (R135 không đổi cơ chế thay "
        "con theo số việc)." % (gia_tri, SO_VIEC_MOI_CON)
    )


def test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker() -> None:
    """Bất biến: tiến trình chính + (concurrency × ngưỡng) < trần container worker.

    Đây là cận TRÊN của ngưỡng, ràng nó vào trần và vào ``--concurrency`` của
    chính lệnh chạy. Nó bắt hai lỗi mà "ngưỡng > con mới sinh" để lọt:
    ngưỡng sai đơn vị (byte thay KiB ⇒ số quá lớn, cờ vô hiệu) và trần bị hạ về
    512M (một chính + hai con ở ngưỡng đã 651,8 MiB > 512 MiB).

    Cộng RSS từng tiến trình là cận trên của bộ nhớ thật (trang dùng chung giữa
    cha / con bị đếm nhiều lần) — cố ý thận trọng. Phần dư (768 MiB − 651,8 MiB)
    là chỗ cho một việc vọt giữa hai lần kiểm: Celery chỉ kiểm SAU khi việc xong.
    """
    dich_vu = _compose(DUONG_COMPOSE)["services"]["celery-worker"]
    khop = _RE_CONCURRENCY.findall(_lenh(dich_vu))
    assert len(khop) == 1, (
        "lệnh celery-worker phải có đúng một --concurrency=<số>, thấy %r." % (khop,)
    )
    so_con = int(khop[0])
    tran_kib = _tran_mib(dich_vu, "celery-worker") * 1024
    nguong = _gia_tri_celery("worker_max_memory_per_child")
    tong = RSS_TIEN_TRINH_CHINH_KIB + so_con * nguong
    assert tong < tran_kib, (
        "1 tiến trình chính (%d KiB) + %d con × ngưỡng %d KiB = %d KiB ≥ trần "
        "container %d KiB (%d MiB) ⇒ con ở ngưỡng cũng đủ làm vỡ trần, hoặc ngưỡng "
        "sai đơn vị (Celery tính KiB)."
        % (RSS_TIEN_TRINH_CHINH_KIB, so_con, nguong, tong, tran_kib, tran_kib // 1024)
    )


def test_lenh_worker_khong_dung_co_cli_de_nguong_bo_nho() -> None:
    """Bất biến: nguồn chuẩn của ngưỡng thay con chỉ là ``celery_app.py``.

    Với Celery, đối số dòng lệnh thắng cấu hình (``app.either`` lấy giá trị truyền
    vào trước, rồi mới tới ``conf``). Một ``--max-memory-per-child=…`` thêm vào
    ``command`` (production hoặc override dev), hay biến môi trường cùng nghĩa
    khai trong compose, sẽ đè lên giá trị đã khoá mà ca đọc ``celery_app.py`` vẫn
    xanh. Cùng lý do với ``--max-tasks-per-child``.
    """
    vi_pham: list[str] = []
    for duong in (DUONG_COMPOSE, _GOC / "docker-compose.override.yml"):
        dich_vu = (_compose(duong).get("services") or {}).get("celery-worker") or {}
        if _RE_CO_CLI_DE.search(_lenh(dich_vu)):
            vi_pham.append("%s: command = %r" % (duong.name, _lenh(dich_vu)))
        for khoa in _khoa_moi_truong(dich_vu):
            if _RE_CO_CLI_DE.search(khoa):
                vi_pham.append("%s: environment %s" % (duong.name, khoa))
    assert not vi_pham, (
        "ngưỡng thay con bị đặt ở NGUỒN THỨ HAI ngoài celery_app.py: %s."
        % "; ".join(vi_pham)
    )


# ---------------------------------------------------------------------------
# Tổng trần mọi service
# ---------------------------------------------------------------------------


def test_tong_tran_service_production_khong_vuot_6144_mib() -> None:
    """Bất biến: tổng trần bộ nhớ mọi service trong compose production ≤ 6144 MiB.

    Máy production có 7941 MiB RAM. Nâng trần một service (như lần này nâng worker
    512M → 768M) là lấy thêm từ cùng một ngân sách; không có phép cộng thì lần nâng
    thứ ba lặng lẽ vượt RAM thật và bị OOM-killer chọn nạn nhân (có thể là
    PostgreSQL). Đếm MỌI service có trần — kể cả ``nginx-candidate`` (chạy cạnh
    ``nginx`` lúc áp cấu hình) và ``nginx-bootstrap`` (lần cấp chứng thư đầu): thận
    trọng hơn thực tế vài trăm MiB, đổi lại không cần tranh luận service nào
    "thật sự chạy cùng nhau".
    """
    dich_vu = _compose(DUONG_COMPOSE)["services"]
    co_tran = {ten: cau for ten, cau in dich_vu.items() if _co_tran(cau)}
    thieu = sorted(SERVICE_LOI - set(co_tran))
    assert not thieu, (
        "không đọc được trần bộ nhớ của service lõi %s — tổng sẽ thấp giả." % thieu
    )
    tung_cai = {ten: _tran_mib(cau, ten) for ten, cau in co_tran.items()}
    tong = sum(tung_cai.values())
    assert tong <= TONG_TRAN_TOI_DA_MIB, (
        "tổng trần bộ nhớ các service = %d MiB > %d MiB (máy %d MiB RAM; chừa chỗ "
        "cho nhân, dockerd, certbot, bộ đệm tệp). Chi tiết: %s. Nâng thêm thì "
        "phải nâng RAM máy hoặc hạ trần chỗ khác."
        % (tong, TONG_TRAN_TOI_DA_MIB, RAM_MAY_MIB, dict(sorted(tung_cai.items())))
    )
