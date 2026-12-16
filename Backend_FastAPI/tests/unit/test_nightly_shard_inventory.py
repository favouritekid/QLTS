"""Canh bộ chia lát của ``Nightly Backend Pytest``.

Thứ đang được canh **không phải** là cách chia lát cho đều — chia lệch thì chỉ
chậm, không sai. Thứ được canh là **cổng độ phủ**: nếu một test biến mất khỏi
mọi lát, hoặc chạy ở hai lát, thì ``verify`` phải ĐỎ.

Vì sao cần một bộ test cho một script CI: chính cổng độ phủ là thứ duy nhất
đứng giữa "8.652 test đều được chạy" và "một tệp lặng lẽ rơi ra ngoài mà
required check vẫn xanh". Một cổng canh không ai canh lại thì chẳng canh gì.

Hai ca kiểm ngược ở đây là hai ca chủ hệ thống nêu đích danh:
``test_bo_mot_node_id_thi_do`` và ``test_mot_lat_chet_hoan_toan_thi_do``.

Nợ 50 (02-12-2026): bộ chia nay dùng trọng số ĐO theo từng tệp
(``.github/scripts/pytest_shard_weights.json``). Ở các lớp ``TestTrongSo*`` và
``TestLenhWeights`` cuối tệp, thứ được canh là: bảng thật sự được DÙNG (không
chỉ được nạp), bảng hỏng làm ``plan`` ĐỎ chứ không rơi im lặng về hệ số thư mục,
tệp vắng trong bảng không bị đánh rơi, và nightly nạp đúng bảng ấy.

Nợ 50 lần 2 (03-12-2026): bảng ghi thêm SỐ CA lúc đo (khoá ``ca``) để chống "bảng
cũ" — lượt 02-12 chết ở lát 4 vì ``test_az_phan_quyen.py`` tăng 53 → 146 ca sau
lúc đo mà bảng không hay. Lớp ``TestCoGianTheoSoCa`` canh: tệp tăng ca ⇒ chi phí
co giãn tỉ lệ thuận (giảm ca thì KHÔNG hạ dưới số đo), tăng quá 25 % thì CANH BAO
(chỉ cảnh báo, không đỏ), số ca hỏng / thiếu thì ``plan`` ĐỎ như giá trị giây hỏng.

Nợ CI trần 75 phút (16-12-2026): nightly 12 → 14 lát (``TestSoLatMacDinh``: ghim ``SO_LAT_MAC_DINH`` bằng đọc cấu trúc YAML
và khoá ``default`` của ô ``shards`` bằng nó), và hai cảnh báo bảng cũ MỚI — tệp nặng VẮNG trong bảng
(``TestCanhBaoTepNangVangTrongBang``) và bảng quá 14 ngày (``TestCanhBaoBangCuTheoNgay``) — cùng luật "chỉ cảnh báo, không đỏ".

Codex 17-12-2026 (K4/E11): ``weights`` từ chối ca ``(classname, name)`` trùng (hai lượt cùng thư mục bị cộng đôi mà thoát 0) —
hai ca cuối ``TestLenhWeights``; ``_ghi_junit`` cho mỗi ca một ``name`` riêng như junit thật.
"""

import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit


# Script nằm ở ``.github/scripts/`` — ngoài cây gói ``app``, nên nạp bằng đường
# dẫn thay vì ``import``. Nạp theo đường dẫn tương đối tính từ CHÍNH tệp này,
# không từ thư mục làm việc: pytest có thể được gọi từ nhiều chỗ.
_SCRIPT = (
    Path(__file__).resolve().parents[3] / ".github" / "scripts" / "pytest_shard_inventory.py"
)


@pytest.fixture(scope="module")
def inv():
    if not _SCRIPT.exists():
        pytest.fail(
            "Khong tim thay %s — bo chia lat cua nightly da bi di chuyen hoac xoa. "
            "Neu that su bo di, xoa luon te.p test nay; de nguyen mot test skip "
            "im lang la cach cong do phu bien mat ma khong ai biet." % _SCRIPT
        )
    spec = importlib.util.spec_from_file_location("pytest_shard_inventory", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pytest_shard_inventory"] = module
    spec.loader.exec_module(module)
    return module


# Bản kiểm kê giả: cố ý trải trên nhiều thư mục có hệ số chi phí khác nhau, để
# nhánh cân tải thật sự được đi qua chứ không phải một đường thẳng.
KIEM_KE = [
    "tests/api/test_a.py::TestX::test_one",
    "tests/api/test_a.py::TestX::test_two",
    "tests/api/test_b.py::test_three",
    "tests/unit/test_c.py::test_four",
    "tests/unit/test_c.py::test_five",
    "tests/unit/test_c.py::test_six",
    "tests/services/test_d.py::TestY::test_seven",
    "tests/integration/test_e.py::test_eight",
]


def _ghi(duong: Path, node_ids):
    duong.write_text("\n".join(node_ids) + "\n", encoding="utf-8")


def _dung_thu_muc_lat(inv, tmp_path: Path, so_lat: int, kiem_ke=None):
    """Dựng đủ bộ: tệp kiểm kê + thư mục chứa kết quả từng lát."""
    kiem_ke = list(kiem_ke if kiem_ke is not None else KIEM_KE)
    tep_kk = tmp_path / "collected.txt"
    _ghi(tep_kk, kiem_ke)

    lat = inv.chia_lat(kiem_ke, so_lat)

    thu_muc = tmp_path / "shards"
    thu_muc.mkdir()
    theo_tep = {}
    for nid in kiem_ke:
        theo_tep.setdefault(nid.split("::", 1)[0], []).append(nid)

    for i, tep_list in enumerate(lat, start=1):
        cua_lat = []
        for tep in tep_list:
            cua_lat.extend(theo_tep[tep])
        _ghi(thu_muc / ("shard-%02d.txt" % i), cua_lat)

    return tep_kk, thu_muc


class TestChiaLat:
    def test_phu_het_va_khong_trung(self, inv):
        lat = inv.chia_lat(KIEM_KE, 3)
        phang = [t for x in lat for t in x]
        assert sorted(phang) == sorted(set(phang)), "mot tep roi vao hai lat"
        assert set(phang) == {n.split("::", 1)[0] for n in KIEM_KE}

    def test_tat_dinh(self, inv):
        """Cùng đầu vào phải cho cùng kết quả.

        Không tất định thì kiểm kê và các lát có thể lệch nhau giữa hai lần
        collect, và cổng độ phủ đỏ vì lý do chẳng liên quan tới độ phủ.
        """
        assert inv.chia_lat(KIEM_KE, 3) == inv.chia_lat(KIEM_KE, 3)
        assert inv.chia_lat(KIEM_KE, 3) == inv.chia_lat(list(reversed(KIEM_KE)), 3)

    def test_khong_cat_doi_mot_tep(self, inv):
        """Mọi node id của cùng một tệp phải nằm trong CÙNG một lát.

        Nhiều tệp có fixture phạm vi module và dữ liệu dùng chung; cắt đôi là
        tự chuốc lấy lỗi phụ thuộc thứ tự chỉ hiện ở một lát.
        """
        lat = inv.chia_lat(KIEM_KE, 4)
        o_lat = {}
        for i, tep_list in enumerate(lat):
            for tep in tep_list:
                assert tep not in o_lat
                o_lat[tep] = i
        assert o_lat["tests/api/test_a.py"] == o_lat["tests/api/test_a.py"]

    def test_nhieu_lat_hon_so_tep_thi_bao_loi(self, inv, tmp_path):
        """Lát rỗng chạy ``pytest`` không đối số ⇒ quét CẢ KHO ⇒ trùng với mọi
        lát khác. Phải chặn ở bước ``plan``, đừng để phát hiện sau cả đêm."""
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, KIEM_KE)
        args = _args(inv, "plan", collected=str(tep_kk), shards=99,
                     out=str(tmp_path / "m.json"))
        assert inv.lenh_plan(args) == 1


def _args(inv, lenh, **kw):
    import argparse

    ns = argparse.Namespace(lenh=lenh)
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


class TestPlan:
    def test_sinh_ma_tran_dung_dinh_dang(self, inv, tmp_path):
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, KIEM_KE)
        ra = tmp_path / "matrix.json"

        rc = inv.lenh_plan(_args(inv, "plan", collected=str(tep_kk), shards=3, out=str(ra)))
        assert rc == 0

        ma_tran = json.loads(ra.read_text(encoding="utf-8"))
        assert len(ma_tran) == 3
        for muc in ma_tran:
            assert muc["tests"].strip(), "lat rong lot qua"
            assert set(muc) == {"index", "name", "tests"}


class TestVerify:
    def test_day_du_thi_dat(self, inv, tmp_path):
        tep_kk, thu_muc = _dung_thu_muc_lat(inv, tmp_path, 3)
        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 0

    def test_bo_mot_node_id_thi_do(self, inv, tmp_path):
        """KIỂM NGƯỢC 1 — bỏ ĐÚNG MỘT node id khỏi một lát thì cổng phải ĐỎ.

        Đây là biến thể tinh vi nhất: không xoá tệp, không đổi tên, chỉ thiếu
        một dòng. Nếu cổng chỉ so SỐ LƯỢNG tệp lát hay chỉ kiểm "lát nào cũng
        có nội dung" thì ca này lọt.
        """
        tep_kk, thu_muc = _dung_thu_muc_lat(inv, tmp_path, 3)

        # Tìm một lát có >= 2 node id rồi bỏ dòng cuối của nó.
        for duong in sorted(thu_muc.iterdir()):
            dong = duong.read_text(encoding="utf-8").strip().split("\n")
            if len(dong) >= 2:
                duong.write_text("\n".join(dong[:-1]) + "\n", encoding="utf-8")
                bi_bo = dong[-1]
                break
        else:
            pytest.fail("khong dung duoc lat co >= 2 node id")

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1, "cong do phu KHONG bat duoc node id bi bo: %s" % bi_bo

    def test_mot_lat_chet_hoan_toan_thi_do(self, inv, tmp_path):
        """KIỂM NGƯỢC 2 — một lát không nộp gì (bị huỷ / chết lúc collect)."""
        tep_kk, thu_muc = _dung_thu_muc_lat(inv, tmp_path, 3)
        sorted(thu_muc.iterdir())[0].unlink()

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1

    def test_mot_node_id_o_hai_lat_thi_do(self, inv, tmp_path):
        """Trùng lặp cũng phải đỏ: nó nghĩa là phép chia đã hỏng, và số liệu
        'đã chạy hết' được đắp lên bằng công chạy hai lần."""
        tep_kk, thu_muc = _dung_thu_muc_lat(inv, tmp_path, 3)
        cac_lat = sorted(thu_muc.iterdir())
        dong_dau = cac_lat[0].read_text(encoding="utf-8").strip().split("\n")[0]
        with cac_lat[1].open("a", encoding="utf-8") as fh:
            fh.write(dong_dau + "\n")

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1

    def test_lat_co_node_id_ngoai_kiem_ke_thi_do(self, inv, tmp_path):
        """Hai lần collect cho kết quả khác nhau cũng là hỏng — im lặng chấp
        nhận nghĩa là kiểm kê không còn là nguồn chuẩn."""
        tep_kk, thu_muc = _dung_thu_muc_lat(inv, tmp_path, 3)
        with sorted(thu_muc.iterdir())[0].open("a", encoding="utf-8") as fh:
            fh.write("tests/unit/test_ma.py::test_khong_co_trong_kiem_ke\n")

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1

    def test_khong_co_tep_lat_nao_thi_do(self, inv, tmp_path):
        """Thư mục lát rỗng: mọi lát đều chết, hoặc artifact tải hụt. Không
        được coi là 'không có gì sai'."""
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, KIEM_KE)
        thu_muc = tmp_path / "shards"
        thu_muc.mkdir()

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1

    def test_kiem_ke_rong_thi_do(self, inv, tmp_path):
        """Kiểm kê rỗng mà so với lát rỗng thì 'khớp' — đúng kiểu xanh giả."""
        tep_kk = tmp_path / "collected.txt"
        tep_kk.write_text("", encoding="utf-8")
        thu_muc = tmp_path / "shards"
        thu_muc.mkdir()
        _ghi(thu_muc / "shard-01.txt", [])

        rc = inv.lenh_verify(
            _args(inv, "verify", collected=str(tep_kk), shard_dir=str(thu_muc))
        )
        assert rc == 1


class TestDocNodeIds:
    def test_bo_qua_dong_khong_phai_node_id(self, inv, tmp_path):
        """Đầu ra ``--collect-only -q`` còn kèm dòng tổng kết và cảnh báo."""
        tep = tmp_path / "raw.txt"
        tep.write_text(
            "tests/api/test_a.py::test_one\n"
            "\n"
            "8652 tests collected in 42.13s\n"
            "warning: something\n"
            "tests/unit/test_b.py::test_two\n",
            encoding="utf-8",
        )
        assert inv.doc_node_ids(str(tep)) == [
            "tests/api/test_a.py::test_one",
            "tests/unit/test_b.py::test_two",
        ]

    def test_chuan_hoa_dau_gach_cheo(self, inv, tmp_path):
        """Người phát triển chạy Windows; một ``\\`` lọt vào so sánh chuỗi làm
        cổng đỏ vì lý do chẳng liên quan gì tới độ phủ."""
        tep = tmp_path / "raw.txt"
        tep.write_text("tests\\api\\test_a.py::test_one\n", encoding="utf-8")
        assert inv.doc_node_ids(str(tep)) == ["tests/api/test_a.py::test_one"]


# ===========================================================================
# Nợ 50 — bộ chia dùng trọng số ĐO theo từng tệp
# ===========================================================================

_GOC_REPO = Path(__file__).resolve().parents[3]
_TEP_TRONG_SO = _GOC_REPO / ".github" / "scripts" / "pytest_shard_weights.json"
_TEP_TRONG_SO_TUONG_DOI = ".github/scripts/pytest_shard_weights.json"
_WORKFLOW_NIGHTLY = _GOC_REPO / ".github" / "workflows" / "nightly-backend-pytest.yml"


def _tep(node_id: str) -> str:
    return node_id.split("::", 1)[0]


def _mau_lech_hinh_deploy():
    """Đúng HÌNH DẠNG lỗi thật của lát 6: một tệp nặng bị hệ số thư mục ước thấp.

    ``test_deploy_dong_cua_ghi.py`` thật: 227 ca, đo 1588 s, nhưng ``tests/unit``
    = 0,6 s/ca ⇒ ước 136 s (sai −1452 s). 135 tệp ``tests/api`` nhẹ, mỗi tệp
    5 ca × 6,6 = 33 s — hệ số thư mục ĐÚNG cho chúng, nên chỉ MỘT tệp bị ước lệch.
    Chia 4 lát: tối ưu là tệp nặng đứng riêng (1588), ba lát kia 1485 mỗi lát.
    """
    node_ids = []
    giay = {}
    tep_nang = "tests/unit/test_deploy_mau.py"
    node_ids += ["%s::test_%03d" % (tep_nang, i) for i in range(227)]
    giay[tep_nang] = 1588
    for i in range(135):
        tep = "tests/api/test_nhe_%03d.py" % i
        node_ids += ["%s::test_%d" % (tep, j) for j in range(5)]
        giay[tep] = 33
    return node_ids, giay


def _tai_that(lat, giay):
    """Tải THẬT (giây đo) của từng lát — tính độc lập với bộ chia đang kiểm."""
    return [sum(giay[t] for t in tep_list) for tep_list in lat]


def _dem_ca(node_ids):
    """Số node id của từng tệp — đúng thứ ``weights`` ghi vào khoá ``ca``."""
    dem = {}
    for nid in node_ids:
        dem[_tep(nid)] = dem.get(_tep(nid), 0) + 1
    return dem


def _bang_do(giay, node_ids) -> str:
    """Bảng hợp lệ cho ``giay`` đã cho, số ca lúc đo = số ca của kiểm kê (⇒ hệ số
    co giãn 1: bảng "mới đo", không cũ)."""
    return json.dumps({"giay": giay, "ca": _dem_ca(node_ids)})


def _dung_plan(inv, tmp_path: Path, noi_dung_bang: str, kiem_ke=None, so_lat=3):
    """Ghi kiểm kê + bảng trọng số (văn bản THÔ — để dựng được cả JSON hỏng),
    chạy ``lenh_plan`` có ``--weights``. Trả ``(rc, tệp ma trận)``."""
    tep_kk = tmp_path / "collected.txt"
    _ghi(tep_kk, kiem_ke if kiem_ke is not None else KIEM_KE)
    tep_ts = tmp_path / "weights.json"
    tep_ts.write_text(noi_dung_bang, encoding="utf-8")
    ra = tmp_path / "matrix.json"
    rc = inv.lenh_plan(
        _args(inv, "plan", collected=str(tep_kk), shards=so_lat, out=str(ra),
              weights=str(tep_ts))
    )
    return rc, ra


# Bảng hợp lệ nhỏ phủ HAI trong năm tệp của KIEM_KE; ``%s`` đầu là chỗ chèn đúng
# MỘT thành viên phụ vào ``giay`` để mỗi ca hỏng chỉ vi phạm đúng một điều. Khoá
# ``ca`` (bắt buộc từ nợ 50 lần 2) luôn đủ tệp, số ca hợp lệ ⇒ không ca "giây hỏng"
# nào đỏ vì thiếu ``ca``.
_BANG_GOC = (
    '{"giay": {"tests/api/test_a.py": 10, "tests/unit/test_c.py": 5%s}, '
    '"ca": {"tests/api/test_a.py": 2, "tests/unit/test_c.py": 3%s}}'
)
_KHOA_DAU_THANH_VIEN = re.compile(r'^\s*,\s*("(?:[^"\\]|\\.)*")\s*:')


def _bang(them: str) -> str:
    """Chèn ``them`` (một thành viên ``, "khoá": giá trị``) vào ``giay`` — và CÙNG khoá
    với số ca hợp lệ 1 vào ``ca``, để thành viên ấy là chỗ hỏng DUY NHẤT."""
    khop = _KHOA_DAU_THANH_VIEN.match(them)
    them_ca = ", %s: 1" % khop.group(1) if khop else ""
    return _BANG_GOC % (them, them_ca)


class TestTrongSoDuocDung:
    def test_mau_lech_that_su_bat_duoc_bo_chia_cu(self, inv):
        """ĐIỀU KIỆN TIÊN QUYẾT của ca dưới: trên mẫu này, bộ chia theo hệ số thư
        mục (không bảng) PHẢI lệch quá 1,15 × trung bình. Không có ca này, ai đổi
        hệ số thư mục là ca "dùng bảng" thành vô nghĩa mà vẫn xanh."""
        node_ids, giay = _mau_lech_hinh_deploy()
        tai = _tai_that(inv.chia_lat(node_ids, 4), giay)
        assert max(tai) > 1.15 * (sum(tai) / len(tai)), (
            "mau KHONG con bat duoc bo chia cu — tai that %r" % tai
        )

    def test_co_trong_so_thi_lat_nang_nhat_khong_qua_1_15_lan_trung_binh(self, inv, tmp_path):
        """Bắt bản "nạp ``--weights`` nhưng không dùng": đi qua CLI thật (``main``)
        nên cũng bắt cả ca parser quên nối cờ."""
        node_ids, giay = _mau_lech_hinh_deploy()
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, node_ids)
        tep_ts = tmp_path / "weights.json"
        tep_ts.write_text(_bang_do(giay, node_ids), encoding="utf-8")
        ra = tmp_path / "matrix.json"

        rc = inv.main(["plan", "--collected", str(tep_kk), "--shards", "4",
                       "--weights", str(tep_ts), "--out", str(ra)])
        assert rc == 0

        lat = [muc["tests"].split() for muc in json.loads(ra.read_text(encoding="utf-8"))]
        tai = _tai_that(lat, giay)
        trung_binh = sum(tai) / len(tai)
        assert max(tai) <= 1.15 * trung_binh, (
            "lat nang nhat %s s > 1,15 x trung binh %.0f s — bang khong duoc dung" % (max(tai), trung_binh)
        )


class TestTrongSoVangTep:
    def test_bang_thieu_tep_van_du_tep_va_khong_trung(self, inv, tmp_path):
        """Bảng chỉ biết 2/5 tệp: cả 5 tệp của kiểm kê vẫn phải xuất hiện, mỗi tệp
        ĐÚNG MỘT lần. (Bắt bản lặp theo khoá của bảng thay vì theo kiểm kê.)"""
        rc, ra = _dung_plan(inv, tmp_path, _bang(""))
        assert rc == 0
        tep_ra = [t for muc in json.loads(ra.read_text(encoding="utf-8"))
                  for t in muc["tests"].split()]
        assert sorted(tep_ra) == sorted({_tep(n) for n in KIEM_KE})

    def test_tep_vang_trong_bang_tinh_theo_he_so_thu_muc(self, inv):
        """B (20 ca ``tests/api`` ⇒ 132 s theo hệ số) vắng trong bảng; A = 100 s,
        C = 120 s có trong bảng. LPT đúng: B (132) đứng riêng, C + A cùng lát.
        Nếu B bị tính 0 s hay 1 s/ca thì B nhập chung lát với A hoặc C."""
        node_ids = (
            ["tests/api/test_a.py::test_%d" % i for i in range(3)]
            + ["tests/api/test_b.py::test_%d" % i for i in range(20)]
            + ["tests/api/test_c.py::test_%d" % i for i in range(3)]
        )
        trong_so = {"tests/api/test_a.py": 100.0, "tests/api/test_c.py": 120.0}
        assert inv.chia_lat(node_ids, 2, trong_so) == [
            ["tests/api/test_b.py"],
            ["tests/api/test_a.py", "tests/api/test_c.py"],
        ]

    def test_tep_vang_trong_kho_chi_canh_bao_khong_do(self, inv, tmp_path):
        """Bảng cũ dần (tệp bị xoá/đổi tên) không được làm nightly đỏ."""
        rc, _ = _dung_plan(inv, tmp_path, _bang(', "tests/api/test_da_xoa.py": 40'))
        assert rc == 0

    def test_tep_vang_trong_kho_duoc_bao_ra(self, inv, tmp_path, capsys):
        """Không đỏ ≠ im lặng: bảng cũ phải LỘ RA trong log để ai đó nạp lại."""
        _dung_plan(inv, tmp_path, _bang(', "tests/api/test_da_xoa.py": 40'))
        assert "CANH BAO" in capsys.readouterr().err


class TestTrongSoFailClosed:
    def test_bang_hop_le_thi_plan_thoat_0(self, inv, tmp_path):
        """Đối chứng dương của cả lớp: không có ca này, mọi ca "thoát ≠ 0" bên dưới
        có thể đỏ vì lý do chẳng liên quan tới bảng (đường dẫn, đối số...)."""
        rc, ra = _dung_plan(inv, tmp_path, _bang(""))
        assert rc == 0
        assert ra.exists()

    @pytest.mark.parametrize(
        "noi_dung",
        [
            pytest.param('{"giay": {"tests/api/test_a.py": 10', id="json-cu-phap-hong"),
            pytest.param('{"nguon": {"run": 1}, "tests/api/test_a.py": 10, '
                         '"ca": {"tests/api/test_a.py": 2}}', id="thieu-khoa-giay"),
            pytest.param("[]", id="goc-la-mang"),
            pytest.param('{"giay": ["tests/api/test_a.py"], "ca": {}}', id="giay-la-mang"),
            pytest.param('{"giay": {}, "ca": {}}', id="giay-rong"),
            pytest.param(_bang(', "tests/api/test_b.py": -3'), id="gia-tri-am"),
            pytest.param(_bang(', "tests/api/test_b.py": 0'), id="gia-tri-bang-0"),
            pytest.param(_bang(', "tests/api/test_b.py": NaN'), id="gia-tri-nan"),
            pytest.param(_bang(', "tests/api/test_b.py": Infinity'), id="gia-tri-vo-cuc"),
            pytest.param(_bang(', "tests/api/test_b.py": 1e999'), id="gia-tri-tran-so-thanh-vo-cuc"),
            pytest.param(_bang(', "tests/api/test_b.py": 1' + "0" * 400), id="gia-tri-nguyen-khong-lo"),
            pytest.param(_bang(', "tests/api/test_b.py": "12"'), id="gia-tri-chuoi"),
            pytest.param(_bang(', "tests/api/test_b.py": true'), id="gia-tri-bool"),
            pytest.param(_bang(', "tests/api/test_b.py": null'), id="gia-tri-null"),
            pytest.param(_bang(', "tests/api/test_b.py": [12]'), id="gia-tri-mang"),
            pytest.param(_bang(', "Backend_FastAPI/tests/api/test_b.py": 5'),
                         id="khoa-khong-bat-dau-tests"),
            pytest.param(_bang(', "tests/api/test_b.txt": 5'), id="khoa-khong-ket-thuc-py"),
            pytest.param(_bang(', "tests\\\\api\\\\test_b.py": 5'), id="khoa-gach-nguoc"),
            pytest.param('{"giay": {"tests/api/test_a.py": 10, "tests/api/test_a.py": 20}, '
                         '"ca": {"tests/api/test_a.py": 2}}',
                         id="khoa-trung"),
        ],
    )
    def test_bang_hong_thi_plan_thoat_khac_0(self, inv, tmp_path, noi_dung):
        """MỖI tham số hỏng đúng MỘT chỗ (các khoá còn lại hợp lệ và khớp kiểm kê,
        nên không thể đỏ vì "không khớp tệp nào"). Rơi im lặng về hệ số thư mục
        ⇒ ``rc == 0`` ⇒ ca này ĐỎ."""
        rc, _ = _dung_plan(inv, tmp_path, noi_dung)
        assert rc != 0, "bang hong lot qua plan (rc=0): %s" % noi_dung[:120]

    def test_khong_co_tep_bang_thi_plan_thoat_khac_0(self, inv, tmp_path):
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, KIEM_KE)
        rc = inv.lenh_plan(
            _args(inv, "plan", collected=str(tep_kk), shards=3,
                  out=str(tmp_path / "m.json"), weights=str(tmp_path / "khong_co.json"))
        )
        assert rc != 0

    def test_bang_khong_khop_tep_nao_thi_plan_thoat_khac_0(self, inv, tmp_path):
        """Bảng hợp lệ nhưng không có tệp nào của kiểm kê (sai tiền tố, hay đã cũ
        hoàn toàn) = bảng vô tác dụng. Chạy tiếp là rơi im lặng về hệ số thư mục."""
        rc, _ = _dung_plan(
            inv, tmp_path,
            '{"giay": {"tests/api/test_khac_hoan_toan.py": 10}, '
            '"ca": {"tests/api/test_khac_hoan_toan.py": 2}}',
        )
        assert rc != 0

    def test_loi_bao_noi_ro_khoa_hong(self, inv, tmp_path, capsys):
        _dung_plan(inv, tmp_path, _bang(', "tests/api/test_b.py": -3'))
        loi = capsys.readouterr().err
        assert "tests/api/test_b.py" in loi, "loi khong chi ra khoa hong: %r" % loi


def _kiem_ke_tu(so_ca_theo_tep):
    """``{tệp: số ca}`` → danh sách node id."""
    node_ids = []
    for tep, so_ca in so_ca_theo_tep.items():
        node_ids += ["%s::test_%d" % (tep, i) for i in range(so_ca)]
    return node_ids


def _bang_ca(giay, ca) -> str:
    return json.dumps({"giay": giay, "ca": ca})


def _uoc_tung_lat(stdout: str):
    """Đọc dòng ``shard-NN: K tep, uoc S s`` mà ``plan`` in ⇒ ``{lát: giây ước}``."""
    return {ten: int(giay) for ten, giay in re.findall(r"(shard-\d+): \d+ tep, uoc (\d+) s", stdout)}


class TestCoGianTheoSoCa:
    """Nợ 50 lần 2 — chống bảng cũ: tệp đã tăng ca kể từ lúc đo thì chi phí co giãn."""

    def test_tep_tang_so_ca_thi_uoc_tang_ti_le_thuan(self, inv, tmp_path, capsys):
        """A đo 100 s ở 10 ca, nay 25 ca ⇒ 250 s (×2,5: không phải ×2, không phải +giây).
        C đo 10 s ở 3 ca, nay 5 ca ⇒ 16,67 s ⇒ in 17 (cắt xuống số nguyên ra 16).
        B không đổi số ca ⇒ giữ nguyên 40 s."""
        a, b, c = "tests/api/test_a.py", "tests/api/test_b.py", "tests/api/test_c.py"
        rc, _ = _dung_plan(inv, tmp_path, _bang_ca({a: 100, b: 40, c: 10}, {a: 10, b: 5, c: 3}),
                           kiem_ke=_kiem_ke_tu({a: 25, b: 5, c: 5}), so_lat=3)
        assert rc == 0
        assert _uoc_tung_lat(capsys.readouterr().out) == {
            "shard-01": 250, "shard-02": 40, "shard-03": 17,
        }

    def test_co_gian_doi_ca_cach_chia_lat(self, inv, tmp_path):
        """Chi phí co giãn phải tới được BỘ CHIA (đi qua CLI thật), không chỉ dòng log.
        A 100 s @10 ca nay 20 ca ⇒ 200 s; B 150 s, C 140 s không đổi. LPT hai lát:
        có co giãn ⇒ [A] / [B, C]; không co giãn ⇒ [B] / [A, C]."""
        a, b, c = "tests/api/test_a.py", "tests/api/test_b.py", "tests/api/test_c.py"
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, _kiem_ke_tu({a: 20, b: 5, c: 7}))
        tep_ts = tmp_path / "weights.json"
        tep_ts.write_text(_bang_ca({a: 100, b: 150, c: 140}, {a: 10, b: 5, c: 7}), encoding="utf-8")
        ra = tmp_path / "matrix.json"

        rc = inv.main(["plan", "--collected", str(tep_kk), "--shards", "2",
                       "--weights", str(tep_ts), "--out", str(ra)])
        assert rc == 0
        lat = [muc["tests"].split() for muc in json.loads(ra.read_text(encoding="utf-8"))]
        assert lat == [[a], [b, c]]

    def test_giam_so_ca_khong_ha_chi_phi_duoi_so_do(self, inv, tmp_path, capsys):
        """A đo 100 s ở 20 ca, nay chỉ 5 ca ⇒ VẪN 100 s (ước thấp là cách làm lát chạm
        trần). B không đổi ca ⇒ 60 s."""
        a, b = "tests/api/test_a.py", "tests/api/test_b.py"
        rc, _ = _dung_plan(inv, tmp_path, _bang_ca({a: 100, b: 60}, {a: 20, b: 5}),
                           kiem_ke=_kiem_ke_tu({a: 5, b: 5}), so_lat=2)
        assert rc == 0
        assert _uoc_tung_lat(capsys.readouterr().out) == {"shard-01": 100, "shard-02": 60}

    def test_tang_nho_van_co_gian_nhung_khong_canh_bao(self, inv, tmp_path, capsys):
        """Co giãn LIÊN TỤC (tăng 10 % ⇒ 110 s), cảnh báo mới có NGƯỠNG (> 25 %)."""
        a, b = "tests/api/test_a.py", "tests/api/test_b.py"
        rc, _ = _dung_plan(inv, tmp_path, _bang_ca({a: 100, b: 50}, {a: 10, b: 5}),
                           kiem_ke=_kiem_ke_tu({a: 11, b: 5}), so_lat=2)
        assert rc == 0
        kq = capsys.readouterr()
        assert _uoc_tung_lat(kq.out) == {"shard-01": 110, "shard-02": 50}
        assert "CANH BAO" not in kq.err

    def test_chi_tep_tang_qua_25_phan_tram_bi_neu_ten_trong_canh_bao(self, inv, tmp_path, capsys):
        """X +30 % ⇒ bị nêu; Y đúng +25 % ⇒ CHƯA quá ngưỡng; Z +10 % ⇒ không."""
        x, y, z = "tests/api/test_x.py", "tests/api/test_y.py", "tests/api/test_z.py"
        rc, _ = _dung_plan(
            inv, tmp_path,
            _bang_ca({x: 20, y: 200, z: 200}, {x: 10, y: 100, z: 100}),
            kiem_ke=_kiem_ke_tu({x: 13, y: 125, z: 110}), so_lat=3,
        )
        assert rc == 0
        err = capsys.readouterr().err
        assert "CANH BAO" in err and x in err, err
        assert y not in err, "dung +25%% chua qua nguong ma bi canh bao: %s" % err
        assert z not in err, "+10%% bi canh bao: %s" % err

    def test_nguong_canh_bao_theo_phan_tram_khong_theo_so_tuyet_doi(self, inv, tmp_path, capsys):
        """Tệp nhỏ 4 → 6 ca (+50 %, chỉ +2 ca) phải bị nêu; tệp lớn 1000 → 1100 ca
        (+10 %, tới +100 ca) thì không."""
        nho, lon = "tests/api/test_nho.py", "tests/api/test_lon.py"
        rc, _ = _dung_plan(inv, tmp_path, _bang_ca({nho: 20, lon: 500}, {nho: 4, lon: 1000}),
                           kiem_ke=_kiem_ke_tu({nho: 6, lon: 1100}), so_lat=2)
        assert rc == 0
        err = capsys.readouterr().err
        assert nho in err, err
        assert lon not in err, err

    def test_canh_bao_khong_lam_plan_do(self, inv, tmp_path, capsys):
        """Bảng cũ ⇒ cảnh báo, KHÔNG đỏ: nightly phải chạy được dù chưa ai nạp lại bảng."""
        a, b = "tests/api/test_a.py", "tests/api/test_b.py"
        rc, ra = _dung_plan(inv, tmp_path, _bang_ca({a: 100, b: 50}, {a: 10, b: 5}),
                            kiem_ke=_kiem_ke_tu({a: 100, b: 5}), so_lat=2)
        assert "CANH BAO" in capsys.readouterr().err  # đúng tình huống đang kiểm
        assert rc == 0
        assert ra.exists()

    def test_khoa_uoc_chi_la_ghi_chu_khong_doi_cach_chia(self, inv, tmp_path):
        """``uoc`` chỉ cho người đọc biết dòng nào là ước. Cùng bảng, có / không có
        ``uoc`` ⇒ ma trận GIỐNG HỆT từng byte (nếu ``plan`` bỏ dòng ước thì bộ chia
        lặng lẽ quay về hệ số thư mục cho đúng những tệp chưa có số đo thật)."""
        a, b, c = "tests/api/test_a.py", "tests/api/test_b.py", "tests/api/test_c.py"
        kiem_ke = _kiem_ke_tu({a: 20, b: 5, c: 7})
        giay, ca = {a: 100, b: 150, c: 140}, {a: 10, b: 5, c: 7}
        ra_hai = []
        for ten, uoc in (("khong", None), ("co", {a: "uoc tu 29-11", c: "uoc tu 29-11"})):
            thu_muc = tmp_path / ten
            thu_muc.mkdir()
            doc = {"giay": giay, "ca": ca}
            if uoc is not None:
                doc["uoc"] = uoc
            rc, ra = _dung_plan(inv, thu_muc, json.dumps(doc), kiem_ke=kiem_ke, so_lat=2)
            assert rc == 0
            ra_hai.append(ra.read_bytes())
        assert ra_hai[0] == ra_hai[1]

    def test_giam_so_ca_khong_canh_bao(self, inv, tmp_path, capsys):
        """Cảnh báo là cho tệp TĂNG ca; tệp giảm mạnh (100 → 20) không phải 'bảng cũ'
        theo nghĩa làm lát chạm trần."""
        a, b = "tests/api/test_a.py", "tests/api/test_b.py"
        rc, _ = _dung_plan(inv, tmp_path, _bang_ca({a: 100, b: 50}, {a: 100, b: 5}),
                           kiem_ke=_kiem_ke_tu({a: 20, b: 5}), so_lat=2)
        assert rc == 0
        assert "CANH BAO" not in capsys.readouterr().err


_BO = object()  # "bỏ khoá này khỏi bảng"
_GIAY_GOC = {"tests/api/test_a.py": 10, "tests/unit/test_c.py": 5}
_CA_GOC = {"tests/api/test_a.py": 2, "tests/unit/test_c.py": 3}


def _bang_dict(**ghi_de) -> str:
    """Bảng hợp lệ (giay + ca đủ tệp KIEM_KE) với MỘT khoá cấp gốc bị ghi đè / bỏ."""
    doc = {"giay": dict(_GIAY_GOC), "ca": dict(_CA_GOC)}
    for khoa, gia_tri in ghi_de.items():
        if gia_tri is _BO:
            doc.pop(khoa, None)
        else:
            doc[khoa] = gia_tri
    return json.dumps(doc)


class TestSoCaFailClosed:
    def test_bang_ca_hop_le_thi_plan_thoat_0(self, inv, tmp_path):
        """Đối chứng dương của cả lớp — kể cả khoá phụ ``uoc`` đúng dạng."""
        rc, ra = _dung_plan(inv, tmp_path,
                            _bang_dict(uoc={"tests/api/test_a.py": "uoc tu 29-11: 10 s x 2/1 ca"}))
        assert rc == 0
        assert ra.exists()

    @pytest.mark.parametrize(
        "noi_dung",
        [
            pytest.param(_bang_dict(ca=_BO), id="ca-thieu-khoa"),
            pytest.param(_bang_dict(ca=[2, 3]), id="ca-la-mang"),
            pytest.param(_bang_dict(ca={"tests/api/test_a.py": 2}), id="ca-thieu-mot-tep"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_b.py": 1}), id="ca-thua-mot-tep"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": 0}), id="ca-bang-0"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": -4}), id="ca-am"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": 2.5}), id="ca-so-thuc"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": "2"}), id="ca-chuoi"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": True}), id="ca-bool"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": None}), id="ca-null"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": [2]}), id="ca-mang"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": 10 ** 7}), id="ca-vuot-tran"),
            pytest.param(_bang_dict(ca={**_CA_GOC, "tests/api/test_a.py": 10 ** 400}),
                         id="ca-nguyen-khong-lo"),
            pytest.param(_bang_dict(uoc=["tests/api/test_a.py"]), id="uoc-la-mang"),
            pytest.param(_bang_dict(uoc={"tests/api/test_b.py": "uoc"}), id="uoc-khoa-la"),
            pytest.param(_bang_dict(uoc={"tests/api/test_a.py": "  "}), id="uoc-mo-ta-rong"),
            pytest.param(_bang_dict(uoc={"tests/api/test_a.py": 5}), id="uoc-mo-ta-khong-phai-chuoi"),
        ],
    )
    def test_bang_ca_hong_thi_plan_thoat_khac_0(self, inv, tmp_path, noi_dung):
        """MỖI tham số hỏng đúng MỘT chỗ của ``ca`` / ``uoc`` (``giay`` luôn hợp lệ).
        Số ca hỏng mà vẫn rc 0 ⇒ bảng lặng lẽ mất khả năng co giãn ⇒ ca này ĐỎ."""
        rc, _ = _dung_plan(inv, tmp_path, noi_dung)
        assert rc != 0, "bang hong lot qua plan (rc=0): %s" % noi_dung[:160]

    def test_loi_ca_noi_ro_tep_hong(self, inv, tmp_path, capsys):
        _dung_plan(inv, tmp_path, _bang_dict(ca={**_CA_GOC, "tests/unit/test_c.py": 0}))
        loi = capsys.readouterr().err
        assert "tests/unit/test_c.py" in loi, "loi khong chi ra tep co so ca hong: %r" % loi


class TestTrongSoTatDinh:
    @staticmethod
    def _bang_hoa_nhau():
        """Nhiều tệp CÙNG trọng số (hoà điểm) — chỗ thứ tự duyệt quyết định kết quả."""
        node_ids, giay = [], {}
        for i in range(40):
            tep = "tests/api/test_hoa_%02d.py" % i
            node_ids += ["%s::test_%d" % (tep, j) for j in range(3)]
            giay[tep] = 10
        for i in range(10):
            tep = "tests/services/test_hoa_%02d.py" % i
            node_ids += ["%s::test_0" % tep]
            giay[tep] = 25
        return node_ids, giay

    def test_tat_dinh_qua_nhieu_hat_giong_bam(self, inv, tmp_path):
        """Cùng đầu vào ⇒ cùng ma trận, kể cả giữa các TIẾN TRÌNH có hạt băm khác
        nhau. Gọi hai lần trong một tiến trình sẽ không bao giờ bắt được lỗi duyệt
        ``set`` (cùng tiến trình ⇒ cùng thứ tự băm) — nên phải chạy tiến trình riêng."""
        node_ids, giay = self._bang_hoa_nhau()
        tep_kk = tmp_path / "collected.txt"
        _ghi(tep_kk, node_ids)
        tep_ts = tmp_path / "weights.json"
        tep_ts.write_text(_bang_do(giay, node_ids), encoding="utf-8")

        ket_qua = []
        for hat in ("1", "2", "3", "4"):
            ra = tmp_path / ("matrix_%s.json" % hat)
            kq = subprocess.run(
                [sys.executable, str(_SCRIPT), "plan", "--collected", str(tep_kk),
                 "--shards", "5", "--weights", str(tep_ts), "--out", str(ra)],
                env=dict(os.environ, PYTHONHASHSEED=hat),
                capture_output=True, text=True, encoding="utf-8",
            )
            assert kq.returncode == 0, kq.stderr
            ket_qua.append(ra.read_bytes())
        assert len(set(ket_qua)) == 1, "ma tran doi theo hat bam — bo chia khong tat dinh"

    def test_thu_tu_khoa_trong_bang_khong_anh_huong(self, inv, tmp_path):
        """Bảng dựng lại sau này có thể sắp khoá khác đi — kết quả không được đổi."""
        node_ids, giay = self._bang_hoa_nhau()
        ca = _dem_ca(node_ids)
        xuoi = json.dumps({"giay": dict(sorted(giay.items())), "ca": dict(sorted(ca.items()))})
        nguoc = json.dumps({"giay": dict(sorted(giay.items(), reverse=True)),
                            "ca": dict(sorted(ca.items(), reverse=True))})
        assert xuoi != nguoc

        ra_hai = []
        for ten, noi_dung in (("xuoi", xuoi), ("nguoc", nguoc)):
            thu_muc = tmp_path / ten
            thu_muc.mkdir()
            rc, ra = _dung_plan(inv, thu_muc, noi_dung, kiem_ke=node_ids, so_lat=5)
            assert rc == 0
            ra_hai.append(ra.read_bytes())
        assert ra_hai[0] == ra_hai[1]


class TestTrongSoTepThat:
    def test_tep_that_trong_kho_hop_le_theo_bo_kiem_cua_plan(self, inv):
        """CHÍNH bộ kiểm mà ``plan`` dùng khi nạp — nên một bảng hỏng nằm trong kho
        thì PR gate đỏ ngay, chứ không đợi tới 01:00 sáng hôm sau mới biết."""
        giay, _ = inv.doc_trong_so(str(_TEP_TRONG_SO))
        assert giay

    def test_tep_that_ghi_nguon_de_biet_bang_cu_toi_dau(self, inv):
        _, nguon = inv.doc_trong_so(str(_TEP_TRONG_SO))
        assert isinstance(nguon.get("run"), int) and not isinstance(nguon.get("run"), bool)
        assert nguon["run"] > 0
        assert re.fullmatch(r"[0-9a-f]{40}", str(nguon.get("sha", "")))
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(nguon.get("ngay", "")))

    def test_tep_that_ghi_so_ca_luc_do_cho_moi_tep(self, inv):
        """Không có ``ca`` thì ``plan`` không co giãn được và không cảnh báo được —
        nightly lặng lẽ quay về hành vi 'bảng cũ chết ở lát 4' của lượt 02-12."""
        bang = inv.doc_bang_trong_so(str(_TEP_TRONG_SO))
        assert bang.so_ca
        assert set(bang.so_ca) == set(bang.giay)


def _lenh_plan_trong_workflow():
    """Mọi lệnh ``pytest_shard_inventory.py plan`` trong workflow nightly.

    Bỏ dòng chú thích TRƯỚC (một dòng ``# ... --weights ...`` không phải lệnh) rồi
    nối dòng tiếp ``\\`` — lệnh trải nhiều dòng thì phép kiểm từng dòng không thấy
    gì cả.
    """
    van_ban = _WORKFLOW_NIGHTLY.read_text(encoding="utf-8")
    dong_lenh = [d for d in van_ban.splitlines() if not d.lstrip().startswith("#")]
    da_noi = re.sub(r"\\\n\s*", " ", "\n".join(dong_lenh))
    return re.findall(r"pytest_shard_inventory\.py\s+plan\b[^\n]*", da_noi)


class TestNightlyNoiBang:
    def test_nightly_goi_plan_voi_weights_tro_dung_tep_trong_kho(self):
        """WIRING: bộ chia có dùng bảng đến đâu mà workflow không truyền
        ``--weights`` thì nightly vẫn chia bằng hệ số thư mục."""
        lenh = _lenh_plan_trong_workflow()
        assert len(lenh) == 1, "workflow nightly phai co DUNG MOT lenh plan: %r" % lenh
        khop = re.search(r"--weights\s+(\S+)", lenh[0])
        assert khop, "lenh plan cua nightly khong co --weights: %s" % lenh[0]
        assert khop.group(1) == _TEP_TRONG_SO_TUONG_DOI
        assert (_GOC_REPO / khop.group(1)).is_file()


# ---------------------------------------------------------------------------
# Nợ CI trần 75 phút (16-12-2026): 12 → 14 lát + cảnh báo bảng cũ chiều "tệp vắng" / theo ngày
# ---------------------------------------------------------------------------


def _wf_nightly() -> dict:
    return yaml.safe_load(_WORKFLOW_NIGHTLY.read_text(encoding="utf-8"))


class TestSoLatMacDinh:
    """``SO_LAT_MAC_DINH`` KHÔNG được trôi mà không ai hay: đổi 14 → 1 hay xoá thì trước đây không ca nào đỏ."""

    def test_so_lat_mac_dinh_la_14(self):
        """Đọc CẤU TRÚC YAML (``env`` của workflow), KHÔNG grep cả tệp: chú thích còn chữ ``12`` / ``14`` ở nhiều chỗ nên
        một phép grep trên văn bản thô xanh giả ngay cả khi giá trị thật đã đổi. Lượt đo 16-12: 12 lát ⇒ lát nặng nhất
        trung vị 69,5 phút/75; tổng thời gian test ≈ 628 phút ⇒ 14 lát ≥ 44,9 phút/lát."""
        env = _wf_nightly().get("env") or {}
        assert "SO_LAT_MAC_DINH" in env, "workflow nightly không còn khai env.SO_LAT_MAC_DINH — bước plan sẽ rơi về chuỗi rỗng"
        assert str(env["SO_LAT_MAC_DINH"]) == "14", (
            "SO_LAT_MAC_DINH phải là 14 (nợ CI trần 75 phút), đang là %r — đổi số lát nightly là quyết định có số đo, "
            "không phải chỉnh tay" % (env["SO_LAT_MAC_DINH"],)
        )

    def test_o_nhap_shards_co_default_bang_so_lat_mac_dinh(self):
        """Hai bản của CÙNG một con số (``env.SO_LAT_MAC_DINH`` cho lượt lịch, ``default`` của ô ``shards`` cho lượt bấm tay
        — ô có giá trị mặc định thì ``SO_LAT_NHAP`` KHÔNG rỗng nên ``SO_LAT_MAC_DINH`` không bao giờ được dùng khi bấm tay) ⇒
        phải có ca khoá chúng bằng nhau (CLAUDE.md §7), nếu không bấm tay chạy 12 lát còn lịch chạy 14."""
        wf = _wf_nightly()
        kich_hoat = wf.get("on", wf.get(True)) or {}  # PyYAML đọc khoá ``on`` thành ``True``
        o_nhap = ((kich_hoat.get("workflow_dispatch") or {}).get("inputs") or {}).get("shards") or {}
        assert "default" in o_nhap, "ô nhập shards không còn default — lượt bấm tay sẽ không theo SO_LAT_MAC_DINH như mô tả"
        assert str(o_nhap["default"]) == str(wf["env"]["SO_LAT_MAC_DINH"]), (
            "default của ô shards (%r) lệch SO_LAT_MAC_DINH (%r)" % (o_nhap["default"], wf["env"]["SO_LAT_MAC_DINH"])
        )


def _bang_co_nguon(giay: dict, ca: dict, ngay=None, **nguon_them) -> str:
    """Bảng hợp lệ CÓ khối ``nguon`` (``ngay`` tuỳ chọn; ``ngay=None`` ⇒ bỏ khoá ``ngay``)."""
    nguon = {"run": 49751674700, "sha": "e7111d7783610a9879a9add3da3364491a3fb9a2", **nguon_them}
    if ngay is not None:
        nguon["ngay"] = ngay
    return json.dumps({"nguon": nguon, "giay": giay, "ca": ca})


class TestCanhBaoTepNangVangTrongBang:
    """Tệp NẶNG (nhiều ca) có trong kiểm kê mà VẮNG trong bảng ⇒ ``CANH BAO``; không bao giờ đổi mã thoát / ma trận."""

    _A, _B = "tests/api/test_a.py", "tests/api/test_b.py"

    def _chay(self, inv, tmp_path, so_ca_theo_tep, bang_theo_tep):
        """Kiểm kê = ``so_ca_theo_tep``; bảng CHỈ biết ``bang_theo_tep`` (``{tệp: số ca lúc đo}``, 10 s/tệp)."""
        giay = {tep: 10 for tep in bang_theo_tep}
        return _dung_plan(inv, tmp_path, _bang_co_nguon(giay, dict(bang_theo_tep)),
                          kiem_ke=_kiem_ke_tu(so_ca_theo_tep), so_lat=2)

    def test_tep_nang_vang_bi_canh_bao_nhung_van_duoc_chia_va_thoat_0(self, inv, tmp_path, capsys):
        """Dạng THẬT của lượt 16-12: ``test_zalo_z1_khong_lo_bi_mat.py`` 237 ca vắng trong bảng cũ. Cảnh báo nêu tên + số ca;
        KHÔNG đỏ (bảng cũ không dừng bộ test) và tệp vẫn nằm ĐÚNG MỘT lần ở một lát (không bị bỏ sót)."""
        moi = "tests/integration/test_zalo_z1_khong_lo_bi_mat.py"
        rc, ra = self._chay(inv, tmp_path, {self._A: 5, self._B: 5, moi: 237}, {self._A: 5, self._B: 5})
        assert rc == 0
        err = capsys.readouterr().err
        assert "CANH BAO" in err and "%s (237 ca)" % moi in err, err
        tep_ra = [t for muc in json.loads(ra.read_text(encoding="utf-8")) for t in muc["tests"].split()]
        assert sorted(tep_ra) == sorted([self._A, self._B, moi])

    @pytest.mark.parametrize(
        ("so_ca", "bi_canh_bao"),
        [(1, False), (3, False), (9, False), (10, True), (11, True), (200, True)],
        ids=["1-ca", "3-ca", "9-ca-sat-duoi-nguong", "10-ca-dung-nguong", "11-ca", "200-ca"],
    )
    def test_nguong_ca_cua_canh_bao_tep_vang(self, inv, tmp_path, capsys, so_ca, bi_canh_bao):
        """Ngưỡng K = 10 ca (``>=``): tệp vắng DƯỚI K không bị nêu; từ K trở lên bị nêu. Ghim bằng SỐ CỤ THỂ chứ không bằng
        hằng số của module — đổi K phải đổi cả ca này kèm lý do (xem chú thích ``NGUONG_TEP_VANG_SO_CA``)."""
        moi = "tests/api/test_moi.py"
        rc, _ = self._chay(inv, tmp_path, {self._A: 5, moi: so_ca}, {self._A: 5})
        assert rc == 0
        err = capsys.readouterr().err
        assert ("%s (%d ca)" % (moi, so_ca) in err) is bi_canh_bao, err
        assert ("CANH BAO" in err) is bi_canh_bao, err

    def test_chi_tep_vang_nang_bi_neu_ten_va_xep_theo_so_ca_giam_dan_cat_o_nam(self, inv, tmp_path, capsys):
        """Bảy tệp vắng (10..16 ca) + một tệp vắng 3 ca: dòng cảnh báo đếm 7, nêu NĂM tệp nhiều ca nhất theo thứ tự GIẢM dần,
        có ``...``, KHÔNG nêu hai tệp ít ca nhất và tệp 3 ca."""
        ten = lambda i: "tests/api/test_vang_%02d.py" % i  # noqa: E731
        kiem_ke = {self._A: 5, "tests/api/test_nho.py": 3}
        kiem_ke.update({ten(i): 10 + i for i in range(7)})  # 10..16 ca
        rc, _ = self._chay(inv, tmp_path, kiem_ke, {self._A: 5})
        assert rc == 0
        dong = [d for d in capsys.readouterr().err.splitlines() if "VANG trong bang" in d]
        assert len(dong) == 1, dong
        dong = dong[0]
        assert dong.startswith("CANH BAO: 7 tep co >= 10 ca"), dong
        vi_tri = [dong.index(ten(i)) for i in (6, 5, 4, 3, 2)]
        assert vi_tri == sorted(vi_tri), "không xếp theo số ca giảm dần: %s" % dong
        assert ten(1) not in dong and ten(0) not in dong and "test_nho" not in dong, dong
        assert dong.rstrip().endswith("..."), dong

    def test_bang_day_du_khong_canh_bao_tep_vang(self, inv, tmp_path, capsys):
        """Đối chứng: bảng biết MỌI tệp (kể cả tệp lớn) ⇒ không có dòng "VANG trong bang"; bảng mới dựng từ junit của cùng
        lượt ở kho thật cũng ở trạng thái này (0 tệp bị cảnh báo)."""
        rc, _ = self._chay(inv, tmp_path, {self._A: 5, self._B: 300}, {self._A: 5, self._B: 300})
        assert rc == 0
        assert "VANG trong bang" not in capsys.readouterr().err

    def test_canh_bao_khong_doi_ma_tran(self, inv, tmp_path, monkeypatch):
        """Cảnh báo CHỈ in: ma trận sinh ra GIỐNG HỆT từng byte khi tắt hẳn bước dò tệp vắng (thay bằng hàm trả rỗng) —
        nếu ``plan`` dùng kết quả dò để bỏ / chuyển tệp thì hai ma trận lệch nhau."""
        moi = "tests/api/test_moi.py"
        kiem_ke = {self._A: 5, self._B: 5, moi: 50}
        (tmp_path / "co").mkdir()
        rc_co, ra_co = self._chay(inv, tmp_path / "co", kiem_ke, {self._A: 5, self._B: 5})
        monkeypatch.setattr(inv, "tep_vang_trong_bang", lambda *a, **k: [])
        (tmp_path / "khong").mkdir()
        rc_khong, ra_khong = self._chay(inv, tmp_path / "khong", kiem_ke, {self._A: 5, self._B: 5})
        assert rc_co == 0 and rc_khong == 0
        assert ra_co.read_bytes() == ra_khong.read_bytes()

    def test_ham_thuan_tep_vang_trong_bang(self, inv):
        """Hàm thuần: chỉ tệp vắng trong bảng VÀ ≥ ngưỡng; sắp số ca giảm, hoà thì theo tên; tệp có trong bảng không bao giờ bị nêu."""
        theo_tep = {"tests/b.py": 12, "tests/a.py": 12, "tests/c.py": 40, "tests/co_trong_bang.py": 500, "tests/nho.py": 9}
        trong_so = {"tests/co_trong_bang.py": 5.0}
        assert inv.tep_vang_trong_bang(theo_tep, trong_so) == [("tests/c.py", 40), ("tests/a.py", 12), ("tests/b.py", 12)]
        assert inv.tep_vang_trong_bang(theo_tep, trong_so, nguong=9)[-1] == ("tests/nho.py", 9)

    def test_nguong_ky_thuat_duoc_ghim(self, inv):
        """K = 10 (chênh ước-thật lớn nhất của tệp DƯỚI 10 ca chỉ +91 s ≈ 3,3 % tải một lát) và 14 ngày: ghim để đổi thì phải thấy."""
        assert inv.NGUONG_TEP_VANG_SO_CA == 10
        assert inv.NGUONG_BANG_CU_NGAY == 14


class TestCanhBaoBangCuTheoNgay:
    """``nguon.ngay`` cách hôm nay quá 14 ngày ⇒ ``CANH BAO`` (không đỏ). Ngày hôm nay do test ĐẶT, không đọc đồng hồ."""

    _A = "tests/api/test_a.py"
    _NGAY = "2026-12-02"

    def _chay(self, inv, tmp_path, monkeypatch, hom_nay, ngay):
        monkeypatch.setattr(inv, "_hom_nay", lambda: hom_nay)
        return _dung_plan(inv, tmp_path, _bang_co_nguon({self._A: 10}, {self._A: 5}, ngay=ngay),
                          kiem_ke=_kiem_ke_tu({self._A: 5}), so_lat=1)

    @pytest.mark.parametrize(
        ("hom_nay", "canh_bao"),
        [
            (datetime.date(2026, 12, 2), False),
            (datetime.date(2026, 12, 16), False),  # đúng 14 ngày: CHƯA quá
            (datetime.date(2026, 12, 17), True),   # 15 ngày
            (datetime.date(2027, 3, 1), True),
            (datetime.date(2026, 11, 20), False),  # đồng hồ lùi / ngày bảng ở tương lai: không đoán
        ],
        ids=["cung-ngay", "dung-14-ngay", "15-ngay", "gan-ba-thang", "ngay-bang-o-tuong-lai"],
    )
    def test_nguong_14_ngay(self, inv, tmp_path, monkeypatch, capsys, hom_nay, canh_bao):
        rc, _ = self._chay(inv, tmp_path, monkeypatch, hom_nay, self._NGAY)
        assert rc == 0
        err = capsys.readouterr().err
        assert ("bang trong so do ngay %s" % self._NGAY in err) is canh_bao, err
        assert ("CANH BAO" in err) is canh_bao, err

    def test_canh_bao_ngay_neu_so_ngay_va_khong_doi_ma_tran(self, inv, tmp_path, monkeypatch, capsys):
        (tmp_path / "cu").mkdir()
        rc, ra = self._chay(inv, tmp_path / "cu", monkeypatch, datetime.date(2026, 12, 20), self._NGAY)
        assert rc == 0
        err = capsys.readouterr().err
        assert "da 18 ngay (> 14 ngay)" in err, err
        (tmp_path / "moi").mkdir()
        rc2, ra2 = self._chay(inv, tmp_path / "moi", monkeypatch, datetime.date(2026, 12, 2), self._NGAY)
        assert rc2 == 0
        assert ra.read_bytes() == ra2.read_bytes(), "cảnh báo theo ngày làm đổi ma trận"

    @pytest.mark.parametrize(
        "ngay",
        [None, "2026-13-45", "16/12/2026", "20261216", "", 20261216, "2026-12-02 "],
        ids=["thieu-khoa", "thang-ngay-vo-ly", "dang-dd-mm-yyyy", "dang-lien-khong-gach", "chuoi-rong", "so-nguyen", "thua-khoang-trang"],
    )
    def test_khong_co_ngay_hop_le_thi_khong_canh_bao_theo_ngay(self, inv, tmp_path, monkeypatch, capsys, ngay):
        """Không đoán tuổi của bảng khi không có ngày dùng được: không cảnh báo theo ngày, vẫn thoát 0."""
        rc, _ = self._chay(inv, tmp_path, monkeypatch, datetime.date(2030, 1, 1), ngay)
        assert rc == 0
        assert "bang trong so do ngay" not in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("ngay", "hom_nay", "mong"),
        [
            ("2026-12-02", datetime.date(2026, 12, 16), 14),
            ("2026-12-16", datetime.date(2026, 12, 16), 0),
            ("2026-12-17", datetime.date(2026, 12, 16), -1),
            ("2024-02-28", datetime.date(2024, 3, 1), 2),  # năm nhuận
            (None, datetime.date(2026, 12, 16), None),
            ("2026-02-30", datetime.date(2026, 12, 16), None),
        ],
        ids=["14", "0", "tuong-lai", "nam-nhuan", "thieu", "ngay-khong-ton-tai"],
    )
    def test_ham_thuan_tuoi_bang_ngay(self, inv, ngay, hom_nay, mong):
        nguon = {} if ngay is None else {"ngay": ngay}
        assert inv.tuoi_bang_ngay(nguon, hom_nay) == mong


# ---------------------------------------------------------------------------
# Codex P6 lượt 6 (K4) — thân ``run:`` KHÔNG nội suy ngữ cảnh do người ngoài / người bấm cấp
# ---------------------------------------------------------------------------
#
# ``${{ … }}`` trong ``run:`` được Actions THAY CHUỖI trước khi shell đọc: với giá trị do người bấm (``workflow_dispatch``)
# hay người ngoài (tiêu đề / thân PR, bình luận, tên nhánh) cấp, đó là chèn lệnh — ``$(…)`` chạy trước mọi phép kiểm kiểu.
# Bản trước: ``nightly-backend-pytest.yml`` (bước ``plan``) dán ``github.event.inputs.shards`` thẳng vào ``run:``. Khoá cũ chỉ
# canh TỪNG workflow (``test_ci_test_visibility.py``: ``ci-chon-ca.yml``, ``nightly-regression.yml``); khoá này quét MỌI
# workflow + action composite dưới ``.github``. Đọc bằng YAML ⇒ thấy nguyên khối ``run: |`` nhiều dòng (CLAUDE.md §3: phép
# kiểm theo dòng không thấy lệnh nhiều dòng); biểu thức trải nhiều dòng cũng khớp (``re.S``).
# Codex lượt 7 (K3): cùng luật cho khoá ``with.script`` của BẤT KỲ bước nào (``appleboy/ssh-action`` chạy nó trên VPS production,
# ``actions/github-script`` chạy JS) — không chỉ khoá ``run``.

#: Biểu thức Actions trong một thân ``run:`` — kể cả trải NHIỀU dòng.
_BIEU_THUC_GH = re.compile(r"\$\{\{(.*?)\}\}", re.S)
#: Ngữ cảnh do người ngoài / người bấm cấp (tối thiểu theo giao việc): ``github.event`` (mọi nhánh — ``inputs``, ``pull_request``
#: title / body / head.ref, ``comment``, ``issue`` …; KHÔNG gồm ``github.event_name`` / ``github.event_path``), ``github.head_ref``,
#: ``inputs`` (workflow_dispatch / workflow_call / action composite), cả đối tượng ``github`` (``toJSON(github)``). Viết kiểu chỉ
#: số (``github['event']``) cũng tính. Tên ngữ cảnh và tên thuộc tính KHÔNG phân biệt hoa thường [SUY: theo ngữ nghĩa biểu thức
#: của Actions, chưa đo] ⇒ ``re.I`` (Codex lượt 7, K3 nợ: ``${{ GitHub.Event.pull_request.title }}`` lọt khi mẫu chỉ khớp chữ thường).
_NGU_CANH_NGOAI = (
    ("github.event", re.compile(r"\bgithub\s*(?:\.\s*event\b|\[\s*['\"]event['\"]\s*\])", re.I)),
    ("github.head_ref", re.compile(r"\bgithub\s*(?:\.\s*head_ref\b|\[\s*['\"]head_ref['\"]\s*\])", re.I)),
    ("inputs", re.compile(r"\binputs\b", re.I)),
    ("cả đối tượng github", re.compile(r"\bgithub\b(?!\s*[.\[])", re.I)),
)
#: ``env.X`` / ``env['X']`` trong biểu thức — theo về chỗ khai ``X`` (``env: X: ${{ github.event… }}`` rồi ``${{ env.X }}``).
#: Cũng không phân biệt hoa thường (``ENV.x``; tên khai so bằng chữ thường — ``_cac_env`` / ``_ngu_canh_ngoai``).
_THAM_CHIEU_ENV = re.compile(r"\benv\s*(?:\.\s*([A-Za-z_]\w*)|\[\s*['\"]([^'\"]+)['\"]\s*\])", re.I)


def _cac_khoi_ma(nut, duong: str = ""):
    """``(đường khoá, thân, là with.script)`` cho MỌI khối MÃ mà Actions thay chuỗi ``${{ … }}`` vào TRƯỚC khi nó chạy — khoá
    ``run`` mang chuỗi (bước của job, bước của action composite) VÀ khoá ``with.script`` mang chuỗi của BẤT KỲ bước nào
    (``appleboy/ssh-action`` — shell chạy trên VPS production; ``actions/github-script`` — JS; mọi action khác nhận mã qua ``script``:
    KHÔNG liệt kê tên action, hành động lạ có ``with.script`` cũng được quét). Tên input của action không phân biệt hoa thường
    [SUY: theo bộ chạy của Actions, chưa đo] ⇒ ``Script`` cũng tính. Thân nguyên khối (``run: |`` nhiều dòng là MỘT chuỗi).
    Lượt sửa Codex lượt 7 (K3): bản trước chỉ đọc khoá ``run``."""
    if isinstance(nut, dict):
        for k, v in nut.items():
            if k == "run" and isinstance(v, str):
                yield duong, v, False
                continue
            ten = "%s.%s" % (duong, k) if duong else str(k)
            if k == "with" and isinstance(v, dict):
                for ten_vao, gia_tri in v.items():
                    if str(ten_vao).lower() == "script" and isinstance(gia_tri, str):
                        yield "%s.%s" % (ten, ten_vao), gia_tri, True
            yield from _cac_khoi_ma(v, ten)
    elif isinstance(nut, list):
        for i, v in enumerate(nut):
            yield from _cac_khoi_ma(v, "%s[%d]" % (duong, i))


def _cac_env(nut, ra: dict | None = None) -> dict:
    """Tên (CHỮ THƯỜNG) ⇒ mọi giá trị khai ở MỌI khoá ``env:`` của một tệp (workflow / job / bước) — gộp theo tên, rộng tay
    (fail-closed: một tên khai bằng ngữ cảnh ngoài ở BẤT KỲ cấp nào là đủ để ``${{ env.X }}`` bị tính)."""
    ra = {} if ra is None else ra
    if isinstance(nut, dict):
        for k, v in nut.items():
            if k == "env" and isinstance(v, dict):
                for ten, gt in v.items():
                    ra.setdefault(str(ten).lower(), []).append(str(gt))
            _cac_env(v, ra)
    elif isinstance(nut, list):
        for v in nut:
            _cac_env(v, ra)
    return ra


def _ngu_canh_ngoai(bt: str, env: dict, da_xet: frozenset = frozenset()) -> list[str]:
    """Ngữ cảnh ngoài mà biểu thức ``bt`` (phần trong ``${{ }}``) chạm — trực tiếp, hoặc qua ``env.X`` khai bằng biểu thức chạm
    ngữ cảnh ngoài (theo tiếp ``env`` lồng ``env``; tên đã xét ⇒ dừng)."""
    ra = [ten for ten, mau in _NGU_CANH_NGOAI if mau.search(bt)]
    for m in _THAM_CHIEU_ENV.finditer(bt):
        ten_viet = m.group(1) or m.group(2)
        x = ten_viet.lower()
        if x in da_xet:
            continue
        for gt in env.get(x, []):
            for b in _BIEU_THUC_GH.findall(gt):
                ra += ["env.%s ← %s" % (ten_viet, n) for n in _ngu_canh_ngoai(b, env, da_xet | {x})]
    return ra


def _tep_workflow_va_action(goc: Path) -> list[Path]:
    gh = goc / ".github"
    return sorted(
        {*(gh / "workflows").glob("*.yml"), *(gh / "workflows").glob("*.yaml"), *gh.rglob("action.yml"), *gh.rglob("action.yaml")}
    )


def _run_noi_suy_ngu_canh_ngoai(goc: Path) -> tuple[list[str], list[str], int, int]:
    """``(vi phạm, tệp đã quét, số khối mã, số khối with.script)`` của một kho — khối mã = ``run:`` + ``with.script``
    (``_cac_khoi_ma``; số khối with.script là PHẦN của số khối mã). Vi phạm: biểu thức trong khối chạm ngữ cảnh ngoài
    (``_ngu_canh_ngoai``), hoặc ``${{`` không đóng (không phân tích được ⇒ không coi là sạch)."""
    vi_pham: list[str] = []
    tep: list[str] = []
    so_khoi = so_script = 0
    for p in _tep_workflow_va_action(goc):
        rel = p.relative_to(goc).as_posix()
        tep.append(rel)
        cay = yaml.safe_load(p.read_text(encoding="utf-8"))
        env = _cac_env(cay)
        for duong, than, la_script in _cac_khoi_ma(cay):
            so_khoi += 1
            so_script += la_script
            cac = list(_BIEU_THUC_GH.finditer(than))
            if than.count("${{") > len(cac):
                vi_pham.append("%s %s: `${{` không đóng — không phân tích được" % (rel, duong))
            for m in cac:
                ngu = _ngu_canh_ngoai(m.group(1), env)
                if ngu:
                    vi_pham.append(
                        "%s %s: ${{ %s }} — ngữ cảnh %s" % (rel, duong, " ".join(m.group(1).split()), ", ".join(ngu))
                    )
    return vi_pham, tep, so_khoi, so_script


def _kho_wf(tmp_path: Path, tep: dict) -> Path:
    for rel, nd in tep.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(nd, encoding="utf-8")
    return tmp_path


def _wf_mot_buoc(run: str, env: str = "") -> dict:
    """Kho giả: một workflow, một bước ``run: |`` (thân ``run`` nhiều dòng giữ nguyên), ``env`` (YAML thô) của bước nếu có."""
    d = "on: workflow_dispatch\njobs:\n  j:\n    runs-on: ubuntu-24.04\n    steps:\n      - name: x\n"
    if env:
        d += "        env:\n" + "".join("          %s\n" % dong for dong in env.splitlines())
    d += "        run: |\n" + "".join("          %s\n" % dong for dong in run.splitlines())
    return {".github/workflows/moi.yml": d}


def _wf_buoc_script(uses: str, script: str, env: str = "", ten_khoa: str = "script") -> dict:
    """Kho giả: một workflow, một bước ``uses:`` có ``with.<ten_khoa>`` = ``script`` (``script: |`` nhiều dòng giữ nguyên) —
    ``appleboy/ssh-action`` (shell chạy trên VPS) / ``actions/github-script`` (JS) — và ``env`` (YAML thô) của bước nếu có."""
    d = "on: workflow_dispatch\njobs:\n  j:\n    runs-on: ubuntu-24.04\n    steps:\n      - name: x\n        uses: %s\n" % uses
    if env:
        d += "        env:\n" + "".join("          %s\n" % dong for dong in env.splitlines())
    d += "        with:\n          host: example.invalid\n          %s: |\n" % ten_khoa
    d += "".join("            %s\n" % dong for dong in script.splitlines())
    return {".github/workflows/moi.yml": d}


def _buoc_plan_nightly() -> tuple[dict, dict]:
    """``(workflow nightly, bước id=plan của job inventory)``."""
    wf = yaml.safe_load(_WORKFLOW_NIGHTLY.read_text(encoding="utf-8"))
    buoc = [b for b in wf["jobs"]["inventory"]["steps"] if isinstance(b, dict) and b.get("id") == "plan"]
    assert len(buoc) == 1, "job inventory phải có ĐÚNG MỘT bước id=plan, thấy %d" % len(buoc)
    return wf, buoc[0]


def _chay_buoc_plan(tmp_path: Path, nhap: str):
    """Chạy THẬT thân bước ``plan`` bằng bash với ``SO_LAT_NHAP`` = ``nhap``; ``python`` là stub ghi đối số ra ``nhat-ky.txt``
    (và ghi ``[]`` vào tệp ``--out``). ``/tmp/`` của thân trỏ về ``tmp_path``. Trả ``(kết quả tiến trình, đường nhật ký)``."""
    wf, buoc = _buoc_plan_nightly()
    than = buoc["run"].replace("/tmp/", tmp_path.as_posix() + "/")
    gia = tmp_path / "bin"
    gia.mkdir()
    stub = gia / "python"
    stub.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$NHAT_KY\"\n"
        "while [ $# -gt 0 ]; do [ \"$1\" = --out ] && printf '[]' > \"$2\"; shift; done\nexit 0\n",
        encoding="utf-8",
        newline="\n",
    )
    stub.chmod(0o755)
    nhat_ky = tmp_path / "nhat-ky.txt"
    env = {
        **os.environ,
        "PATH": str(gia) + os.pathsep + os.environ.get("PATH", ""),
        "SO_LAT_NHAP": nhap,
        "SO_LAT_MAC_DINH": str(wf["env"]["SO_LAT_MAC_DINH"]),
        "GITHUB_OUTPUT": str(tmp_path / "github-output.txt"),
        "NHAT_KY": str(nhat_ky),
    }
    bash = shutil.which("bash")
    assert bash, "không có bash — không chạy được thân bước"
    kq = subprocess.run(
        [bash, "-c", than], cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=60
    )
    return kq, nhat_ky


class TestRunKhongNoiSuyNguCanhNgoai:
    def test_kho_that_khong_run_nao_noi_suy_ngu_canh_ngoai(self):
        """Kho thật: 0 vi phạm. Tiền đề: phép quét thấy cả workflow nightly lẫn ``backend-test.yml`` và có khối ``run:``."""
        vi_pham, tep, so_khoi, _ = _run_noi_suy_ngu_canh_ngoai(_GOC_REPO)
        assert {".github/workflows/nightly-backend-pytest.yml", ".github/workflows/backend-test.yml"} <= set(tep), tep
        assert so_khoi > 0, "không thấy khối run: nào — phép quét vô nghĩa"
        assert vi_pham == [], "thân `run:` / `with.script` nội suy ngữ cảnh ngoài — đưa giá trị vào qua `env:`:\n" + "\n".join(vi_pham)

    def test_kho_that_co_khoi_with_script_duoc_quet(self):
        """Tiền đề RIÊNG của khối ``with.script`` (Codex lượt 7, K3): kho thật có ``appleboy/ssh-action`` (``deploy.yml`` — shell chạy
        trên VPS production) và ``actions/github-script`` (``dependency-audit.yml``). Số khối ``run:`` > 0 không chứng minh phép quét
        THẤY chúng; thiếu ca này, bỏ hẳn nhánh ``with.script`` vẫn xanh ở ca kho thật (kho hiện 0 ``${{`` trong cả hai)."""
        _, _, _, so_script = _run_noi_suy_ngu_canh_ngoai(_GOC_REPO)
        assert so_script > 0, "không thấy khối with.script nào — phép quét bỏ sót ssh-action / github-script"

    @pytest.mark.parametrize(
        ("tep", "ky_vong"),
        [
            (_wf_mot_buoc("echo ${{ github.event.inputs.shards }}"), "— ngữ cảnh "),
            (_wf_mot_buoc('set -e\nSO="${{ inputs.so }}"\necho "$SO"'), "ngữ cảnh inputs"),
            (_wf_mot_buoc('echo "${{ github.event.pull_request.title }}"'), "ngữ cảnh github.event"),
            (_wf_mot_buoc('git checkout "${{ github.head_ref }}"'), "ngữ cảnh github.head_ref"),
            (_wf_mot_buoc("echo \"${{ github['event']['comment']['body'] }}\""), "ngữ cảnh github.event"),
            (_wf_mot_buoc("echo '${{ toJSON(github) }}'"), "ngữ cảnh cả đối tượng github"),
            (_wf_mot_buoc('echo "${{ env.TIEU_DE }}"', env="TIEU_DE: ${{ github.event.issue.title }}"), "env.TIEU_DE ← github.event"),
            (_wf_mot_buoc('set -e\necho "${{\n  inputs.so }}"'), "ngữ cảnh inputs"),
            (
                {
                    ".github/actions/a/action.yml": "runs:\n  using: composite\n  steps:\n    - shell: bash\n"
                    '      run: |\n        set -e\n        echo "${{ inputs.ten }}"\n'
                },
                "ngữ cảnh inputs",
            ),
            # Codex lượt 7 (K3, nợ): ``${{`` không đóng; tên ngữ cảnh / thuộc tính / biến env viết hoa thường lẫn lộn.
            (_wf_mot_buoc("echo ${{ matrix.x"), "không đóng"),
            (_wf_mot_buoc('echo "${{ GitHub.Event.pull_request.title }}"'), "ngữ cảnh github.event"),
            (_wf_mot_buoc('git checkout "${{ GitHub.Head_Ref }}"'), "ngữ cảnh github.head_ref"),
            (_wf_mot_buoc('echo "${{ INPUTS.so }}"'), "ngữ cảnh inputs"),
            (_wf_mot_buoc("echo '${{ toJSON(GitHub) }}'"), "ngữ cảnh cả đối tượng github"),
            (_wf_mot_buoc('echo "${{ ENV.TIEU_DE }}"', env="TIEU_DE: ${{ github.event.issue.title }}"), "env.TIEU_DE ← github.event"),
            (_wf_mot_buoc('echo "${{ env.tieu_de }}"', env="TIEU_DE: ${{ github.event.issue.title }}"), "env.tieu_de ← github.event"),
        ],
        ids=[
            "kich-ban-codex-mot-dong", "run-nhieu-dong-bieu-thuc-dong-sau", "github-event-tieu-de-pr", "github-head-ref",
            "viet-kieu-chi-so", "toJSON-ca-doi-tuong-github", "env-gian-tiep", "bieu-thuc-nhieu-dong", "action-composite",
            "khong-dong-bieu-thuc", "viet-hoa-github-event", "viet-hoa-head-ref", "viet-hoa-inputs", "viet-hoa-ca-doi-tuong-github",
            "viet-hoa-tham-chieu-env", "ten-env-khac-hoa-thuong",
        ],
    )
    def test_ngu_canh_ngoai_trong_run_bi_bat(self, tmp_path, tep, ky_vong):
        """Mỗi ca MỘT đường: dòng đơn (kịch bản Codex — đúng dòng nightly cũ; chạm cả ``github.event`` lẫn ``inputs`` nên chỉ
        đòi CÓ vi phạm), dòng thứ hai của ``run: |``, ``github.event``
        không qua ``inputs``, ``github.head_ref``, viết kiểu chỉ số, cả đối tượng ``github``, ``env.X`` gián tiếp, biểu thức trải
        nhiều dòng, action composite."""
        vi_pham, _, so_khoi, _ = _run_noi_suy_ngu_canh_ngoai(_kho_wf(tmp_path, tep))
        assert so_khoi == 1, "tiền đề: kho giả có đúng một khối run:"
        assert any(ky_vong in x for x in vi_pham), vi_pham

    @pytest.mark.parametrize(
        ("tep", "ky_vong"),
        [
            (
                _wf_buoc_script("appleboy/ssh-action@v1", 'cd /srv\necho "${{ github.event.inputs.x }}"'),
                "ngữ cảnh github.event",
            ),
            (
                _wf_buoc_script("actions/github-script@v7", 'const x = "${{ inputs.x }}";\ncore.info(x);'),
                "ngữ cảnh inputs",
            ),
            (_wf_buoc_script("to-chuc-la/action-la@v1", 'echo "${{ github.head_ref }}"'), "ngữ cảnh github.head_ref"),
            (
                _wf_buoc_script("appleboy/ssh-action@v1", 'echo "${{ github.event.pull_request.title }}"', ten_khoa="Script"),
                "ngữ cảnh github.event",
            ),
        ],
        ids=["ssh-action-github-event-inputs", "github-script-inputs", "action-la-co-with-script", "ten-input-viet-hoa"],
    )
    def test_ngu_canh_ngoai_trong_with_script_bi_bat(self, tmp_path, tep, ky_vong):
        """Codex lượt 7 (K3): ``with: script:`` cũng là mã mà Actions thay chuỗi vào TRƯỚC khi chạy — ``appleboy/ssh-action`` chạy
        nó trên VPS production, ``actions/github-script`` chạy JS. Mỗi ca MỘT đường: ssh-action + ``github.event.inputs`` (kịch bản
        Codex), github-script + ``inputs``, MỘT action chưa từng được kể tên (quét theo khoá ``with.script``, không theo tên
        action), tên input viết hoa (``Script``)."""
        vi_pham, _, so_khoi, so_script = _run_noi_suy_ngu_canh_ngoai(_kho_wf(tmp_path, tep))
        assert (so_khoi, so_script) == (1, 1), "tiền đề: kho giả có đúng một khối mã và nó là with.script"
        assert any(".with." in x and ky_vong in x for x in vi_pham), vi_pham

    def test_with_script_qua_env_khong_bi_bat_nham(self, tmp_path):
        """Đúng cách: input đi qua ``env:`` của bước (``envs:`` của ssh-action chuyển nó sang shell VPS) rồi đọc ``$SO_NHAP`` trong
        script; ``matrix`` / ``github.sha`` / ``github.event_name`` trong script không đỏ nhầm."""
        tep = _wf_buoc_script(
            "appleboy/ssh-action@v1",
            'echo "$SO_NHAP ${{ matrix.lat }} ${{ github.sha }} ${{ github.event_name }}"',
            env="SO_NHAP: ${{ github.event.inputs.so }}",
        )
        vi_pham, _, so_khoi, so_script = _run_noi_suy_ngu_canh_ngoai(_kho_wf(tmp_path, tep))
        assert (so_khoi, so_script) == (1, 1), "tiền đề: kho giả có đúng một khối mã và nó là with.script"
        assert vi_pham == []

    def test_ngu_canh_tinh_va_env_qua_bien_shell_khong_bi_bat_nham(self, tmp_path):
        """Không đỏ nhầm: ``matrix`` / ``needs`` / ``steps`` / ``env`` tĩnh / ``github.sha`` / ``github.event_name`` /
        ``github.event_path`` trong ``run:``; input đi qua ``env:`` rồi đọc ``"$X"`` (đúng cách sửa); ``github.event`` ở ``if:``."""
        run = (
            'echo "${{ matrix.lat }} ${{ needs.a.result }} ${{ steps.b.outputs.c }} ${{ env.BO_QUA }}"\n'
            'echo "${{ github.sha }} ${{ github.event_name }} ${{ github.event_path }}"\n'
            'echo "$SO_NHAP"'
        )
        tep = _wf_mot_buoc(run, env="BO_QUA: --ignore-glob=x\nSO_NHAP: ${{ github.event.inputs.so }}")
        tep[".github/workflows/moi.yml"] = tep[".github/workflows/moi.yml"].replace(
            "      - name: x\n", "      - name: x\n        if: github.event.inputs.so != ''\n"
        )
        vi_pham, _, so_khoi, _ = _run_noi_suy_ngu_canh_ngoai(_kho_wf(tmp_path, tep))
        assert so_khoi == 1, "tiền đề: kho giả có đúng một khối run:"
        assert vi_pham == []

    def test_buoc_plan_nightly_nhan_input_qua_env(self):
        """WIRING của bản sửa: input ``shards`` vào ĐÚNG ``env.SO_LAT_NHAP`` của bước ``plan``; thân đọc ``SO_LAT_NHAP``."""
        _, buoc = _buoc_plan_nightly()
        assert (buoc.get("env") or {}).get("SO_LAT_NHAP") == "${{ github.event.inputs.shards }}"
        assert "SO_LAT_NHAP" in buoc["run"] and "${{" not in buoc["run"]

    @pytest.mark.parametrize(
        ("nhap", "mong"),
        [("", None), ("1", "1"), ("5", "5"), ("256", "256"), ("007", "007")],
        ids=["rong-mac-dinh", "can-duoi-1", "5", "256", "so-0-dau"],
    )
    def test_buoc_plan_input_hop_le_giu_hanh_vi_cu(self, tmp_path, nhap, mong):
        """Giá trị hợp lệ / rỗng: hành vi KHÔNG đổi — rỗng ⇒ ``SO_LAT_MAC_DINH``; số ⇒ ``--shards <số>`` nguyên văn (``007``
        vẫn tới ``plan`` như trước, ``int()`` của nó đọc là 7)."""
        wf, _ = _buoc_plan_nightly()
        kq, nhat_ky = _chay_buoc_plan(tmp_path, nhap)
        assert kq.returncode == 0, kq.stdout + kq.stderr
        doi_so = nhat_ky.read_text(encoding="utf-8").split("\n")
        assert doi_so[doi_so.index("--shards") + 1] == (mong or str(wf["env"]["SO_LAT_MAC_DINH"])), doi_so

    @pytest.mark.parametrize(
        "nhap",
        ["0", "257", "1000", "abc", "-3", "1 2", "$(touch PWNED)", "1;touch PWNED", "x[$(touch PWNED)]", " 5", "5\n", "5\n6"],
        ids=[
            "khong", "qua-tran", "bon-chu-so", "chu", "am", "khoang-trang", "thay-lenh", "cham-phay", "so-hoc-chi-so",
            "khoang-trang-dau", "xuong-dong-cuoi", "xuong-dong-giua",
        ],
    )
    def test_buoc_plan_input_la_bi_tu_choi_truoc_khi_goi_python(self, tmp_path, nhap):
        """Giá trị lạ ⇒ thoát 1 với câu báo, KHÔNG gọi ``python``, KHÔNG chạy lệnh nhúng (không có tệp ``PWNED``). Ca
        ``so-hoc-chi-so``: so sánh số kiểu số học (``(( ))`` / ``[[ -lt ]]``) chạy lệnh trong chỉ số mảng ``x[$(…)]`` — kiểm chữ
        số phải đứng TRƯỚC, và phép so dùng ``[ … ]``. Ba ca cuối (Codex lượt 7): ``=~`` của bash so CẢ chuỗi, không theo dòng —
        khoảng trắng đầu, xuống dòng cuối / giữa đều bị từ chối (kiểm theo dòng bằng ``grep -E`` sẽ để ``5⏎6`` lọt)."""
        kq, nhat_ky = _chay_buoc_plan(tmp_path, nhap)
        assert kq.returncode == 1, (kq.returncode, kq.stdout, kq.stderr)
        assert "input shards không hợp lệ" in kq.stdout, kq.stdout + kq.stderr
        assert not nhat_ky.exists(), "python bị gọi với input lạ: %r" % nhat_ky.read_text(encoding="utf-8")
        assert not (tmp_path / "PWNED").exists(), "lệnh nhúng trong input đã CHẠY"


# ---------------------------------------------------------------------------
# Lệnh ``weights`` — dựng lại bảng từ junit-xml
# ---------------------------------------------------------------------------

_SHA_MAU = "11be1df4fcb211dc7a9e465d983989ba6d150c5e"


def _ghi_junit(duong: Path, cac_ca):
    """``cac_ca`` = [(classname, time)] hoặc [(classname, time, name)]; ``time`` là ``None`` thì bỏ thuộc tính.

    ``name`` mặc định = ``test_<tên tệp>_<số thứ tự>`` — MỖI ca một tên riêng, như junit thật của pytest (không lượt nào lặp
    cặp ``(classname, name)``; ``weights`` từ chối cặp lặp, nợ Codex K4 17-12-2026). Trước đó mọi ca đều tên ``test_x``
    nên cùng classname là trùng cặp — hợp lệ với công cụ cũ, bất hợp lệ với luật kiểm trùng."""
    duong.parent.mkdir(parents=True, exist_ok=True)
    dong = ['<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
            '<testsuite name="pytest">']
    for thu_tu, ca in enumerate(cac_ca):
        classname, thoi_gian = ca[0], ca[1]
        ten_ca = ca[2] if len(ca) > 2 else "test_%s_%d" % (duong.stem, thu_tu)
        thuoc_tinh = "" if thoi_gian is None else ' time="%s"' % thoi_gian
        dong.append('<testcase classname="%s" name="%s"%s />' % (classname, ten_ca, thuoc_tinh))
    dong.append("</testsuite></testsuites>")
    duong.write_text("".join(dong), encoding="utf-8")


def _chay_weights(inv, thu_muc_junit, ra, **ghi_de):
    kw = dict(junit_dir=str(thu_muc_junit), out=str(ra), run=46324485615,
              sha=_SHA_MAU, ngay="2026-11-29")
    kw.update(ghi_de)
    return inv.lenh_weights(_args(inv, "weights", **kw))


def _doc_giay(inv, ra):
    giay, _ = inv.doc_trong_so(str(ra))
    return giay


class TestLenhWeights:
    def test_tong_giay_lam_tron_len_theo_tep(self, inv, tmp_path):
        """Cộng ``time`` của MỌI testcase cùng tệp (qua cả hai junit), RỒI làm tròn
        lên: a = 0,4+0,35+2,0 = 2,75 → 3 · c = 1,5+1,5 = 3,0 → 3 (số nguyên đúng thì
        KHÔNG +1) · d = 0,001 → 1 · e = 5,001 → 6. Làm tròn xuống / gần nhất /
        tròn từng ca rồi mới cộng đều ra số khác."""
        _ghi_junit(tmp_path / "j" / "junit-shard-01" / "junit-shard-01.xml", [
            ("tests.api.test_a", "0.4"), ("tests.api.test_a", "0.35"),
            ("tests.unit.test_c", "1.5"), ("tests.unit.test_c", "1.5"),
        ])
        _ghi_junit(tmp_path / "j" / "junit-shard-02" / "junit-shard-02.xml", [
            ("tests.api.test_a", "2.0"),
            ("tests.unit.test_d", "0.001"),
            ("tests.unit.test_e", "5.001"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0
        assert _doc_giay(inv, ra) == {
            "tests/api/test_a.py": 3.0,
            "tests/unit/test_c.py": 3.0,
            "tests/unit/test_d.py": 1.0,
            "tests/unit/test_e.py": 6.0,
        }

    def test_tong_dung_so_nguyen_khong_bi_float_day_len_them_1(self, inv, tmp_path):
        """0,1+1,1+0,35+0,45 = 2 đúng, nhưng cộng ``float`` ra 2,0000000000000004 ⇒
        làm tròn lên thành 3. Phải cộng bằng số nguyên mili-giây."""
        _ghi_junit(tmp_path / "j" / "junit.xml", [
            ("tests.api.test_float", "0.1"), ("tests.api.test_float", "1.1"),
            ("tests.api.test_float", "0.35"), ("tests.api.test_float", "0.45"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0
        assert _doc_giay(inv, ra) == {"tests/api/test_float.py": 2.0}

    def test_tep_tong_0_giay_van_ra_1(self, inv, tmp_path):
        """Bảng cấm trọng số 0 ⇒ tệp toàn ca skip (0,000 s) phải ra tối thiểu 1."""
        _ghi_junit(tmp_path / "j" / "junit.xml", [
            ("tests.unit.test_skip", "0.000"), ("tests.unit.test_skip", "0.000"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0
        assert _doc_giay(inv, ra) == {"tests/unit/test_skip.py": 1.0}

    def test_classname_co_lop_va_lop_long_ve_dung_tep(self, inv, tmp_path):
        _ghi_junit(tmp_path / "j" / "junit.xml", [
            ("tests.api.test_a.TestX", "1.0"),
            ("tests.api.test_a.TestX.TestTrong", "1.0"),
            ("tests.unit.test_b", "1.0"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0
        assert _doc_giay(inv, ra) == {"tests/api/test_a.py": 2.0, "tests/unit/test_b.py": 1.0}

    def test_ghi_nguon_theo_doi_so_nguon(self, inv, tmp_path):
        _ghi_junit(tmp_path / "j" / "junit.xml", [("tests.unit.test_b", "1.0")])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra, run=777, sha="abcdef1", ngay="2026-12-02") == 0
        _, nguon = inv.doc_trong_so(str(ra))
        assert nguon == {"run": 777, "sha": "abcdef1", "ngay": "2026-12-02"}

    def test_ghi_so_ca_theo_tep_cong_qua_nhieu_junit(self, inv, tmp_path):
        """``ca`` = số ``testcase`` của từng TỆP (cộng qua cả hai junit, lớp lồng về
        đúng tệp), không phải số giây, không phải số classname khác nhau, không phải
        số junit. c = 2 ca nhưng 3 s; e = 1 ca nhưng 6 s; a = 3 ca trải trên 2 junit."""
        _ghi_junit(tmp_path / "j" / "junit-shard-01" / "junit-shard-01.xml", [
            ("tests.api.test_a", "0.4"), ("tests.api.test_a.TestX", "0.35"),
            ("tests.unit.test_c", "1.5"), ("tests.unit.test_c", "1.5"),
        ])
        _ghi_junit(tmp_path / "j" / "junit-shard-02" / "junit-shard-02.xml", [
            ("tests.api.test_a", "2.0"),
            ("tests.unit.test_d", "0.001"),
            ("tests.unit.test_e.TestY.TestZ", "5.001"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0
        assert inv.doc_bang_trong_so(str(ra)).so_ca == {
            "tests/api/test_a.py": 3,
            "tests/unit/test_c.py": 2,
            "tests/unit/test_d.py": 1,
            "tests/unit/test_e.py": 1,
        }

    def test_dau_ra_chuan_tac_khong_phu_thuoc_hat_bam_va_thu_tu_xml(self, inv, tmp_path):
        """Bảng được COMMIT và so diff giữa hai lần nạp: cùng junit ⇒ cùng từng
        byte, khoá sắp xếp. Chạy tiến trình riêng để bắt cả lỗi duyệt ``set``."""
        cac_ca = [("tests.api.test_%s" % c, "1.5") for c in "lkjihgfedcba"]  # NGƯỢC thứ tự chữ
        _ghi_junit(tmp_path / "j" / "junit.xml", cac_ca)
        byte_ra = []
        for hat in ("1", "2", "3"):
            ra = tmp_path / ("w_%s.json" % hat)
            kq = subprocess.run(
                [sys.executable, str(_SCRIPT), "weights", "--junit-dir", str(tmp_path / "j"),
                 "--out", str(ra), "--run", "46324485615", "--sha", _SHA_MAU,
                 "--ngay", "2026-11-29"],
                env=dict(os.environ, PYTHONHASHSEED=hat),
                capture_output=True, text=True, encoding="utf-8",
            )
            assert kq.returncode == 0, kq.stderr
            byte_ra.append(ra.read_bytes())
        assert len(set(byte_ra)) == 1, "dau ra doi theo hat bam"
        khoa = list(json.loads(byte_ra[0].decode("utf-8"))["giay"])
        assert khoa == sorted(khoa), "khoa khong sap xep: %r" % khoa

    @pytest.mark.parametrize("kieu", [
        "thieu-thu-muc-junit", "thu-muc-khong-co-xml", "xml-hong", "xml-khong-co-testcase",
        "classname-ngoai-tests", "classname-rong", "time-am", "time-nan", "time-thieu",
        "sha-xau", "ngay-sai-dang", "ngay-khong-ton-tai", "run-khong-duong",
        "khong-ghi-duoc-dau-ra",
    ])
    def test_dau_vao_xau_thi_weights_thoat_khac_0(self, inv, tmp_path, kieu):
        """Mỗi kiểu hỏng đúng MỘT chỗ. Ghi một bảng THIẾU rồi báo xong là cách để
        nightly lặng lẽ chia sai từ đó về sau."""
        thu_muc = tmp_path / "j"
        ca_tot = [("tests.api.test_a", "1.0")]
        ra = tmp_path / "w.json"
        ghi_de = {}
        if kieu == "thieu-thu-muc-junit":
            pass  # chưa tạo thu_muc
        elif kieu == "thu-muc-khong-co-xml":
            thu_muc.mkdir()
        elif kieu == "xml-hong":
            # Một junit LÀNH + một junit hỏng (lát bị cắt giữa chừng): nuốt lỗi và
            # dựng bảng từ phần còn lại ra một bảng THIẾU tệp mà trông vẫn hợp lệ.
            _ghi_junit(thu_muc / "lanh.xml", ca_tot)
            (thu_muc / "hong.xml").write_text("<testsuite><testcase", encoding="utf-8")
        elif kieu == "xml-khong-co-testcase":
            _ghi_junit(thu_muc / "junit.xml", [])
        elif kieu == "classname-ngoai-tests":
            _ghi_junit(thu_muc / "junit.xml", ca_tot + [("foo.bar", "1.0")])
        elif kieu == "classname-rong":
            _ghi_junit(thu_muc / "junit.xml", ca_tot + [("", "1.0")])
        elif kieu == "time-am":
            _ghi_junit(thu_muc / "junit.xml", ca_tot + [("tests.api.test_b", "-1")])
        elif kieu == "time-nan":
            _ghi_junit(thu_muc / "junit.xml", ca_tot + [("tests.api.test_b", "nan")])
        elif kieu == "time-thieu":
            _ghi_junit(thu_muc / "junit.xml", ca_tot + [("tests.api.test_b", None)])
        else:
            _ghi_junit(thu_muc / "junit.xml", ca_tot)
            if kieu == "sha-xau":
                ghi_de["sha"] = "xyz"
            elif kieu == "ngay-sai-dang":
                ghi_de["ngay"] = "02-12-2026"
            elif kieu == "ngay-khong-ton-tai":
                ghi_de["ngay"] = "2026-13-45"
            elif kieu == "run-khong-duong":
                ghi_de["run"] = 0
            elif kieu == "khong-ghi-duoc-dau-ra":
                ra = tmp_path / "khong_co_thu_muc" / "w.json"
        assert _chay_weights(inv, thu_muc, ra, **ghi_de) != 0

    def test_loi_thi_khong_dung_den_bang_cu(self, inv, tmp_path):
        """Lệnh hỏng không được cắt/ghi đè bảng đang có (mở ``'w'`` trước khi biết
        đầu vào hợp lệ là cắt trắng tệp)."""
        thu_muc = tmp_path / "j"
        thu_muc.mkdir()
        (thu_muc / "junit.xml").write_text("<testsuite><testcase", encoding="utf-8")
        ra = tmp_path / "w.json"
        ra.write_text("BANG CU\n", encoding="utf-8")
        assert _chay_weights(inv, thu_muc, ra) != 0
        assert ra.read_text(encoding="utf-8") == "BANG CU\n"

    def test_hai_ban_sao_cung_junit_thi_weights_tu_choi_va_khong_ghi_bang(self, inv, tmp_path, capsys):
        """Kiểm trùng ``(classname, name)`` (Codex K4 + E11, 17-12-2026): đặt HAI BẢN SAO của cùng một junit vào cùng
        thư mục ⇒ ``weights`` từ chối (thoát ≠ 0) và KHÔNG ghi bảng. Công cụ cũ thoát 0 và ghi một bảng GẤP ĐÔI giây và số
        ca mà không báo gì (E11: 36.962 ca, 75.889 s trên junit thật). Hai bản nằm ở HAI TỆP khác nhau — kiểm trùng chỉ
        trong một tệp thì không thấy. Thông báo phải nêu SỐ ca trùng (3), để đỏ đúng lý do chứ không vì lỗi khác."""
        goc = tmp_path / "j" / "luot-1" / "junit.xml"
        _ghi_junit(goc, [
            ("tests.api.test_a", "1.0"), ("tests.api.test_a.TestX", "2.0"), ("tests.unit.test_b", "3.0"),
        ])
        (tmp_path / "j" / "luot-2").mkdir()
        shutil.copy(goc, tmp_path / "j" / "luot-2" / "junit.xml")
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) != 0, "weights thoat 0 tren hai ban sao cung junit (bi cong doi)"
        assert not ra.exists(), "weights da ghi bang tu junit bi cong doi"
        assert re.search(r"\b3 ca \(classname, name\)", capsys.readouterr().err), "thong bao khong neu so ca trung"

    def test_mot_ban_junit_trung_ten_khac_classname_hoac_trung_classname_khac_ten_van_dat(self, inv, tmp_path):
        """Đối chứng dương của ca trên: MỘT bản junit, trong đó cùng ``name`` ở hai classname khác nhau
        (``test_mot``) và cùng classname với hai ``name`` khác nhau (``test_a`` có ``test_mot`` / ``test_hai``) ⇒ KHÔNG
        phải ca trùng, ``weights`` thoát 0 và ghi bảng. Đây là hình dạng của junit thật (tên ``test_*`` lặp ở nhiều lớp /
        tệp). Kiểm trùng chỉ theo ``name`` hoặc chỉ theo ``classname`` sẽ đỏ ở đây."""
        _ghi_junit(tmp_path / "j" / "junit.xml", [
            ("tests.api.test_a", "1.0", "test_mot"),
            ("tests.api.test_a", "2.0", "test_hai"),
            ("tests.unit.test_b", "3.0", "test_mot"),
        ])
        ra = tmp_path / "w.json"
        assert _chay_weights(inv, tmp_path / "j", ra) == 0, "weights tu choi mot junit KHONG trung (name lap khac classname)"
        assert _doc_giay(inv, ra) == {"tests/api/test_a.py": 3.0, "tests/unit/test_b.py": 3.0}
