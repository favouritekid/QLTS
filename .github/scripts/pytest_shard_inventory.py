#!/usr/bin/env python3
"""Chia bộ pytest backend thành N lát, và CHỨNG MINH các lát phủ hết + không trùng.

Vì sao tệp này tồn tại
======================

``Nightly Backend Pytest`` chạy toàn bộ 8.652 test trong MỘT job tuần tự. Đo
được trên run ``32287527969`` (19-08-2026): 18:29:53 → 19:58:22, tức **88,5
phút cho 9%** của bộ test. Ngoại suy: **~5–6 giờ** một lượt. Trần
``timeout-minutes: 90`` cắt job giữa chừng, nên GitHub ghi ``cancelled``.

Đây không phải sự cố mới. **88/88 lượt gần nhất đều KHÔNG thành công**
(87 ``cancelled`` + 1 ``failure``), lượt cũ nhất còn thấy được là 24-05-2026 —
đúng ngày workflow ra đời. Nó **chưa từng chạy xong lần nào**, nên suốt ba
tháng nó không phải lưới an toàn mà chỉ là một ô xanh không ai đọc.

Vì sao không giải bằng cách tăng timeout hay xdist
--------------------------------------------------

* **Tăng timeout** không đổi gì: một lượt 6 giờ vẫn là 6 giờ, và ai đọc kết quả
  vào sáng hôm sau thì đọc kết quả của mã hôm kia.
* **xdist dùng chung một DB** thì các worker giẫm lên nhau: bộ này DROP/CREATE
  schema ``qlts_test`` trong fixture ``setup_test_database``, và nhiều lát đụng
  cùng bảng. Chia theo job — mỗi job một cặp Postgres+Redis RIÊNG do GitHub
  dựng — mới là cô lập thật.

Bất biến mà tệp này canh
========================

Chia lát bằng danh sách viết tay là đúng cái bẫy đã có sẵn trong kho: một tệp
test không có tên trong tier nào thì **không shard nào chạy nó**, mà required
check **vẫn xanh**. Nên ở đây:

1. Danh sách lát được **SINH RA** từ chính ``pytest --collect-only``, không ai
   gõ tay.
2. Sau khi các lát chạy xong, ``verify`` đối chiếu **hợp của các lát** với
   **bản kiểm kê gốc**: thiếu một node id ⇒ ĐỎ; một node id nằm ở hai lát ⇒ ĐỎ.

Điểm 2 là phần không được bỏ. Không có nó, điểm 1 vẫn có thể lặng lẽ đánh rơi
một tệp (lỗi glob, tệp mới thêm sau lúc kiểm kê, một lát chết lúc collect) và
tổng thể vẫn xanh.

Trọng số ĐO theo từng tệp (nợ 50, 02-12-2026)
=============================================

Hệ số theo THƯ MỤC (bảng ``CHI_PHI_THU_MUC`` bên dưới) sai rất nặng ở mức TỆP:
đo trên lượt nightly xanh 29-11 (run ``46324485615``), ``tests/unit/
test_deploy_dong_cua_ghi.py`` thật sự tốn 1588 s nhưng bị ước 136 s (sai
−1452 s), ``tests/security/test_session_revocation.py`` thật 1420 s ước 432 s.
Bộ chia cân "con số sai" nên lát số 6 cần ~77 phút, chạm trần 75 phút
(28-11 và 01-12 đều bị huỷ ở đó).

Cách sửa: ``plan --weights <json>`` dùng **giây ĐO theo từng tệp** từ tệp
``.github/scripts/pytest_shard_weights.json`` (commit trong kho). Tệp vắng
trong bảng ⇒ rơi về hệ số thư mục (đúng hiện trạng, không tệ hơn). Bảng được
dựng lại từ junit-xml mà nightly vốn đã nộp bằng lệnh ``weights`` — để lần sau
nạp lại không cần ai nhớ.

Fail-closed: một bảng HỎNG (JSON sai, thiếu ``giay``, giá trị âm / 0 / NaN /
vô cực / chuỗi / bool, đường dẫn không phải ``tests/…py``, khoá trùng, hoặc
không khớp tệp nào của kiểm kê) làm ``plan`` thoát ≠ 0. TUYỆT ĐỐI không rơi
im lặng về hệ số thư mục: bảng hỏng mà vẫn xanh thì nightly lặng lẽ quay lại
đúng cái bộ chia đã làm lát 6 chết.

Chống "bảng cũ" (nợ 50 lần 2, 03-12-2026)
=========================================

Bảng trọng số CŨ DẦN, và nó đã cũ ngay lần dùng đầu: lượt nightly ``46896727471``
(02-12) dùng bảng dựng từ lượt 29-11 mà lát 4 chạm trần 75,3 phút — sau 29-11 gói
B thêm ~1.436 dòng vào ``tests/security/test_az_phan_quyen.py`` (53 → 146 ca; bảng
ghi 649 s, thật ≥ 1.174 s khi chưa xong). Số giây ĐO chỉ đúng cho số ca LÚC ĐO,
nên bảng ghi thêm **số ca lúc đo** của từng tệp (khoá ``ca``), và ``plan``:

* tệp tăng số ca ⇒ chi phí = ``max(giây_đo, giây_đo × số_ca_hiện_tại / số_ca_lúc_đo)``.
  Tỉ lệ thuận là phép ước thô nhưng cùng chiều với sự thật (thêm ca ⇒ thêm giờ);
  tệp GIẢM số ca không bị hạ dưới số đo (ước thấp mới làm lát chạm trần);
* tệp tăng > ``NGUONG_TANG_CA_PHAN_TRAM`` % số ca ⇒ in ``CANH BAO`` (nêu tên tệp)
  để ai đó nạp lại bảng. Chỉ cảnh báo, KHÔNG làm ``plan`` đỏ vì bảng cũ — nightly
  phải chạy được kể cả khi chưa ai kịp nạp lại;
* số ca HỎNG / THIẾU (không có khoá ``ca``, thiếu / thừa tệp so với ``giay``,
  không phải số nguyên 1..``_CA_TOI_DA``) ⇒ ``plan`` thoát ≠ 0 như một giá trị
  giây hỏng. Một bảng lặng lẽ mất số ca là bảng lặng lẽ mất khả năng co giãn.

Cảnh báo bảng cũ, chiều còn lại (nợ CI trần 75 phút, 16-12-2026)
-----------------------------------------------------------------

Hai tín hiệu nữa, cùng luật "chỉ cảnh báo, KHÔNG đổi mã thoát" (bảng cũ không được
làm nightly đỏ — quyết định nợ 50 lần 2):

* tệp có ≥ ``NGUONG_TEP_VANG_SO_CA`` ca trong KIỂM KÊ mà VẮNG trong bảng ⇒ ``CANH
  BAO`` nêu tên tệp. Tệp vắng không bị bỏ sót (vẫn nằm đúng một lát) nhưng bị ước
  bằng hệ số thư mục, mà hệ số ấy từng sai tới 1.500 s ở một tệp (lượt 16-12:
  ``test_zalo_z1_khong_lo_bi_mat.py`` ước 1.564 s, thật 22 s; ``test_menu_dong_bo_quyen_api``
  ước 1.320 s, thật 1.492 s). Trước đây chỉ có MỘT dòng đếm thông tin;
* bảng sinh ra (``nguon.ngay``) cách hôm nay quá ``NGUONG_BANG_CU_NGAY`` ngày ⇒ ``CANH
  BAO``. Không có ``nguon.ngay`` hợp lệ thì KHÔNG cảnh báo theo ngày (không đoán).

Dựng bảng: một thư mục = MỘT lượt (nợ CI trần 75 phút, Codex 17-12-2026)
------------------------------------------------------------------------

``weights`` cộng giây theo tệp từ MỌI ``.xml`` trong thư mục. Đặt hai lượt (hoặc một lượt hai lần)
vào cùng thư mục thì giây và số ca bị CỘNG ĐÔI mà công cụ vẫn thoát 0, không báo gì — bảng sai gấp
đôi nhưng hợp lệ về cấu trúc. Nên: một ca ``(classname, name)`` xuất hiện hơn một lần trong tập junit
⇒ thoát ≠ 0, in SỐ ca trùng + vài ví dụ, KHÔNG ghi bảng (ghi đè bảng cũ bằng bảng gấp đôi là thứ
phải chặn; bảng cũ còn nguyên). Một lượt thật không lặp cặp này — đo trên lượt 49751674700:
18.481 ca, 0 cặp trùng — nên luật không làm đỏ lượt dựng bảng thật.

Khoá phụ ``uoc`` (tuỳ chọn): tệp ``-> mô tả`` cho những dòng KHÔNG đo trực tiếp
(thí dụ lát bị huỷ không nộp junit nên số giây được ước từ lượt trước × tỉ lệ số
ca). Chỉ để người đọc biết dòng nào là ước; ``plan`` không đổi hành vi theo nó.

Lệnh
====

    plan    --collected <tệp> --shards N --out <tệp json> [--weights <tệp json>]
    weights --junit-dir <thư mục> --out <tệp json> --run <id> --sha <sha> --ngay <YYYY-MM-DD>
    verify  --collected <tệp> --shard-dir <thư mục>
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

# Tệp tăng quá ngần này % số ca so với lúc đo bảng ⇒ ``plan`` in CANH BAO.
NGUONG_TANG_CA_PHAN_TRAM = 25
# Tệp có >= ngần này ca trong kiểm kê mà VẮNG trong bảng trọng số ⇒ ``plan`` in CANH BAO.
# Ngưỡng KỸ THUẬT, chọn từ kiểm kê lượt 16-12-2026 (751 tệp, junit cùng lượt): với tệp
# DƯỚI 10 ca, chênh lớn nhất giữa giây thật và ước theo hệ số thư mục chỉ là +91 s
# (``test_gd1b_cheo_pham_vi_xem_truoc.py``, 8 ca) ≈ 3,3 % tải một lát của 14 lát (~2.730 s);
# nâng lên 20 ca thì chênh bị bỏ sót lên +288 s (~10 %). Dưới 10 thì cảnh báo ồn hơn vô ích.
NGUONG_TEP_VANG_SO_CA = 10
# Bảng sinh ra cách hôm nay quá ngần này NGÀY (``nguon.ngay``) ⇒ ``plan`` in CANH BAO. Chỉ là
# tín hiệu thô (không biết tệp nào đổi): bảng nạp 02-12 sau 14 ngày đã thiếu 19 tệp và lệch 26
# tệp tăng ca. Hai cảnh báo theo TỆP ở trên mới là tín hiệu chính.
NGUONG_BANG_CU_NGAY = 14
# ``weights`` từ chối khi một ca ``(classname, name)`` xuất hiện hơn một lần trong tập junit; in tối đa ngần
# này ví dụ (chỉ TÊN ca — không in nội dung lỗi / stdout, log Actions của kho công khai ai cũng đọc).
_SO_VI_DU_CA_TRUNG = 5
# Trần của "số ca lúc đo" một tệp. Cả kho ~16 nghìn ca; một số lớn hơn nhiều là
# dữ liệu hỏng (và số nguyên khổng lồ làm phép chia ra ``OverflowError``).
_CA_TOI_DA = 1_000_000

# Hệ số chi phí theo thư mục — đơn vị là "giây trên mỗi test", ước lượng từ đo
# thật: 88,5 phút cho ~800 test trong ``tests/api/`` = 6,6 s/test. Các nhóm còn
# lại suy theo độ nặng của fixture (api/integration dựng cả stack HTTP + DB;
# unit gần như thuần Python).
#
# ⚠️ Đây là số ƯỚC LƯỢNG, không phải số đo cho từng thư mục. Nó chỉ dùng để
# CÂN các lát cho đều; nó **không** ảnh hưởng tới tính đúng đắn — dù cân lệch
# thì mọi test vẫn chạy, chỉ là một lát lâu hơn.
#
# Từ nợ 50 bảng này chỉ còn là DỰ PHÒNG cho tệp mà bảng trọng số đo
# (``pytest_shard_weights.json``) chưa biết — tệp mới thêm sau lần nạp bảng.
# Cùng đơn vị (giây) với bảng đo nên hai nguồn trộn được trong một lần chia.
_CHI_PHI_MAC_DINH = 1.0
CHI_PHI_THU_MUC: Dict[str, float] = {
    "tests/api": 6.6,
    "tests/integration": 6.6,
    "tests/security": 3.0,
    "tests/services": 2.5,
    "tests/repositories": 2.0,
    "tests/middleware": 1.0,
    "tests/tasks": 1.0,
    "tests/utils": 1.0,
    "tests/unit": 0.6,
}


def _chuan_hoa(duong_dan: str) -> str:
    """Đưa mọi đường dẫn về dạng dấu gạch chéo xuôi.

    Runner là Linux nhưng người phát triển chạy Windows; một ``\\`` lọt vào so
    sánh chuỗi sẽ làm ``verify`` đỏ vì lý do chẳng liên quan gì tới độ phủ.
    """
    return duong_dan.replace("\\", "/").strip()


def doc_node_ids(duong_dan: str) -> List[str]:
    """Đọc danh sách node id từ đầu ra ``pytest --collect-only -q``.

    Chỉ nhận dòng có ``::`` — đầu ra của pytest còn kèm dòng tổng kết
    ("123 tests collected in 4.5s"), dòng cảnh báo, và dòng trắng. Lọc theo
    ``::`` là tiêu chí ổn định nhất mà không phải bám vào định dạng bản in.
    """
    ket_qua: List[str] = []
    with open(duong_dan, "r", encoding="utf-8", errors="replace") as fh:
        for dong in fh:
            dong = _chuan_hoa(dong)
            if "::" in dong and dong.startswith("tests/"):
                ket_qua.append(dong)
    return ket_qua


def _tep_cua(node_id: str) -> str:
    return node_id.split("::", 1)[0]


# ---------------------------------------------------------------------------
# Bảng trọng số ĐO theo tệp
# ---------------------------------------------------------------------------


class LoiTrongSo(ValueError):
    """Bảng trọng số hỏng — ``plan`` phải DỪNG, không được rơi về hệ số thư mục."""


def _cam_hang_so_json(ten: str) -> None:
    # ``json`` mặc định nhận ``NaN`` / ``Infinity`` dù chuẩn JSON không có — một
    # trọng số NaN làm ``sorted`` so sánh sai và LPT chia bậy mà không báo lỗi.
    raise LoiTrongSo("JSON chua hang so khong hop le %s (NaN/Infinity bi cam)" % ten)


def _gop_cap_khong_trung(cap: Sequence[Tuple[str, object]]) -> Dict[str, object]:
    # ``json`` mặc định lấy giá trị CUỐI khi trùng khoá: hai dòng cho cùng một
    # tệp thì một dòng bị bỏ lặng lẽ.
    ket_qua: Dict[str, object] = {}
    for khoa, gia_tri in cap:
        if khoa in ket_qua:
            raise LoiTrongSo("khoa JSON bi trung: %r" % khoa)
        ket_qua[khoa] = gia_tri
    return ket_qua


def _la_so_giay_hop_le(gia_tri: object) -> bool:
    """Số thực HỮU HẠN, > 0. ``bool`` là lớp con của ``int`` nên loại riêng."""
    if isinstance(gia_tri, bool) or not isinstance(gia_tri, (int, float)):
        return False
    try:
        so = float(gia_tri)
    except OverflowError:  # số nguyên quá lớn để đổi sang float
        return False
    return math.isfinite(so) and so > 0


def kiem_trong_so(doc: object) -> Tuple[Dict[str, float], Dict[str, object]]:
    """Kiểm bảng trọng số đã parse; trả ``(giay, nguon)`` hoặc ném ``LoiTrongSo``.

    Đây là MỘT bộ kiểm duy nhất: ``plan`` dùng nó khi nạp, ``weights`` dùng nó
    trước khi ghi, và test kiểm tệp THẬT trong kho bằng đúng nó.
    """
    if not isinstance(doc, dict):
        raise LoiTrongSo("goc JSON phai la object {\"nguon\": ..., \"giay\": ...}")
    if "giay" not in doc:
        raise LoiTrongSo("thieu khoa 'giay'")
    giay = doc["giay"]
    if not isinstance(giay, dict):
        raise LoiTrongSo("'giay' phai la object {tep: so giay}")
    if not giay:
        raise LoiTrongSo("'giay' rong — bang khong co trong so nao")
    nguon = doc.get("nguon", {})
    if not isinstance(nguon, dict):
        raise LoiTrongSo("'nguon' phai la object")

    loi: List[str] = []
    for tep, gia_tri in giay.items():
        if _chuan_hoa(tep) != tep:
            loi.append("%r: khoa chua chuan hoa (dau gach nguoc / khoang trang)" % tep)
        elif not (tep.startswith("tests/") and tep.endswith(".py")):
            loi.append("%r: duong dan phai bat dau 'tests/' va ket thuc '.py'" % tep)
        if not _la_so_giay_hop_le(gia_tri):
            loi.append("%r: gia tri %r khong phai so giay huu han > 0" % (tep, gia_tri))
    if loi:
        raise LoiTrongSo(_gom_loi(loi))

    return {tep: float(v) for tep, v in giay.items()}, dict(nguon)


def _la_so_ca_hop_le(gia_tri: object) -> bool:
    """Số NGUYÊN 1..``_CA_TOI_DA``. ``bool`` là lớp con của ``int`` nên loại riêng;
    ``3.0`` (số thực) cũng bị loại — số ca đếm được là số nguyên."""
    return (
        isinstance(gia_tri, int)
        and not isinstance(gia_tri, bool)
        and 1 <= gia_tri <= _CA_TOI_DA
    )


def _gom_loi(loi: List[str]) -> str:
    chi_tiet = "; ".join(loi[:10])
    if len(loi) > 10:
        chi_tiet += "; ... va %d loi nua" % (len(loi) - 10)
    return "%d muc hong: %s" % (len(loi), chi_tiet)


def kiem_so_ca(doc: Dict[str, object], giay: Dict[str, float]) -> Dict[str, int]:
    """Kiểm khoá ``ca`` (số ca LÚC ĐO từng tệp); trả ``{tệp: số ca}`` hoặc ném ``LoiTrongSo``.

    Bắt buộc, cùng tập khoá với ``giay``: thiếu số ca của một tệp nghĩa là tệp ấy
    mất khả năng co giãn mà không ai hay.
    """
    if "ca" not in doc:
        raise LoiTrongSo("thieu khoa 'ca' (so ca luc do tung tep) — nap lai bang bang lenh 'weights'")
    so_ca = doc["ca"]
    if not isinstance(so_ca, dict):
        raise LoiTrongSo("'ca' phai la object {tep: so ca luc do}")

    loi: List[str] = []
    for tep in sorted(set(giay) - set(so_ca)):
        loi.append("%r: co trong 'giay' nhung thieu trong 'ca'" % tep)
    for tep in sorted(set(so_ca) - set(giay)):
        loi.append("%r: co trong 'ca' nhung khong co trong 'giay'" % tep)
    for tep, gia_tri in so_ca.items():
        if tep in giay and not _la_so_ca_hop_le(gia_tri):
            loi.append(
                "%r: so ca %r khong phai so nguyen 1..%d" % (tep, gia_tri, _CA_TOI_DA)
            )
    if loi:
        raise LoiTrongSo("'ca' hong, " + _gom_loi(loi))
    return dict(so_ca)


def kiem_uoc(doc: Dict[str, object], giay: Dict[str, float]) -> Dict[str, str]:
    """Kiểm khoá phụ ``uoc`` (tuỳ chọn): ``{tệp: mô tả}``, tệp phải có trong ``giay``."""
    if "uoc" not in doc:
        return {}
    uoc = doc["uoc"]
    if not isinstance(uoc, dict):
        raise LoiTrongSo("'uoc' phai la object {tep: mo ta}")
    loi: List[str] = []
    for tep, mo_ta in uoc.items():
        if tep not in giay:
            loi.append("%r: dong uoc cua tep khong co trong 'giay'" % tep)
        elif not isinstance(mo_ta, str) or not mo_ta.strip():
            loi.append("%r: mo ta %r phai la chuoi khong rong" % (tep, mo_ta))
    if loi:
        raise LoiTrongSo("'uoc' hong, " + _gom_loi(loi))
    return dict(uoc)


class BangTrongSo(NamedTuple):
    """Bảng trọng số đã qua kiểm: giây đo, nguồn, số ca lúc đo, dòng ước."""

    giay: Dict[str, float]
    nguon: Dict[str, object]
    so_ca: Dict[str, int]
    uoc: Dict[str, str]


def kiem_bang(doc: object) -> BangTrongSo:
    """MỘT bộ kiểm cho cả bảng: ``giay`` + ``nguon`` (``kiem_trong_so``), ``ca``, ``uoc``."""
    giay, nguon = kiem_trong_so(doc)
    assert isinstance(doc, dict)  # kiem_trong_so đã chặn gốc không phải object
    return BangTrongSo(giay, nguon, kiem_so_ca(doc, giay), kiem_uoc(doc, giay))


def doc_bang_trong_so(duong_dan: str) -> BangTrongSo:
    """Đọc + kiểm tệp trọng số. Mọi lỗi (kể cả không mở được) là ``LoiTrongSo``."""
    try:
        with open(duong_dan, "r", encoding="utf-8") as fh:
            doc = json.load(
                fh,
                object_pairs_hook=_gop_cap_khong_trung,
                parse_constant=_cam_hang_so_json,
            )
    except LoiTrongSo:
        raise
    except (OSError, ValueError, RecursionError) as loi:
        raise LoiTrongSo("khong doc duoc %s: %s" % (duong_dan, loi)) from loi
    return kiem_bang(doc)


def doc_trong_so(duong_dan: str) -> Tuple[Dict[str, float], Dict[str, object]]:
    """``(giay, nguon)`` của tệp trọng số — qua CÙNG bộ kiểm với ``doc_bang_trong_so``
    (kể cả khoá ``ca``), chỉ cắt bớt phần trả về."""
    bang = doc_bang_trong_so(duong_dan)
    return bang.giay, bang.nguon


def _chi_phi_tep(
    tep: str,
    so_test: int,
    trong_so: Optional[Dict[str, float]] = None,
    so_ca_luc_do: Optional[Dict[str, int]] = None,
) -> float:
    """Chi phí (giây) của một tệp.

    Tệp CÓ trong bảng trọng số đo ⇒ dùng số đo; nếu bảng biết số ca LÚC ĐO và tệp
    nay nhiều ca hơn thì co giãn tỉ lệ thuận ``giây × ca_nay / ca_lúc_đo``. Số ca
    GIẢM không hạ chi phí dưới số đo (``max``): ước thấp là cách làm lát chạm trần.
    Tệp vắng (hoặc không có bảng) ⇒ rơi về hệ số thư mục × số test — đúng hiện
    trạng trước nợ 50.
    """
    if trong_so is not None and tep in trong_so:
        giay_do = trong_so[tep]
        luc_do = so_ca_luc_do.get(tep) if so_ca_luc_do is not None else None
        if luc_do:
            return max(giay_do, giay_do * so_test / luc_do)
        return giay_do
    for tien_to, he_so in CHI_PHI_THU_MUC.items():
        if tep.startswith(tien_to + "/"):
            return so_test * he_so
    return so_test * _CHI_PHI_MAC_DINH


def dem_theo_tep(node_ids: Sequence[str]) -> Dict[str, int]:
    """Số node id của từng tệp."""
    theo_tep: Dict[str, int] = defaultdict(int)
    for nid in node_ids:
        theo_tep[_tep_cua(nid)] += 1
    return dict(theo_tep)


def chia_lat(
    node_ids: Sequence[str],
    so_lat: int,
    trong_so: Optional[Dict[str, float]] = None,
    so_ca_luc_do: Optional[Dict[str, int]] = None,
) -> List[List[str]]:
    """Chia theo TỆP (không theo node id) bằng LPT greedy.

    Chia theo tệp chứ không theo từng test: nhiều tệp có fixture phạm vi module
    và dữ liệu dùng chung, cắt đôi một tệp là tự chuốc lấy lỗi phụ thuộc thứ tự
    mà chỉ hiện ra ở một lát.

    LPT (longest processing time first): xếp tệp nặng nhất trước, mỗi tệp rơi
    vào lát đang NHẸ NHẤT. Tất định hoàn toàn — sắp xếp có khoá phụ là đường
    dẫn, nên cùng đầu vào luôn cho cùng kết quả, kể cả khi hai tệp bằng điểm.

    ``trong_so`` (giây đo theo tệp, đã qua ``kiem_trong_so``) chỉ ĐỔI chi phí
    của tệp có tên trong bảng; tập tệp được chia luôn lấy từ KIỂM KÊ, nên một
    tệp vắng trong bảng vẫn có mặt đúng một lần ở đúng một lát.

    ``so_ca_luc_do`` (số ca lúc đo từng tệp) cho phép co giãn chi phí của tệp đã
    tăng số ca kể từ lúc đo — xem ``_chi_phi_tep``. Không truyền ⇒ không co giãn.
    """
    if so_lat < 1:
        raise ValueError("so_lat phai >= 1")

    theo_tep = dem_theo_tep(node_ids)

    if not theo_tep:
        raise ValueError("khong thu duoc node id nao — kiem ke rong")

    xep_hang: List[Tuple[float, str]] = sorted(
        ((_chi_phi_tep(tep, n, trong_so, so_ca_luc_do), tep) for tep, n in theo_tep.items()),
        key=lambda x: (-x[0], x[1]),
    )

    lat: List[List[str]] = [[] for _ in range(so_lat)]
    tai: List[float] = [0.0] * so_lat
    for chi_phi, tep in xep_hang:
        # Khoá phụ ``i`` để hai lát cùng tải luôn chọn lát chỉ số nhỏ hơn —
        # nếu không, thứ tự phụ thuộc cách cài đặt ``min`` và kết quả hết tất định.
        i = min(range(so_lat), key=lambda k: (tai[k], k))
        lat[i].append(tep)
        tai[i] += chi_phi

    return [sorted(x) for x in lat]


def tep_tang_so_ca(
    theo_tep: Dict[str, int],
    trong_so: Dict[str, float],
    so_ca_luc_do: Dict[str, int],
) -> List[Tuple[str, int, int, float]]:
    """Tệp có trong bảng mà nay NHIỀU CA HƠN lúc đo: ``(tệp, ca_lúc_đo, ca_nay, giây_thêm)``.

    Sắp theo giây thêm GIẢM dần (khoá phụ là tên tệp) — tệp làm lệch lát nhiều nhất
    đứng đầu danh sách cảnh báo.
    """
    ket_qua: List[Tuple[str, int, int, float]] = []
    for tep, hien_tai in theo_tep.items():
        luc_do = so_ca_luc_do.get(tep)
        if tep in trong_so and luc_do and hien_tai > luc_do:
            them = _chi_phi_tep(tep, hien_tai, trong_so, so_ca_luc_do) - trong_so[tep]
            ket_qua.append((tep, luc_do, hien_tai, them))
    ket_qua.sort(key=lambda x: (-x[3], x[0]))
    return ket_qua


def tep_vang_trong_bang(
    theo_tep: Dict[str, int],
    trong_so: Dict[str, float],
    nguong: int = NGUONG_TEP_VANG_SO_CA,
) -> List[Tuple[str, int]]:
    """Tệp CÓ trong kiểm kê, có ≥ ``nguong`` ca, mà VẮNG trong bảng: ``(tệp, số ca)``.

    Chiều ngược của ``tep_tang_so_ca``: tệp vắng bị ước bằng hệ số thư mục — sai nặng
    được ở mức tệp. Sắp theo số ca GIẢM dần (khoá phụ là tên tệp) để tệp lớn nhất đứng đầu.
    """
    ket_qua = [
        (tep, so_ca)
        for tep, so_ca in theo_tep.items()
        if tep not in trong_so and so_ca >= nguong
    ]
    ket_qua.sort(key=lambda x: (-x[1], x[0]))
    return ket_qua


def _hom_nay() -> datetime.date:
    """Ngày hôm nay — tách thành hàm để test đặt ngày cố định (không phụ thuộc đồng hồ)."""
    return datetime.date.today()


def tuoi_bang_ngay(nguon: Dict[str, object], hom_nay: datetime.date) -> Optional[int]:
    """Số ngày từ ``nguon.ngay`` của bảng đến ``hom_nay``; ``None`` nếu bảng không ghi ngày
    hợp lệ (không đoán: thiếu ngày thì không cảnh báo theo ngày). Ngày ở TƯƠNG LAI ra số âm."""
    ngay = nguon.get("ngay")
    if not isinstance(ngay, str) or not _RE_NGAY.match(ngay):
        return None
    try:
        return (hom_nay - datetime.date.fromisoformat(ngay)).days
    except ValueError:
        return None


def lenh_plan(args: argparse.Namespace) -> int:
    node_ids = doc_node_ids(args.collected)
    theo_tep = dem_theo_tep(node_ids)

    trong_so: Optional[Dict[str, float]] = None
    so_ca_luc_do: Optional[Dict[str, int]] = None
    duong_ts = getattr(args, "weights", None)
    if duong_ts is not None:
        # Có yêu cầu bảng trọng số mà bảng không dùng được ⇒ DỪNG. Rơi về hệ số
        # thư mục ở đây là đúng kiểu xanh giả: nightly lặng lẽ quay về bộ chia
        # đã làm lát 6 chạm trần.
        try:
            trong_so, nguon, so_ca_luc_do, uoc = doc_bang_trong_so(duong_ts)
        except LoiTrongSo as loi:
            print("LOI: bang trong so %s khong dung duoc: %s" % (duong_ts, loi), file=sys.stderr)
            return 1

        co_so_do = set(theo_tep) & set(trong_so)
        if theo_tep and not co_so_do:
            print(
                "LOI: bang trong so %s khong khop TEP NAO cua kiem ke (%d tep) — "
                "sai tien to duong dan hoac bang da cu hoan toan, nap lai bang bang "
                "lenh 'weights'" % (duong_ts, len(theo_tep)),
                file=sys.stderr,
            )
            return 1
        vang = sorted(set(trong_so) - set(theo_tep))
        if vang:
            # Bảng cũ dần (tệp bị xoá / đổi tên) — không phải lỗi, nhưng phải LỘ RA.
            print(
                "CANH BAO: %d tep trong bang trong so khong con trong kiem ke "
                "(bang dang cu dan): %s%s"
                % (len(vang), ", ".join(vang[:5]), " ..." if len(vang) > 5 else ""),
                file=sys.stderr,
            )
        print(
            "trong so: %d/%d tep co so do, %d tep roi ve he so thu muc "
            "(nguon: run %s, sha %s, ngay %s)"
            % (
                len(co_so_do),
                len(theo_tep),
                len(theo_tep) - len(co_so_do),
                nguon.get("run", "?"),
                str(nguon.get("sha", "?"))[:8],
                nguon.get("ngay", "?"),
            )
        )
        if uoc:
            print(
                "trong so: %d dong cua bang la UOC (khong do truc tiep), xem khoa 'uoc'"
                % len(uoc)
            )

        # Bảng cũ ở chiều ngược lại: tệp NHIỀU CA HƠN lúc đo. Chi phí đã được co
        # giãn (``_chi_phi_tep``); quá ngưỡng thì CANH BAO để ai đó nạp lại bảng.
        # Chỉ cảnh báo — bảng cũ KHÔNG làm nightly đỏ.
        tang = tep_tang_so_ca(theo_tep, trong_so, so_ca_luc_do)
        if tang:
            print(
                "co gian theo so ca: %d tep tang so ca so voi luc do bang, them ~%d s vao uoc tinh"
                % (len(tang), round(sum(x[3] for x in tang)))
            )
        qua_nguong = [
            x for x in tang if x[2] * 100 > x[1] * (100 + NGUONG_TANG_CA_PHAN_TRAM)
        ]
        if qua_nguong:
            print(
                "CANH BAO: %d tep tang > %d%% so ca so voi luc do bang (bang dang cu; "
                "chi phi da duoc co gian theo so ca, nhung hay nap lai bang bang lenh "
                "'weights'): %s%s"
                % (
                    len(qua_nguong),
                    NGUONG_TANG_CA_PHAN_TRAM,
                    ", ".join("%s (%d -> %d ca)" % (t, a, b) for t, a, b, _ in qua_nguong[:5]),
                    " ..." if len(qua_nguong) > 5 else "",
                ),
                file=sys.stderr,
            )

        # Chiều ngược: tệp NẶNG (nhiều ca) mà VẮNG trong bảng — đang bị ước bằng hệ số thư
        # mục. Chỉ cảnh báo (mã thoát KHÔNG đổi): bảng cũ không được làm nightly đỏ.
        vang_ca = tep_vang_trong_bang(theo_tep, trong_so)
        if vang_ca:
            print(
                "CANH BAO: %d tep co >= %d ca trong kiem ke ma VANG trong bang trong so "
                "(dang bi uoc bang he so thu muc; bang dang cu, hay nap lai bang bang lenh "
                "'weights'): %s%s"
                % (
                    len(vang_ca),
                    NGUONG_TEP_VANG_SO_CA,
                    ", ".join("%s (%d ca)" % (t, n) for t, n in vang_ca[:5]),
                    " ..." if len(vang_ca) > 5 else "",
                ),
                file=sys.stderr,
            )
        tuoi = tuoi_bang_ngay(nguon, _hom_nay())
        if tuoi is not None and tuoi > NGUONG_BANG_CU_NGAY:
            print(
                "CANH BAO: bang trong so do ngay %s, da %d ngay (> %d ngay) — bang dang cu, "
                "hay nap lai bang bang lenh 'weights'"
                % (nguon.get("ngay"), tuoi, NGUONG_BANG_CU_NGAY),
                file=sys.stderr,
            )

    lat = chia_lat(node_ids, args.shards, trong_so, so_ca_luc_do)

    rong = [i for i, x in enumerate(lat) if not x]
    if rong:
        # Nhiều lát hơn số tệp: một lát rỗng chạy ``pytest`` không đối số ⇒ quét
        # cả kho ⇒ TRÙNG với mọi lát khác. Dừng ngay, đừng để verify bắt sau.
        print(
            "LOI: lat rong o chi so %s — giam --shards xuong <= so tep (%d)"
            % (rong, len({_tep_cua(n) for n in node_ids})),
            file=sys.stderr,
        )
        return 1

    ma_tran = [
        {"index": i + 1, "name": "shard-%02d" % (i + 1), "tests": " ".join(tep_list)}
        for i, tep_list in enumerate(lat)
    ]

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(ma_tran, fh, ensure_ascii=False)

    tong_tep = sum(len(x) for x in lat)
    print("kiem ke: %d node id, %d tep" % (len(node_ids), tong_tep))
    for muc, tep_list in zip(ma_tran, lat):
        so_tep = len(muc["tests"].split())
        uoc_lat = sum(_chi_phi_tep(t, theo_tep[t], trong_so, so_ca_luc_do) for t in tep_list)
        print("  %s: %d tep, uoc %d s" % (muc["name"], so_tep, round(uoc_lat)))
    return 0


_RE_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_RE_NGAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def tep_tu_classname(classname: str) -> str:
    """``tests.api.test_x.TestY.TestZ`` → ``tests/api/test_x.py``.

    Junit-xml của pytest không ghi đường dẫn tệp, chỉ ghi ``classname`` = đường
    dẫn module chấm-phân-cách + các lớp lồng. Phần module kết thúc ở thành phần
    ĐẦU TIÊN viết hoa chữ đầu — đúng với cấu hình của kho (``pytest.ini``:
    ``python_classes = Test*``; thư mục và tệp test đều chữ thường). Đã đối
    chiếu 730/730 tệp của lượt 29-11 với bản kiểm kê cùng lượt. Ra ngoài dạng
    ``tests/…py`` thì ``lenh_weights`` từ chối chứ không đoán tiếp.
    """
    phan_module: List[str] = []
    for phan in classname.split("."):
        if phan[:1].isupper():
            break
        phan_module.append(phan)
    return _chuan_hoa("/".join(phan_module) + ".py")


def _ms_cua(thoi_gian: Optional[str]) -> int:
    """Giây (chuỗi thập phân) → mili-giây NGUYÊN. Cộng số nguyên để tổng không
    lệch do dấu phẩy động (0,1+1,1+0,35+0,45 = 2,0000000000000004 trong float,
    làm tròn lên ra 3 s thay vì 2 s)."""
    if thoi_gian is None:
        raise LoiTrongSo("testcase thieu thuoc tinh time")
    try:
        so = Decimal(thoi_gian.strip())
    except InvalidOperation as loi:
        raise LoiTrongSo("time khong phai so: %r" % thoi_gian) from loi
    if not so.is_finite() or so < 0:
        raise LoiTrongSo("time phai la so huu han >= 0: %r" % thoi_gian)
    return int((so * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def _ghi_nguyen_tu(duong_dan: str, noi_dung: str) -> None:
    """Ghi tệp TẠM rồi ``os.replace`` — không bao giờ mở ``'w'`` đúng tệp đích.
    LF cố định (``newline="\\n"``) để Windows không đổi thành CRLF."""
    tam = duong_dan + ".tmp"
    try:
        with open(tam, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(noi_dung)
        os.replace(tam, duong_dan)
    finally:
        if os.path.exists(tam):
            os.remove(tam)


def lenh_weights(args: argparse.Namespace) -> int:
    """Dựng ``pytest_shard_weights.json`` từ các tệp junit-xml của một lượt nightly.

    Mỗi tệp: tổng ``time`` của mọi ``testcase`` (cộng theo mili-giây NGUYÊN),
    làm tròn LÊN giây nguyên, tối thiểu 1 s; kèm SỐ ``testcase`` (``ca``) lúc đo.
    Từ chối (thoát ≠ 0) thay vì ghi
    một bảng thiếu: thiếu junit, XML hỏng, testcase không ra ``tests/…py``,
    thời gian âm / NaN / thiếu. Cũng từ chối (và KHÔNG ghi gì) khi một ca
    ``(classname, name)`` xuất hiện hơn một lần trong cả tập junit — dấu hiệu hai lượt
    (hoặc một lượt hai lần) nằm chung thư mục, giây và số ca sẽ bị cộng đôi.
    """
    if not _RE_SHA.match(args.sha):
        print("LOI: --sha phai la 7-40 ky tu hex thuong: %r" % args.sha, file=sys.stderr)
        return 1
    try:
        if not _RE_NGAY.match(args.ngay):
            raise ValueError("sai dang")
        datetime.date.fromisoformat(args.ngay)
    except ValueError:
        print("LOI: --ngay phai la ngay hop le dang YYYY-MM-DD: %r" % args.ngay, file=sys.stderr)
        return 1
    if args.run < 1:
        print("LOI: --run phai la so nguyen > 0: %r" % args.run, file=sys.stderr)
        return 1
    if not os.path.isdir(args.junit_dir):
        print("LOI: khong thay thu muc junit %s" % args.junit_dir, file=sys.stderr)
        return 1

    tep_xml: List[str] = []
    for goc, thu_muc_con, tep_trong in os.walk(args.junit_dir):
        thu_muc_con.sort()
        tep_xml.extend(os.path.join(goc, t) for t in sorted(tep_trong) if t.endswith(".xml"))
    if not tep_xml:
        print("LOI: khong co tep .xml nao trong %s" % args.junit_dir, file=sys.stderr)
        return 1

    tong_ms: Dict[str, int] = defaultdict(int)
    ca_theo_tep: Dict[str, int] = defaultdict(int)
    # Số lần mỗi ca ``(classname, name)`` xuất hiện trong CẢ tập junit (qua mọi tệp).
    so_lan_ca: Dict[Tuple[str, str], int] = defaultdict(int)
    so_ca = 0
    for duong in tep_xml:
        try:
            for _, phan_tu in ET.iterparse(duong, events=("end",)):
                if phan_tu.tag != "testcase":
                    continue
                classname = phan_tu.get("classname")
                if not classname:
                    raise LoiTrongSo("testcase thieu classname")
                tep = tep_tu_classname(classname)
                if not (tep.startswith("tests/") and tep.endswith(".py")):
                    raise LoiTrongSo(
                        "classname %r khong ra duong dan tests/...py (ra %r)" % (classname, tep)
                    )
                tong_ms[tep] += _ms_cua(phan_tu.get("time"))
                ca_theo_tep[tep] += 1
                so_lan_ca[(classname, phan_tu.get("name") or "")] += 1
                so_ca += 1
                phan_tu.clear()
        except (LoiTrongSo, ET.ParseError, OSError) as loi:
            print("LOI: %s: %s" % (duong, loi), file=sys.stderr)
            return 1
    if not tong_ms:
        print("LOI: cac tep junit khong co testcase nao", file=sys.stderr)
        return 1
    # Kiểm trùng PHẢI chạy sau khi đã đọc HẾT mọi tệp (đếm được tổng số ca trùng, cả khi hai bản
    # nằm ở hai tệp khác nhau) và TRƯỚC khi ghi bất cứ thứ gì: bảng gấp đôi mà ghi đè bảng cũ là
    # đúng thứ phải chặn. Chỉ in TÊN ca — không in nội dung lỗi / stdout của ca.
    ca_trung = sorted(ca for ca, so_lan in so_lan_ca.items() if so_lan > 1)
    if ca_trung:
        print(
            "LOI: %d ca (classname, name) xuat hien nhieu hon mot lan trong cac tep junit "
            "(thua %d ban ghi): mot thu muc phai chua DUNG MOT luot nightly; KHONG ghi bang %s"
            % (len(ca_trung), sum(so_lan_ca[ca] - 1 for ca in ca_trung), args.out),
            file=sys.stderr,
        )
        for classname, ten in ca_trung[:_SO_VI_DU_CA_TRUNG]:
            print("   - %s :: %s  (%d lan)" % (classname, ten, so_lan_ca[(classname, ten)]), file=sys.stderr)
        if len(ca_trung) > _SO_VI_DU_CA_TRUNG:
            print("   ... va %d ca nua" % (len(ca_trung) - _SO_VI_DU_CA_TRUNG), file=sys.stderr)
        return 1

    # Làm tròn LÊN theo số nguyên: -(-ms // 1000) = ceil(ms / 1000). Tối thiểu 1 s
    # vì bảng cấm trọng số 0 (tệp toàn ca skip có tổng 0,000 s).
    giay = {tep: max(1, -(-ms // 1000)) for tep, ms in sorted(tong_ms.items())}
    # Số ca LÚC ĐO đi kèm giây: số ``testcase`` của từng tệp trong các junit (mỗi
    # node id một ``testcase``, kể cả ca skip) — ``plan`` dùng nó để co giãn khi
    # tệp tăng ca và để cảnh báo bảng cũ.
    ca = {tep: ca_theo_tep[tep] for tep in sorted(ca_theo_tep)}
    doc = {
        "nguon": {"run": args.run, "sha": args.sha, "ngay": args.ngay},
        "giay": giay,
        "ca": ca,
    }
    try:
        kiem_bang(doc)
        _ghi_nguyen_tu(args.out, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        # Đo lại thứ vừa ghi (không tin "ghi xong" = "đúng"): đọc ngược bằng
        # CHÍNH bộ nạp của ``plan`` và so từng tệp.
        doc_lai = doc_bang_trong_so(args.out)
    except (LoiTrongSo, OSError) as loi:
        print("LOI: khong ghi duoc bang trong so %s: %s" % (args.out, loi), file=sys.stderr)
        return 1
    if (
        doc_lai.giay != {t: float(v) for t, v in giay.items()}
        or doc_lai.nguon != doc["nguon"]
        or doc_lai.so_ca != ca
    ):
        print("LOI: doc lai %s khac thu vua ghi" % args.out, file=sys.stderr)
        return 1

    print(
        "weights: %d tep, %d ca tu %d tep junit, tong %d s -> %s"
        % (len(giay), so_ca, len(tep_xml), sum(giay.values()), args.out)
    )
    return 0


def lenh_verify(args: argparse.Namespace) -> int:
    """Đối chiếu hợp của các lát với bản kiểm kê gốc.

    Trả 0 chỉ khi: hợp == kiểm kê, và không node id nào xuất hiện ở hai lát.
    """
    goc = set(doc_node_ids(args.collected))
    if not goc:
        print("LOI: ban kiem ke goc RONG", file=sys.stderr)
        return 1

    tep_lat = sorted(
        os.path.join(args.shard_dir, t)
        for t in os.listdir(args.shard_dir)
        if t.endswith(".txt")
    )
    if not tep_lat:
        print("LOI: khong thay tep ket qua lat nao trong %s" % args.shard_dir, file=sys.stderr)
        return 1

    thay_o: Dict[str, List[str]] = defaultdict(list)
    for duong in tep_lat:
        ten = os.path.basename(duong)
        for nid in doc_node_ids(duong):
            thay_o[nid].append(ten)

    hop = set(thay_o)
    thieu = sorted(goc - hop)
    thua = sorted(hop - goc)
    trung = sorted(n for n, v in thay_o.items() if len(v) > 1)

    print("kiem ke goc : %d node id" % len(goc))
    print("hop cac lat : %d node id (tu %d lat)" % (len(hop), len(tep_lat)))

    loi = 0
    if thieu:
        loi += 1
        print("\nLOI: %d node id KHONG lat nao chay:" % len(thieu), file=sys.stderr)
        for n in thieu[:25]:
            print("   - %s" % n, file=sys.stderr)
        if len(thieu) > 25:
            print("   ... va %d node id nua" % (len(thieu) - 25), file=sys.stderr)
    if trung:
        loi += 1
        print("\nLOI: %d node id chay o NHIEU lat:" % len(trung), file=sys.stderr)
        for n in trung[:25]:
            print("   - %s  (%s)" % (n, ", ".join(thay_o[n])), file=sys.stderr)
    if thua:
        # Không phải lỗi chí mạng nhưng luôn đáng ngờ: lát thu được thứ không
        # có trong kiểm kê nghĩa là hai lần collect cho kết quả khác nhau.
        loi += 1
        print("\nLOI: %d node id co o lat nhung KHONG co trong kiem ke goc:" % len(thua), file=sys.stderr)
        for n in thua[:25]:
            print("   - %s" % n, file=sys.stderr)

    if loi:
        return 1
    print("\nDAT: cac lat phu HET kiem ke va KHONG trung nhau.")
    return 0


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="lenh", required=True)

    p_plan = sub.add_parser("plan", help="sinh ma tran lat tu ban kiem ke")
    p_plan.add_argument("--collected", required=True)
    p_plan.add_argument("--shards", type=int, required=True)
    p_plan.add_argument("--out", required=True)
    p_plan.add_argument(
        "--weights",
        default=None,
        help="bang trong so DO theo tep (pytest_shard_weights.json); "
        "hong => thoat != 0, KHONG roi im lang ve he so thu muc",
    )
    p_plan.set_defaults(func=lenh_plan)

    p_w = sub.add_parser("weights", help="dung bang trong so tu junit-xml cua mot luot nightly")
    p_w.add_argument("--junit-dir", required=True)
    p_w.add_argument("--out", required=True)
    p_w.add_argument("--run", type=int, required=True, help="id run nguon (Actions)")
    p_w.add_argument("--sha", required=True, help="sha commit cua run nguon")
    p_w.add_argument("--ngay", required=True, help="ngay run nguon, YYYY-MM-DD")
    p_w.set_defaults(func=lenh_weights)

    p_ver = sub.add_parser("verify", help="doi chieu do phu + khong trung")
    p_ver.add_argument("--collected", required=True)
    p_ver.add_argument("--shard-dir", required=True)
    p_ver.set_defaults(func=lenh_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
