"""Kiểm ngược: gỡ TỪNG điều kiện trong mã, chạy đúng những ca đã khai là phải bắt được nó, đòi mọi ca ấy ĐỎ.

Bản phá khai ở ``ban_<nhóm>.py`` cạnh tệp này: ``CA_MOI`` là tệp ca, ``BAN_PHA`` là tên → (tệp mã, [(cũ, mới)], ca).
Chỉ chạy ở nơi dùng một lần: container (chép thư mục này vào ``Backend_FastAPI/pha``) hoặc nhánh tạm ``ci/bien-the-*``
trên GitHub (chép vào ``Backend_FastAPI/tests/pha`` vì workflow chọn ca chỉ nhận tệp dưới ``tests/``). KHÔNG gộp.

    bash ban-pha.sh <bản sao> <tên>  &&  cp -r pha <bản phá>/Backend_FastAPI/pha
    bash be-song-song.sh <bản phá> <thư mục log> <tệp phần…>     # mỗi dòng: pha/test_pha.py::test_ban_pha[<nhóm>-<tên>]
    gh workflow run ci-chon-ca.yml --ref ci/bien-the-… -f ca="tests/pha/test_pha.py::test_ban_pha[<nhóm>-<tên>] …"
"""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

DAY = Path(__file__).resolve().parent
GOC = next(cha for cha in DAY.parents if (cha / "pytest.ini").is_file())


def _nap(tep: Path):
    khai = importlib.util.spec_from_file_location(tep.stem, tep)
    mo_dun = importlib.util.module_from_spec(khai)
    khai.loader.exec_module(mo_dun)
    return mo_dun


NHOM = {tep.stem.removeprefix("ban_"): _nap(tep) for tep in sorted(DAY.glob("ban_*.py"))}
BAN_PHA = {f"{nhom}-{ten}": (nhom, ten) for nhom, m in NHOM.items() for ten in m.BAN_PHA}
BANG = "test_bang_ca_lich_su"  # một ca gồm nhiều dòng, mỗi dòng sai in một dòng "[tên] …"


def _chay(ca_moi: str, ca=()):
    """Trả ``({ca đỏ: lý do}, câu tổng)``. ``ca`` rỗng thì chạy cả tệp."""
    chon = sorted({ten.split("[")[0] if ten.startswith(BANG) else ten for ten in ca})
    kq = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--timeout=120", "-q", "--tb=short", "-rfE",
         *([f"{ca_moi}::{ten}" for ten in chon] or [ca_moi])],
        cwd=GOC, capture_output=True, text=True, errors="replace",
        env={**os.environ, "COLUMNS": "400"},  # hẹp thì pytest bỏ mất lý do đỏ
    )
    do = {
        ten: ly_do for ten, ly_do in
        re.findall(r"^(?:FAILED|ERROR) \S+?::(.+?)(?: - (.*))?$", kq.stdout, re.M)
    }
    for dong, noi in re.findall(r"^E\s+(?:AssertionError: )?\[(\w+)\] (.+)$", kq.stdout, re.M):
        do.setdefault(f"{BANG}[{dong}]", noi)
    tong = re.findall(r"^=+ (.*(?:passed|failed|error).*) =+$", kq.stdout, re.M)
    return do, (tong or [kq.stdout[-2500:] + kq.stderr[-2500:]])[-1]


@pytest.fixture(autouse=True)
def _in_ca_phep_dat(capfd):
    yield
    ra = capfd.readouterr().out
    with capfd.disabled():
        print(ra, flush=True)


@pytest.mark.timeout(600)
@pytest.mark.parametrize("nhom", list(NHOM))
def test_nguyen_ban_phai_xanh(nhom):
    do, tong = _chay(NHOM[nhom].CA_MOI)
    print(f"\n### NGUYÊN BẢN {nhom} · {tong}")
    assert not do and "passed" in tong, do


@pytest.mark.timeout(600)
@pytest.mark.parametrize("ma", list(BAN_PHA))
def test_ban_pha(ma):
    nhom, ten = BAN_PHA[ma]
    tep, cap, phai_do = NHOM[nhom].BAN_PHA[ten]
    p = GOC / tep
    goc = p.read_bytes()
    chu = goc.decode("utf-8")
    for cu_, moi_ in cap:
        assert chu.count(cu_) == 1, (ma, chu.count(cu_), cu_)
        chu = chu.replace(cu_, moi_)
    try:
        p.write_bytes(chu.encode("utf-8"))
        assert p.read_bytes() != goc, "CHƯA PHÁ"
        do, tong = _chay(NHOM[nhom].CA_MOI, phai_do)
    finally:
        p.write_bytes(goc)
    assert p.read_bytes() == goc
    print(f"\n### {ma} · {tong}")
    for ca, ly_do in sorted(do.items()):
        if ca != BANG:
            print(f"   {'  ' if ca in phai_do else '+ '}{ca} · {ly_do[:170]}")
    thieu = phai_do - set(do)
    assert not thieu, f"KHÔNG ĐỎ: {thieu}"
