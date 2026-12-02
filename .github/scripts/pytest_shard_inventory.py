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
from typing import Dict, List, Optional, Sequence, Tuple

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
        chi_tiet = "; ".join(loi[:10])
        if len(loi) > 10:
            chi_tiet += "; ... va %d loi nua" % (len(loi) - 10)
        raise LoiTrongSo("%d muc hong: %s" % (len(loi), chi_tiet))

    return {tep: float(v) for tep, v in giay.items()}, dict(nguon)


def doc_trong_so(duong_dan: str) -> Tuple[Dict[str, float], Dict[str, object]]:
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
    return kiem_trong_so(doc)


def _chi_phi_tep(
    tep: str, so_test: int, trong_so: Optional[Dict[str, float]] = None
) -> float:
    """Chi phí (giây) của một tệp.

    Tệp CÓ trong bảng trọng số đo ⇒ dùng đúng số đo. Tệp vắng (hoặc không có
    bảng) ⇒ rơi về hệ số thư mục × số test — đúng hiện trạng trước nợ 50.
    """
    if trong_so is not None and tep in trong_so:
        return trong_so[tep]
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
    """
    if so_lat < 1:
        raise ValueError("so_lat phai >= 1")

    theo_tep = dem_theo_tep(node_ids)

    if not theo_tep:
        raise ValueError("khong thu duoc node id nao — kiem ke rong")

    xep_hang: List[Tuple[float, str]] = sorted(
        ((_chi_phi_tep(tep, n, trong_so), tep) for tep, n in theo_tep.items()),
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


def lenh_plan(args: argparse.Namespace) -> int:
    node_ids = doc_node_ids(args.collected)
    theo_tep = dem_theo_tep(node_ids)

    trong_so: Optional[Dict[str, float]] = None
    duong_ts = getattr(args, "weights", None)
    if duong_ts is not None:
        # Có yêu cầu bảng trọng số mà bảng không dùng được ⇒ DỪNG. Rơi về hệ số
        # thư mục ở đây là đúng kiểu xanh giả: nightly lặng lẽ quay về bộ chia
        # đã làm lát 6 chạm trần.
        try:
            trong_so, nguon = doc_trong_so(duong_ts)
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

    lat = chia_lat(node_ids, args.shards, trong_so)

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
        uoc = sum(_chi_phi_tep(t, theo_tep[t], trong_so) for t in tep_list)
        print("  %s: %d tep, uoc %d s" % (muc["name"], so_tep, round(uoc)))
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
    làm tròn LÊN giây nguyên, tối thiểu 1 s. Từ chối (thoát ≠ 0) thay vì ghi
    một bảng thiếu: thiếu junit, XML hỏng, testcase không ra ``tests/…py``,
    thời gian âm / NaN / thiếu.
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
                so_ca += 1
                phan_tu.clear()
        except (LoiTrongSo, ET.ParseError, OSError) as loi:
            print("LOI: %s: %s" % (duong, loi), file=sys.stderr)
            return 1
    if not tong_ms:
        print("LOI: cac tep junit khong co testcase nao", file=sys.stderr)
        return 1

    # Làm tròn LÊN theo số nguyên: -(-ms // 1000) = ceil(ms / 1000). Tối thiểu 1 s
    # vì bảng cấm trọng số 0 (tệp toàn ca skip có tổng 0,000 s).
    giay = {tep: max(1, -(-ms // 1000)) for tep, ms in sorted(tong_ms.items())}
    doc = {
        "nguon": {"run": args.run, "sha": args.sha, "ngay": args.ngay},
        "giay": giay,
    }
    try:
        kiem_trong_so(doc)
        _ghi_nguyen_tu(args.out, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        # Đo lại thứ vừa ghi (không tin "ghi xong" = "đúng"): đọc ngược bằng
        # CHÍNH bộ nạp của ``plan`` và so từng tệp.
        giay_doc_lai, nguon_doc_lai = doc_trong_so(args.out)
    except (LoiTrongSo, OSError) as loi:
        print("LOI: khong ghi duoc bang trong so %s: %s" % (args.out, loi), file=sys.stderr)
        return 1
    if giay_doc_lai != {t: float(v) for t, v in giay.items()} or nguon_doc_lai != doc["nguon"]:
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
