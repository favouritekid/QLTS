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
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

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


# Bảng hợp lệ nhỏ phủ HAI trong năm tệp của KIEM_KE; ``%s`` là chỗ chèn đúng MỘT
# thành viên phụ để mỗi ca hỏng chỉ vi phạm đúng một điều.
_BANG_GOC = '{"giay": {"tests/api/test_a.py": 10, "tests/unit/test_c.py": 5%s}}'


def _bang(them: str) -> str:
    return _BANG_GOC % them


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
        tep_ts.write_text(json.dumps({"giay": giay}), encoding="utf-8")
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
            pytest.param('{"nguon": {"run": 1}, "tests/api/test_a.py": 10}', id="thieu-khoa-giay"),
            pytest.param("[]", id="goc-la-mang"),
            pytest.param('{"giay": ["tests/api/test_a.py"]}', id="giay-la-mang"),
            pytest.param('{"giay": {}}', id="giay-rong"),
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
            pytest.param('{"giay": {"tests/api/test_a.py": 10, "tests/api/test_a.py": 20}}',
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
        rc, _ = _dung_plan(inv, tmp_path, '{"giay": {"tests/api/test_khac_hoan_toan.py": 10}}')
        assert rc != 0

    def test_loi_bao_noi_ro_khoa_hong(self, inv, tmp_path, capsys):
        _dung_plan(inv, tmp_path, _bang(', "tests/api/test_b.py": -3'))
        loi = capsys.readouterr().err
        assert "tests/api/test_b.py" in loi, "loi khong chi ra khoa hong: %r" % loi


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
        tep_ts.write_text(json.dumps({"giay": giay}), encoding="utf-8")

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
        xuoi = json.dumps({"giay": dict(sorted(giay.items()))})
        nguoc = json.dumps({"giay": dict(sorted(giay.items(), reverse=True))})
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
# Lệnh ``weights`` — dựng lại bảng từ junit-xml
# ---------------------------------------------------------------------------

_SHA_MAU = "11be1df4fcb211dc7a9e465d983989ba6d150c5e"


def _ghi_junit(duong: Path, cac_ca):
    """``cac_ca`` = [(classname, time)]; ``time`` là ``None`` thì bỏ thuộc tính."""
    duong.parent.mkdir(parents=True, exist_ok=True)
    dong = ['<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
            '<testsuite name="pytest">']
    for classname, thoi_gian in cac_ca:
        thuoc_tinh = "" if thoi_gian is None else ' time="%s"' % thoi_gian
        dong.append('<testcase classname="%s" name="test_x"%s />' % (classname, thuoc_tinh))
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
