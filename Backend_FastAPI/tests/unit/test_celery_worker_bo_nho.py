# -*- coding: utf-8 -*-
"""Khoá TĨNH bộ nhớ của worker Celery (R135, 03-12-2026; sửa theo Codex 04-12-2026).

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

Mười một ca, mỗi ca MỘT bất biến (CLAUDE.md §3):

* ``test_tran_bo_nho_worker_production_la_768m``
* ``test_lop_compose_khac_khong_dat_lai_tran_worker`` — trần chỉ khai ở MỘT nơi;
  ĐỌC THẺ ``!reset`` / ``!override`` (không bỏ thẻ rồi chỉ kiểm truthy)
* ``test_tran_worker_hieu_luc_o_moi_chong_lop_production_la_768m`` — trần HIỆU LỰC
  sau khi gộp đúng nghĩa Compose, ở từng chồng lớp áp ở production
* ``test_tran_backend_hieu_luc_o_moi_chong_lop_production_la_2048m`` — cùng cách đo, cho
  service ``backend``
* ``test_worker_max_memory_per_child_bang_gia_tri_da_chot``
* ``test_worker_max_memory_per_child_cao_hon_rss_con_do_duoc`` — cận dưới
* ``test_worker_max_tasks_per_child_van_la_50``
* ``test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker`` — cận trên
* ``test_lenh_worker_khong_dung_co_cli_de_nguong_bo_nho`` — nguồn chuẩn duy nhất,
  soi MỌI tệp compose trong kho (liệt kê bằng máy), không riêng production + override
* ``test_tong_tran_service_production_khong_vuot_6144_mib``
* ``test_moi_service_production_deu_co_tran_tru_ngoai_le_tuong_minh`` — service
  mới không khai trần ⇒ ĐỎ, trừ ``SERVICE_KHONG_TRAN_CHO_PHEP``

Sửa theo Codex 04-12-2026 (K4) — vì sao bản đầu chưa đủ
========================================================

* **T2 bỏ thẻ rồi kiểm truthy.** Bản đầu đọc ``!reset`` / ``!override`` bằng cách
  ``replace`` chúng khỏi văn bản. Khi đó ``memory: !reset null`` thành
  ``memory: null`` — giá trị rỗng, ca chỉ hỏi "lớp này có KHAI trần không?" và trả
  lời "không" ⇒ XANH, trong khi Compose đọc đúng dòng ấy là **xoá trần**. Nay thẻ
  được đọc đúng nghĩa (``!reset`` = khoá biến mất, ``!override`` = thay hẳn, không
  gộp) và một lớp chạm tới đường ``deploy.resources.limits.memory`` của worker bằng
  BẤT KỲ cách nào ⇒ ĐỎ.
* **T8 bỏ qua mọi service không trần**, không chỉ ``certbot``. Service mới quên khai
  trần lọt ngoài tổng. Nay có danh sách ngoại lệ TƯỜNG MINH có lý do.
* **T7 chỉ soi production + override.** Lớp rollback (áp thật ở production khi lùi)
  và mọi tệp compose khác trong kho bị bỏ. Nay soi tất cả, kể cả ``entrypoint`` và
  giá trị biến môi trường, trên mọi service.

Chồng lớp áp ở production (theo ``CLAUDE.md`` và RUNBOOK): lệnh thường chỉ
``-f docker-compose.yml``; rollback thêm ``-f docker-compose.rollback.yml``. Hai
chồng ấy là ``CHONG_LOP_PRODUCTION``. Override dev, ci, smoke, e2e nginx KHÔNG áp ở
production nhưng vẫn bị canh bởi T2 / T7 (Compose tự nạp override dev khi thiếu
``-f`` — đã có ca khác khoá lệnh thiếu ``-f``).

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
  ca chỉ soi ``command`` / ``entrypoint`` / ``environment`` ghi trong compose.
* Bộ gộp lớp là bản RÚT GỌN của Compose cho đúng các khoá ta đọc: mapping gộp theo
  khoá, ``!reset`` xoá, ``!override`` thay; danh sách (``command``, ``entrypoint``)
  được THAY chứ không nối; ``environment`` dạng danh sách được quy về mapping.
  ``extends:`` KHÔNG được giải. Không thay cho ``docker compose config`` (cấm ở
  đây: in cấu hình = giải mật) — hậu kiểm sau deploy vẫn phải đọc
  ``HostConfig.Memory`` thật.
* ``certbot`` không có trần bộ nhớ ⇒ không nằm trong tổng; ngưỡng 6144 MiB chừa
  chỗ cho nó (ngoại lệ tường minh ở ``SERVICE_KHONG_TRAN_CHO_PHEP``).
"""

from __future__ import annotations

import ast
import functools
import os
import pathlib
import re

import yaml

_GOC = pathlib.Path(__file__).resolve().parents[3]
DUONG_COMPOSE = _GOC / "docker-compose.yml"
DUONG_ROLLBACK = _GOC / "docker-compose.rollback.yml"
#: Các lớp mà bộ liệt kê PHẢI thấy (neo chống canh hụt). Lớp mới ngoài danh sách này
#: vẫn được `_cac_lop_compose` tự tìm ra — danh sách này chỉ để ca đỏ khi một lớp
#: đã biết bị bộ liệt kê làm rơi mất.
DUONG_COMPOSE_LOP_KHAC = (
    _GOC / "docker-compose.override.yml",
    DUONG_ROLLBACK,
    _GOC / "docker-compose.ci.yml",
    _GOC / "docker-compose.smoke.yml",
)
DUONG_CELERY_APP = _GOC / "Backend_FastAPI" / "app" / "celery_app.py"

#: Chồng lớp THẬT SỰ áp ở production: (nhãn, các tệp theo thứ tự ``-f``). Lệnh thường
#: chỉ ``-f docker-compose.yml``; rollback thêm ``-f docker-compose.rollback.yml``
#: (``docker-compose.rollback.yml`` ghi cách dùng ở đầu tệp).
CHONG_LOP_PRODUCTION = (
    ("production", (DUONG_COMPOSE,)),
    ("rollback", (DUONG_COMPOSE, DUONG_ROLLBACK)),
)

# --- Số đo production chỉ-đọc 03-12-2026 (RSS theo tiến trình, KiB) -----------
#: Con mới sinh (pid 436 lúc vừa thay: 128.504; pid 554: 128.500).
RSS_CON_MOI_SINH_KIB = 128_504
#: Con ở mức giữ ổn định CAO NHẤT trong 30 phút (pid 75).
RSS_CON_GIU_CAO_NHAT_KIB = 240_948
#: Tiến trình chính (cao nhất 155.408; gần như hằng).
RSS_TIEN_TRINH_CHINH_KIB = 155_408

# --- Giá trị đã chốt (R135) --------------------------------------------------
TRAN_WORKER_MIB = 768
#: Đo production chỉ-đọc: dùng 1.155 MB, đỉnh 1.932 MB (nguyên nhân đỉnh chưa rõ) ⇒ trần
#: 1 GiB cũ không đủ; 2 GiB là mức đã đặt tay trên máy chủ và owner chốt ghi vào mã.
TRAN_BACKEND_MIB = 2048
#: 250 MiB tính bằng KiB. ĐƠN VỊ KiB (billiard 4.2.2), không phải byte / MiB.
NGUONG_THAY_CON_KIB = 250 * 1024
SO_VIEC_MOI_CON = 50

# --- Cận cho TỔNG trần mọi service production --------------------------------
#: RAM thật của VPS: ``free -m`` ngày 03-12-2026 = 7941 MiB (+ swap 1023 MiB).
RAM_MAY_MIB = 7941
#: 6 GiB. Chừa 1797 MiB (22,6 %) cho nhân, dockerd, sshd, ``certbot`` (không có
#: trần) và bộ đệm tệp. Tổng trần hiện tại 5504 MiB (đếm cả nginx-candidate và
#: nginx-bootstrap — thận trọng, bootstrap không chạy cùng nginx) ⇒ còn ~640 MiB
#: để nâng. Nâng một service mà vượt ⇒ ĐỎ, để người nâng phải nghĩ tới RAM máy.
TONG_TRAN_TOI_DA_MIB = 6 * 1024
#: Các service lõi phải ĐỌC ĐƯỢC trần — kẻo đổi cấu trúc ``deploy`` làm tổng về 0
#: và ca xanh rỗng.
SERVICE_LOI = frozenset(
    {"postgres", "redis", "backend", "celery-worker", "celery-beat", "frontend", "nginx"}
)
#: Service production được PHÉP không có trần bộ nhớ — danh sách NGOẠI LỆ TƯỜNG MINH
#: (Codex 04-12, K4-2). Mỗi mục kèm lý do. Service mới không trần mà không có mặt ở
#: đây ⇒ ĐỎ. Mục thừa (service đã biến mất, hoặc đã có trần) ⇒ cũng ĐỎ, để danh sách
#: không âm thầm thành giấy phép trống.
SERVICE_KHONG_TRAN_CHO_PHEP = {
    "certbot": (
        "chỉ chạy vòng lặp `certbot renew` mỗi 12 giờ rồi ngủ; chưa đo RSS, chưa có "
        "trần — Q-WK-3 chờ owner chốt (bàn giao 03-12-2026 §10). Ngưỡng tổng 6144 MiB "
        "đã chừa chỗ cho nó."
    ),
}

_RE_DON_VI_BO_NHO = re.compile(r"(\d+)([MG])")
_RE_CONCURRENCY = re.compile(r"--concurrency[= ](\d+)")
_RE_CO_CLI_DE = re.compile(r"max[-_](?:memory|tasks)[-_]per[-_]child", re.IGNORECASE)
#: Tên biến môi trường cùng nghĩa với cờ CLI (Celery: tiền tố ``CELERY_`` do
#: ``auto_envvar_prefix`` và tên cũ ``CELERYD_``). ``_RE_CO_CLI_DE`` phải khớp CẢ BỐN;
#: ca ``..._cli_de_...`` kiểm điều đó trước khi quét, để ai thu hẹp biểu thức thì đỏ.
TEN_BIEN_NGUONG_THU_HAI = (
    "CELERYD_MAX_MEMORY_PER_CHILD",
    "CELERY_WORKER_MAX_MEMORY_PER_CHILD",
    "CELERYD_MAX_TASKS_PER_CHILD",
    "CELERY_WORKER_MAX_TASKS_PER_CHILD",
)
_KHOA_BO_NHO_O_MUC_DICH_VU = ("mem_limit", "memswap_limit", "mem_reservation")

#: Tên tệp compose (``docker-compose.yml``, ``docker-compose.rollback.yml``,
#: ``compose.yaml``…). Dùng ``fullmatch``.
_RE_TEN_COMPOSE = re.compile(r"(?:docker-)?compose[^/\\]*\.ya?ml")
#: ``-f <đường dẫn>.yml`` trong tài liệu / script vận hành.
_RE_THAM_CHIEU_F = re.compile(r"(?:^|[\s\"'=])-f\s+[\"']?([A-Za-z0-9_./-]+\.ya?ml)\b")
_THU_MUC_BO_QUA = frozenset(
    {".git", "node_modules", "venv", ".venv", "__pycache__", ".next", ".pytest_cache"}
)
_THU_MUC_VAN_HANH = ("Documents", "scripts", "tests-e2e", ".github")
_DUOI_VAN_HANH = frozenset({".md", ".sh", ".cmd", ".ps1", ".yml", ".yaml"})


# ---------------------------------------------------------------------------
# Đọc compose — hiểu thẻ ``!reset`` / ``!override`` ĐÚNG NGHĨA COMPOSE
# ---------------------------------------------------------------------------


class _Xoa:
    """Giá trị gắn thẻ ``!reset``: khoá bị XOÁ khỏi bản gộp.

    Giá trị đi kèm thẻ (``null`` / ``[]`` / ``{}``) không đổi nghĩa — Compose bỏ qua.
    """

    def __repr__(self) -> str:  # pragma: no cover - chỉ để thông báo lỗi dễ đọc
        return "!reset"


class _Thay:
    """Giá trị gắn thẻ ``!override``: THAY HẲN giá trị lớp dưới, không gộp."""

    def __init__(self, gia_tri: object) -> None:
        self.gia_tri = gia_tri

    def __repr__(self) -> str:  # pragma: no cover
        return "!override %r" % (self.gia_tri,)


class _NapCompose(yaml.SafeLoader):
    """SafeLoader giữ lại thẻ Compose dưới dạng dấu hiệu (``_Xoa`` / ``_Thay``).

    Khác bản ``_LoaderCompose`` ở ``test_nginx_template_packaging.py`` (trả ``None``
    cho ``!reset``): ca này cần BIẾT thẻ đã có mặt, vì "khoá bị xoá" và "khoá rỗng"
    là hai chuyện khác nhau.
    """


def _dung_reset(nap: _NapCompose, nut: yaml.Node) -> _Xoa:
    return _Xoa()


def _dung_override(nap: _NapCompose, nut: yaml.Node) -> _Thay:
    if isinstance(nut, yaml.MappingNode):
        gia_tri = nap.construct_mapping(nut, deep=True)
    elif isinstance(nut, yaml.SequenceNode):
        gia_tri = nap.construct_sequence(nut, deep=True)
    else:
        # Nút vô hướng gắn thẻ: trả lại kiểu YAML tự nhiên của nó (``null`` → None,
        # ``5`` → int) chứ không phải chuỗi thô.
        nut_tran = yaml.ScalarNode(nap.resolve(yaml.ScalarNode, nut.value, (True, False)), nut.value)
        gia_tri = nap.construct_object(nut_tran)
    return _Thay(gia_tri)


_NapCompose.add_constructor("!reset", _dung_reset)
_NapCompose.add_constructor("!override", _dung_override)


def _doc(duong: pathlib.Path) -> str:
    return duong.read_text(encoding="utf-8")


def _chuan_hoa_moi_truong(gia_tri: object) -> object:
    """``environment`` dạng danh sách (``A=1``) → mapping, để gộp theo khoá."""
    if isinstance(gia_tri, _Thay):
        return _Thay(_chuan_hoa_moi_truong(gia_tri.gia_tri))
    if isinstance(gia_tri, list):
        ra: dict = {}
        for muc in gia_tri:
            ten, dau_bang, v = str(muc).partition("=")
            ra[ten] = v if dau_bang else None
        return ra
    return gia_tri


def _doc_lop(duong: pathlib.Path) -> dict:
    """Một tệp compose THÔ — thẻ ``_Xoa`` / ``_Thay`` còn nguyên, chưa gộp với ai."""
    goc = yaml.load(_doc(duong), Loader=_NapCompose)  # noqa: S506 - SafeLoader con
    if goc is None:
        return {}
    assert isinstance(goc, dict), "%s không phải mapping YAML ở gốc" % duong.name
    cac_dv = goc.get("services")
    if isinstance(cac_dv, dict):
        for cau in cac_dv.values():
            if isinstance(cau, dict) and "environment" in cau:
                cau["environment"] = _chuan_hoa_moi_truong(cau["environment"])
    return goc


def _lam_sach(gia_tri: object) -> object:
    """Giải thẻ trong giá trị KHÔNG có lớp dưới để gộp (khoá mới của lớp)."""
    if isinstance(gia_tri, _Thay):
        return _lam_sach(gia_tri.gia_tri)
    if isinstance(gia_tri, dict):
        return {k: _lam_sach(v) for k, v in gia_tri.items() if not isinstance(v, _Xoa)}
    if isinstance(gia_tri, list):
        return [_lam_sach(v) for v in gia_tri if not isinstance(v, _Xoa)]
    return gia_tri


def _gop(nen: object, lop: object) -> object:
    """Gộp ``lop`` lên ``nen`` theo nghĩa Compose cho các khoá ta đọc.

    * hai mapping ⇒ gộp theo khoá, đệ quy;
    * ``!reset`` ⇒ khoá biến mất;
    * ``!override`` ⇒ thay hẳn, KHÔNG gộp;
    * còn lại (vô hướng, danh sách) ⇒ lớp trên thắng. Với ``command`` / ``entrypoint``
      đó đúng nghĩa Compose; với danh sách khác (``ports``, ``volumes``) Compose nối
      thêm — rút gọn này không ảnh hưởng khoá nào ca đọc.
    """
    if isinstance(lop, _Thay):
        return _lam_sach(lop.gia_tri)
    if isinstance(nen, dict) and isinstance(lop, dict):
        ra = dict(nen)
        for khoa, gia_tri in lop.items():
            if isinstance(gia_tri, _Xoa):
                ra.pop(khoa, None)
            elif khoa in ra:
                ra[khoa] = _gop(ra[khoa], gia_tri)
            else:
                ra[khoa] = _lam_sach(gia_tri)
        return ra
    return _lam_sach(lop)


def _chong_lop(*cac_duong: pathlib.Path) -> dict:
    """Bản Compose HIỆU LỰC khi nạp ``-f`` theo đúng thứ tự (lớp sau thắng lớp trước)."""
    ra: object = {}
    for duong in cac_duong:
        ra = _gop(ra, _doc_lop(duong))
    assert isinstance(ra, dict)
    return ra


def _compose(duong: pathlib.Path) -> dict:
    """Một tệp compose đứng một mình, thẻ đã được giải (dùng cho tệp gốc)."""
    return _chong_lop(duong)


def _dich_vu(chong: dict, ten: str) -> dict:
    return (chong.get("services") or {}).get(ten) or {}


# ---------------------------------------------------------------------------
# Liệt kê tệp compose BẰNG MÁY
# ---------------------------------------------------------------------------


def _la_compose(duong: pathlib.Path) -> bool:
    try:
        goc = yaml.load(_doc(duong), Loader=_NapCompose)  # noqa: S506
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        return False
    return isinstance(goc, dict) and isinstance(goc.get("services"), dict)


def _tep_van_hanh() -> list[pathlib.Path]:
    """Tài liệu / script vận hành có thể nhắc ``-f <compose>.yml``."""
    ra: list[pathlib.Path] = []
    cac_goc = [_GOC / t for t in _THU_MUC_VAN_HANH] + [_GOC / "CLAUDE.md"]
    for goc in cac_goc:
        if goc.is_file():
            ra.append(goc)
            continue
        for thu_muc, cac_con, cac_tep in os.walk(goc):
            cac_con[:] = [c for c in cac_con if c not in _THU_MUC_BO_QUA]
            for ten in cac_tep:
                if pathlib.Path(ten).suffix.lower() in _DUOI_VAN_HANH:
                    ra.append(pathlib.Path(thu_muc) / ten)
    return ra


@functools.lru_cache(maxsize=1)
def _cac_lop_compose() -> tuple[pathlib.Path, ...]:
    """MỌI tệp compose khác tệp gốc trong kho — tìm bằng máy, không liệt kê tay.

    Hai nguồn, hợp lại:
    1. THEO TÊN: ``docker-compose*.yml`` / ``compose*.yaml`` ở bất kỳ đâu (bỏ
       ``.git``, ``node_modules``, ``venv``…);
    2. THEO THAM CHIẾU: tệp ``.yml`` được tài liệu / script vận hành gọi bằng
       ``-f <đường dẫn>`` (vd. lớp ``tests-e2e/nginx-packaging/kn*.yml`` không mang
       tên compose) và đọc ra có khoá ``services``.

    Fail-closed hai chiều: gốc không giống kho (không thấy ``docker-compose.yml`` —
    vd. chạy trong ảnh dev, nơi ``parents[3]`` là ``/``) thì DỪNG, không đi quét cả
    hệ tệp; và mọi lớp trong ``DUONG_COMPOSE_LOP_KHAC`` mà bộ liệt kê làm rơi ⇒ ĐỎ.
    """
    assert DUONG_COMPOSE.is_file(), (
        "không thấy %s — gốc kho đọc ra là %s. Ca này cần cây kho đầy đủ (CI), không "
        "chạy được trong ảnh dev nơi tests/ được bind-mount riêng." % (DUONG_COMPOSE, _GOC)
    )
    goc_chuan = DUONG_COMPOSE.resolve()
    tim_thay: set[pathlib.Path] = set()
    for thu_muc, cac_con, cac_tep in os.walk(_GOC):
        cac_con[:] = [c for c in cac_con if c not in _THU_MUC_BO_QUA]
        for ten in cac_tep:
            if _RE_TEN_COMPOSE.fullmatch(ten):
                tim_thay.add((pathlib.Path(thu_muc) / ten).resolve())
    for tep in _tep_van_hanh():
        try:
            van_ban = _doc(tep)
        except (OSError, UnicodeDecodeError):
            continue
        for khop in _RE_THAM_CHIEU_F.finditer(van_ban):
            ung_vien = (_GOC / khop.group(1)).resolve()
            if ung_vien.is_file() and _la_compose(ung_vien):
                tim_thay.add(ung_vien)
    tim_thay.discard(goc_chuan)
    rot = [d.name for d in DUONG_COMPOSE_LOP_KHAC if d.resolve() not in tim_thay]
    assert not rot, (
        "bộ liệt kê tệp compose KHÔNG thấy %s dù chúng được biết là có — guard đang "
        "canh hụt. Thấy: %s" % (rot, sorted(d.name for d in tim_thay))
    )
    return tuple(sorted(tim_thay))


def _ten_tuong_doi(duong: pathlib.Path) -> str:
    try:
        return duong.relative_to(_GOC).as_posix()
    except ValueError:  # pragma: no cover
        return str(duong)


# ---------------------------------------------------------------------------
# Đọc trần / lệnh / môi trường của một service ĐÃ GỘP
# ---------------------------------------------------------------------------


def _tran_tho(dich_vu: dict):
    """Giá trị ``deploy.resources.limits.memory`` thô, hoặc ``None`` nếu không có."""
    deploy = dich_vu.get("deploy") or {}
    tai_nguyen = (deploy.get("resources") or {}) if isinstance(deploy, dict) else {}
    gioi_han = (tai_nguyen.get("limits") or {}) if isinstance(tai_nguyen, dict) else {}
    return gioi_han.get("memory") if isinstance(gioi_han, dict) else None


def _co_tran(dich_vu: dict) -> bool:
    return bool(_tran_tho(dich_vu))


def _tran_mib(dich_vu: dict, ten: str) -> int:
    """Trần bộ nhớ của service, đổi ra MiB. Fail-closed với mọi dạng lạ.

    Chỉ nhận ``<số>M`` / ``<số>G`` (đúng dạng đang dùng trong kho). Đo trên
    production: ``512M`` ⇒ ``HostConfig.Memory=536870912`` (= 512 × 1024²) và
    ``1G`` ⇒ ``docker stats`` ghi 1024 MiB ⇒ hệ nhị phân. Dạng khác (``mb``,
    ``gb``, chữ thường, số trần byte) ⇒ ĐỎ thay vì đoán đơn vị.
    """
    tho = _tran_tho(dich_vu)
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


def _chuoi_lenh(gia_tri: object) -> str:
    """``command`` / ``entrypoint`` (chuỗi hoặc danh sách) → một chuỗi."""
    if isinstance(gia_tri, list):
        return " ".join(str(p) for p in gia_tri)
    return str(gia_tri or "")


def _lenh(dich_vu: dict) -> str:
    return _chuoi_lenh(dich_vu.get("command"))


def _moi_truong(dich_vu: dict) -> dict:
    mt = dich_vu.get("environment") or {}
    if isinstance(mt, dict):
        return {str(k): v for k, v in mt.items()}
    return {str(m).split("=", 1)[0]: None for m in mt}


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
    dich_vu = _dich_vu(_compose(DUONG_COMPOSE), "celery-worker")
    tran = _tran_mib(dich_vu, "celery-worker")
    assert tran == TRAN_WORKER_MIB, (
        "trần bộ nhớ celery-worker = %d MiB, đã chốt %d MiB (R135). Đổi số này là "
        "đổi cả bất đẳng thức một-chính-cộng-các-con ở "
        "test_mot_chinh_va_cac_con_o_nguong_van_duoi_tran_worker — đo lại trước."
        % (tran, TRAN_WORKER_MIB)
    )


def _ten_the(gia_tri: object) -> str:
    return "!reset" if isinstance(gia_tri, _Xoa) else "!override"


def _lop_cham_tran_worker(lop: dict) -> list[str]:
    """Mọi cách MỘT lớp compose động tới giới hạn bộ nhớ của ``celery-worker``.

    Đọc THẺ, không chỉ giá trị: ``memory: !reset null`` KHÔNG có giá trị truthy nào
    để một phép "lớp này có khai trần không" bắt, nhưng nó XOÁ trần. Cũng bắt thẻ
    đặt cao hơn (``deploy: !override``, ``resources: !reset``, ``limits: !override``,
    cả service ``celery-worker: !override`` / ``!reset``) vì chúng làm mất trần dù
    không có dòng ``memory`` nào.
    """
    ra: list[str] = []
    cac_dv = lop.get("services")
    if isinstance(cac_dv, (_Xoa, _Thay)):
        return ["`services` bị gắn thẻ %s" % _ten_the(cac_dv)]
    if not isinstance(cac_dv, dict) or "celery-worker" not in cac_dv:
        return ra
    dv = cac_dv["celery-worker"]
    if isinstance(dv, (_Xoa, _Thay)):
        return ["cả service `celery-worker` bị gắn thẻ %s" % _ten_the(dv)]
    if not isinstance(dv, dict):
        return ra
    for khoa in _KHOA_BO_NHO_O_MUC_DICH_VU:
        if khoa in dv:
            ra.append("khai `%s`%s" % (khoa, " (thẻ %s)" % _ten_the(dv[khoa]) if isinstance(dv[khoa], (_Xoa, _Thay)) else ""))
    deploy = dv.get("deploy")
    if isinstance(deploy, (_Xoa, _Thay)):
        ra.append("`deploy` bị gắn thẻ %s" % _ten_the(deploy))
    elif isinstance(deploy, dict) and "resources" in deploy:
        tai_nguyen = deploy["resources"]
        if isinstance(tai_nguyen, (_Xoa, _Thay)):
            ra.append("`deploy.resources` bị gắn thẻ %s" % _ten_the(tai_nguyen))
        elif isinstance(tai_nguyen, dict) and "limits" in tai_nguyen:
            gioi_han = tai_nguyen["limits"]
            if isinstance(gioi_han, (_Xoa, _Thay)):
                ra.append("`deploy.resources.limits` bị gắn thẻ %s" % _ten_the(gioi_han))
            elif isinstance(gioi_han, dict) and "memory" in gioi_han:
                bo_nho = gioi_han["memory"]
                ra.append(
                    "khai `deploy.resources.limits.memory`%s"
                    % (" (thẻ %s)" % _ten_the(bo_nho) if isinstance(bo_nho, (_Xoa, _Thay)) else "")
                )
    return ra


def test_lop_compose_khac_khong_dat_lai_tran_worker() -> None:
    """Bất biến: trần worker chỉ khai ở ``docker-compose.yml`` (một nguồn chuẩn).

    ``-f docker-compose.rollback.yml`` (rollback) hay override / ci / smoke / e2e đặt
    chồng lên tệp gốc: một lớp tự khai trần cho ``celery-worker`` sẽ thay 768M
    bằng số khác mà không ai thấy ở tệp gốc — đúng kiểu lớp rollback quay về 512M.

    Đọc THẺ (xem ``_lop_cham_tran_worker``): một lớp XOÁ hay THAY đường trần bằng
    ``!reset`` / ``!override`` cũng là "đặt lại trần", dù không có giá trị nào để
    bắt. Bản đầu bỏ thẻ rồi kiểm truthy nên xanh với ``memory: !reset null``.
    """
    vi_pham: list[str] = []
    for duong in _cac_lop_compose():
        for ly_do in _lop_cham_tran_worker(_doc_lop(duong)):
            vi_pham.append("%s: %s" % (_ten_tuong_doi(duong), ly_do))
    assert not vi_pham, (
        "lớp compose khác đặt lại / xoá / thay giới hạn bộ nhớ của celery-worker (%s). "
        "Trần chỉ khai ở docker-compose.yml." % "; ".join(vi_pham)
    )


def test_tran_worker_hieu_luc_o_moi_chong_lop_production_la_768m() -> None:
    """Bất biến: sau khi GỘP lớp đúng nghĩa Compose, ở MỌI chồng lớp áp ở production,
    trần ``celery-worker`` vẫn đúng 768 MiB.

    Khác ``test_lop_compose_khac_khong_dat_lai_tran_worker`` (hỏi "lớp này có động
    tới đường trần không", đọc từng tệp): ca này hỏi cái Compose THỰC SỰ dựng — trần
    còn hay mất, còn đúng số không — ở đúng hai chồng lớp production chạy
    (``-f docker-compose.yml``; và rollback thêm ``-f docker-compose.rollback.yml``).
    Override dev / ci / smoke KHÔNG áp ở production nên không nằm ở đây.
    """
    vi_pham: list[str] = []
    for nhan, cac_duong in CHONG_LOP_PRODUCTION:
        dich_vu = _dich_vu(_chong_lop(*cac_duong), "celery-worker")
        tho = _tran_tho(dich_vu)
        if tho is None:
            vi_pham.append("[%s] KHÔNG còn trần bộ nhớ" % nhan)
            continue
        tran = _tran_mib(dich_vu, "celery-worker [%s]" % nhan)
        if tran != TRAN_WORKER_MIB:
            vi_pham.append("[%s] trần = %d MiB" % (nhan, tran))
    assert not vi_pham, (
        "trần HIỆU LỰC của celery-worker ở production không còn %d MiB: %s. Chồng lớp: %s."
        % (
            TRAN_WORKER_MIB,
            "; ".join(vi_pham),
            "; ".join("%s = %s" % (n, " + ".join(d.name for d in cd)) for n, cd in CHONG_LOP_PRODUCTION),
        )
    )


def test_tran_backend_hieu_luc_o_moi_chong_lop_production_la_2048m() -> None:
    """Bất biến: ở MỌI chồng lớp áp ở production, trần hiệu lực của ``backend`` là 2048 MiB.

    Deploy dựng lại container theo ``docker-compose.yml``: trần đặt tay trên máy chủ
    (``docker update``) mất ở lần deploy kế, nên con số phải nằm trong mã.
    """
    tran = {
        nhan: _tran_mib(_dich_vu(_chong_lop(*cac_duong), "backend"), "backend [%s]" % nhan)
        for nhan, cac_duong in CHONG_LOP_PRODUCTION
    }
    assert tran == {nhan: TRAN_BACKEND_MIB for nhan, _ in CHONG_LOP_PRODUCTION}, (
        "trần bộ nhớ của backend ở production khác %d MiB: %s" % (TRAN_BACKEND_MIB, tran)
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

    Tính trên TỪNG chồng lớp production (``CHONG_LOP_PRODUCTION``), dùng lệnh và trần
    HIỆU LỰC: một lớp rollback đổi ``--concurrency`` hay trần cũng làm vỡ bất đẳng
    thức, và bản đầu chỉ đọc tệp gốc nên không thấy.

    Cộng RSS từng tiến trình là cận trên của bộ nhớ thật (trang dùng chung giữa
    cha / con bị đếm nhiều lần) — cố ý thận trọng. Phần dư (768 MiB − 651,8 MiB)
    là chỗ cho một việc vọt giữa hai lần kiểm: Celery chỉ kiểm SAU khi việc xong.
    """
    nguong = _gia_tri_celery("worker_max_memory_per_child")
    for nhan, cac_duong in CHONG_LOP_PRODUCTION:
        dich_vu = _dich_vu(_chong_lop(*cac_duong), "celery-worker")
        khop = _RE_CONCURRENCY.findall(_lenh(dich_vu))
        assert len(khop) == 1, (
            "[%s] lệnh celery-worker phải có đúng một --concurrency=<số>, thấy %r."
            % (nhan, khop)
        )
        so_con = int(khop[0])
        tran_kib = _tran_mib(dich_vu, "celery-worker [%s]" % nhan) * 1024
        tong = RSS_TIEN_TRINH_CHINH_KIB + so_con * nguong
        assert tong < tran_kib, (
            "[%s] 1 tiến trình chính (%d KiB) + %d con × ngưỡng %d KiB = %d KiB ≥ trần "
            "container %d KiB (%d MiB) ⇒ con ở ngưỡng cũng đủ làm vỡ trần, hoặc ngưỡng "
            "sai đơn vị (Celery tính KiB)."
            % (nhan, RSS_TIEN_TRINH_CHINH_KIB, so_con, nguong, tong, tran_kib, tran_kib // 1024)
        )


def test_lenh_worker_khong_dung_co_cli_de_nguong_bo_nho() -> None:
    """Bất biến: nguồn chuẩn của ngưỡng thay con chỉ là ``celery_app.py``.

    Với Celery, đối số dòng lệnh thắng cấu hình (``app.either`` lấy giá trị truyền
    vào trước, rồi mới tới ``conf``). Một ``--max-memory-per-child=…`` thêm vào
    ``command`` / ``entrypoint``, hay biến môi trường cùng nghĩa khai trong compose
    (``CELERYD_MAX_MEMORY_PER_CHILD``, ``CELERY_WORKER_MAX_MEMORY_PER_CHILD``), sẽ
    đè lên giá trị đã khoá mà ca đọc ``celery_app.py`` vẫn xanh. Cùng lý do với
    ``--max-tasks-per-child``.

    Soi MỌI tệp compose trong kho (``_cac_lop_compose`` — liệt kê bằng máy) cộng tệp
    gốc, trên MỌI service, cả ``entrypoint`` lẫn GIÁ TRỊ biến môi trường. Bản đầu chỉ
    soi production + override ở ``celery-worker`` nên một cờ ở lớp rollback — lớp áp
    thật khi lùi — lọt.
    """
    for ten in TEN_BIEN_NGUONG_THU_HAI:
        assert _RE_CO_CLI_DE.search(ten), (
            "biểu thức nhận diện nguồn thứ hai không còn khớp %s — đã bị thu hẹp." % ten
        )
    vi_pham: list[str] = []
    for duong in (DUONG_COMPOSE, *_cac_lop_compose()):
        lop = _lam_sach(_doc_lop(duong))
        for ten, cau in (lop.get("services") or {}).items():
            if not isinstance(cau, dict):
                continue
            for truong in ("command", "entrypoint"):
                chuoi = _chuoi_lenh(cau.get(truong))
                if _RE_CO_CLI_DE.search(chuoi):
                    vi_pham.append("%s: %s.%s = %r" % (_ten_tuong_doi(duong), ten, truong, chuoi))
            for khoa, gia_tri in _moi_truong(cau).items():
                if _RE_CO_CLI_DE.search(khoa) or _RE_CO_CLI_DE.search(str(gia_tri or "")):
                    vi_pham.append("%s: %s.environment %s" % (_ten_tuong_doi(duong), ten, khoa))
    assert not vi_pham, (
        "ngưỡng thay con bị đặt ở NGUỒN THỨ HAI ngoài celery_app.py: %s."
        % "; ".join(vi_pham)
    )


# ---------------------------------------------------------------------------
# Tổng trần mọi service
# ---------------------------------------------------------------------------


def test_tong_tran_service_production_khong_vuot_6144_mib() -> None:
    """Bất biến: tổng trần bộ nhớ mọi service ở production ≤ 6144 MiB.

    Máy production có 7941 MiB RAM. Nâng trần một service (như lần này nâng worker
    512M → 768M) là lấy thêm từ cùng một ngân sách; không có phép cộng thì lần nâng
    thứ ba lặng lẽ vượt RAM thật và bị OOM-killer chọn nạn nhân (có thể là
    PostgreSQL). Đếm MỌI service có trần — kể cả ``nginx-candidate`` (chạy cạnh
    ``nginx`` lúc áp cấu hình) và ``nginx-bootstrap`` (lần cấp chứng thư đầu): thận
    trọng hơn thực tế vài trăm MiB, đổi lại không cần tranh luận service nào
    "thật sự chạy cùng nhau".

    Tính trên cả hai chồng lớp production (``CHONG_LOP_PRODUCTION``): lớp rollback
    nâng trần một service cũng ăn vào cùng ngân sách RAM. Service KHÔNG có trần không
    vào tổng — chúng bị ``test_moi_service_production_deu_co_tran_tru_ngoai_le_tuong_minh``
    canh riêng.
    """
    for nhan, cac_duong in CHONG_LOP_PRODUCTION:
        dich_vu = _chong_lop(*cac_duong)["services"]
        co_tran = {ten: cau for ten, cau in dich_vu.items() if _co_tran(cau or {})}
        thieu = sorted(SERVICE_LOI - set(co_tran))
        assert not thieu, (
            "[%s] không đọc được trần bộ nhớ của service lõi %s — tổng sẽ thấp giả."
            % (nhan, thieu)
        )
        tung_cai = {ten: _tran_mib(cau, ten) for ten, cau in co_tran.items()}
        tong = sum(tung_cai.values())
        assert tong <= TONG_TRAN_TOI_DA_MIB, (
            "[%s] tổng trần bộ nhớ các service = %d MiB > %d MiB (máy %d MiB RAM; chừa "
            "chỗ cho nhân, dockerd, certbot, bộ đệm tệp). Chi tiết: %s. Nâng thêm thì "
            "phải nâng RAM máy hoặc hạ trần chỗ khác."
            % (nhan, tong, TONG_TRAN_TOI_DA_MIB, RAM_MAY_MIB, dict(sorted(tung_cai.items())))
        )


def test_moi_service_production_deu_co_tran_tru_ngoai_le_tuong_minh() -> None:
    """Bất biến: mọi service ở production đều có trần bộ nhớ, trừ ngoại lệ tường minh.

    Phép cộng ở ``test_tong_tran_service_production_khong_vuot_6144_mib`` chỉ đếm
    service CÓ trần; một service mới quên khai ``deploy.resources.limits.memory``
    thì lặng lẽ ở ngoài tổng — và ngoài mọi ngân sách RAM (bản đầu bỏ qua mọi
    service không trần, không riêng ``certbot``). Ca này đòi: không trần ⇒ phải có
    tên trong ``SERVICE_KHONG_TRAN_CHO_PHEP`` kèm lý do. Ngược lại, mục ngoại lệ mà
    service đã biến mất hoặc đã có trần ⇒ cũng ĐỎ (danh sách không được thừa).

    Chỉ xét hai chồng lớp production. Lớp smoke thêm ``smoke-runner`` không trần —
    đó là công cụ test, không chạy ở production.
    """
    vi_pham: list[str] = []
    for nhan, cac_duong in CHONG_LOP_PRODUCTION:
        dich_vu = _chong_lop(*cac_duong).get("services") or {}
        khong_tran = sorted(
            ten
            for ten, cau in dich_vu.items()
            if not _co_tran(cau or {}) and ten not in SERVICE_KHONG_TRAN_CHO_PHEP
        )
        if khong_tran:
            vi_pham.append("[%s] service KHÔNG khai trần và không có trong ngoại lệ: %s" % (nhan, khong_tran))
    goc = _compose(DUONG_COMPOSE).get("services") or {}
    for ten in sorted(SERVICE_KHONG_TRAN_CHO_PHEP):
        if ten not in goc:
            vi_pham.append("ngoại lệ %r THỪA — service không còn trong docker-compose.yml" % ten)
        elif _co_tran(goc[ten] or {}):
            vi_pham.append("ngoại lệ %r THỪA — service đã có trần, bỏ khỏi SERVICE_KHONG_TRAN_CHO_PHEP" % ten)
    assert not vi_pham, (
        "service production không giới hạn bộ nhớ ngoài danh sách ngoại lệ: %s. Khai "
        "deploy.resources.limits.memory (và cộng vào ngân sách tổng 6144 MiB), hoặc thêm "
        "vào SERVICE_KHONG_TRAN_CHO_PHEP KÈM LÝ DO sau khi được owner chốt."
        % "; ".join(vi_pham)
    )
