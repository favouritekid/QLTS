# -*- coding: utf-8 -*-
"""Hợp đồng tài sản rollback: mọi image runtime bị build ghi đè phải được GHIM trước.

Nợ mà tệp này khoá lại (đo 23-09-2026 trên production):

* `deploy.sh` chạy ``compose build`` KHÔNG liệt kê service ⇒ nó dựng **5** image
  runtime (4 app + nginx), nhưng danh sách ghim tài sản là một **hằng chép tay**
  chỉ có 4. Trên VPS: ``qlts-nginx`` có **đúng một** tag (``local``), và ảnh đang
  phục vụ có **đúng một** RepoTag. Build kế tiếp cướp tên ấy ⇒ ảnh cũ thành
  dangling ⇒ **không còn đường lùi cho nginx**.
* Lô thay đổi chính cơ chế áp nginx (#647) lại là lô duy nhất chạm đúng thứ
  không có tài sản rollback.

⚠️ VÌ SAO KHÔNG ĐỌC ``docker-compose.yml`` BẰNG grep/awk

Service ``nginx`` lấy ``build:`` qua **YAML anchor** (``<<: *nginx-base``), nên
mọi phép đọc VĂN BẢN đều không thấy nó — đúng cách mà bất đối xứng này lọt qua
nhiều tháng. Tệp này dùng ``yaml.safe_load``, vốn tự giải merge key.

⚠️ NHÓM THEO ẢNH, KHÔNG THEO SERVICE

``nginx``, ``nginx-bootstrap``, ``nginx-candidate`` dùng CHUNG ``qlts-nginx:local``.
Ghim theo service sẽ đi tìm hai ảnh không tồn tại. Đại diện của mỗi ảnh là
service có profile rỗng hoặc chứa ``production`` — hai service kia chỉ sống
trong lúc áp cấu hình nên không có container để đọc image ID.
"""

from __future__ import annotations

import collections
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml

_GOC = pathlib.Path(__file__).resolve().parents[3]
DUONG_COMPOSE = _GOC / "docker-compose.yml"
DUONG_ROLLBACK = _GOC / "docker-compose.rollback.yml"
DUONG_DEPLOY = _GOC / "scripts" / "deploy.sh"
DUONG_PREFLIGHT = _GOC / "scripts" / "rollback-preflight.sh"
DUONG_NGINX_APPLY = _GOC / "scripts" / "nginx-apply.sh"
DUONG_RUNBOOK = _GOC / "Documents" / "ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md"

#: Bỏ mọi đoạn nằm trong nháy đơn hoặc nháy kép.
_TRONG_NHAY = re.compile(r"'[^']*'|\"[^\"]*\"")


def _doc(d: pathlib.Path) -> str:
    return d.read_text(encoding="utf-8")


def _bo_nhay(dong: str) -> str:
    """Bỏ phần trong nháy rồi bỏ chú thích cuối dòng.

    Bài học ``_GIT_VIET_LAI_CAY``: một guard từng khớp trúng chữ nằm trong DÒNG
    THÔNG BÁO thay vì dòng lệnh, nên nó xoá hiệu lực của chính cổng đứng trên.
    Hỏi trên phần đã bóc nháy mới là hỏi về LỆNH.
    """
    return _TRONG_NHAY.sub(" ", dong).split("#", 1)[0]


#: Đường tới `bash`. Khai Ở ĐÂY chứ không ở cuối tệp: decorator `skipif`
#: được định giá lúc DỰNG CLASS, nên một biến khai sau class dùng nó sẽ
#: `NameError` ngay lúc thu thập — cả tệp không chạy ca nào.
_BASH = shutil.which("bash")


@pytest.fixture(scope="module")
def dich_vu_bi_build() -> list[str]:
    """Đại diện (theo ẢNH) của mọi service mà ``compose build`` sẽ dựng lại.

    ⚠️ Gom theo TÊN ẢNH là **chưa đủ**. Hai service dùng chung một tag nhưng có
    cấu hình ``build`` KHÁC nhau thì phép gom che mất một image: ta ghim đại diện
    của build A trong khi build B mới là thứ cuối cùng ghi đè tag ấy. Nên khoá
    gom là cặp ``(ảnh, build đã chuẩn hoá)``, và một ảnh ứng với >1 cấu hình
    build thì DỪNG chứ không chọn bừa.
    """
    sv = yaml.safe_load(_doc(DUONG_COMPOSE))["services"]
    theo_anh: dict[str, dict[str, list[tuple[str, list]]]] = collections.defaultdict(
        lambda: collections.defaultdict(list)
    )
    for ten, cau in sv.items():
        if not isinstance(cau, dict) or not cau.get("build"):
            continue
        anh = cau.get("image") or ten
        assert "${" not in anh, (
            "service %r có placeholder trong TÊN ẢNH (%r) — không biết ảnh thật là "
            "gì thì không ghim được." % (ten, anh)
        )
        khoa = json.dumps(cau["build"], sort_keys=True, default=str)
        theo_anh[anh][khoa].append((ten, cau.get("profiles") or []))
    ra = []
    for anh, nhom in theo_anh.items():
        assert len(nhom) == 1, (
            "ảnh %r được dựng bởi %d cấu hình `build` KHÁC nhau (%r). Ghim một đại "
            "diện sẽ che mất các build còn lại, và ảnh được ghim có thể là ảnh của "
            "build kia." % (anh, len(nhom), [t for ds in nhom.values() for t, _ in ds])
        )
        ds = next(iter(nhom.values()))
        dai_dien = [t for t, p in ds if not p or "production" in p]
        assert len(dai_dien) == 1, (
            "ảnh %r có %d đại diện thuộc profile production (%r) — không biết đọc "
            "image ID từ container nào." % (anh, len(dai_dien), dai_dien)
        )
        ra.append(dai_dien[0])
    return sorted(ra)


@pytest.fixture(scope="module")
def rollback_yml() -> dict:
    # `!reset` là thẻ riêng của Compose, `safe_load` không biết. Bỏ thẻ đi vì ở
    # đây ta chỉ cần BIẾT khoá `build` có mặt; giá trị của nó kiểm bằng văn bản.
    return yaml.safe_load(_doc(DUONG_ROLLBACK).replace("!reset ", ""))


def _vung_8_1() -> list[str]:
    tho = _doc(DUONG_RUNBOOK).replace("\r\n", "\n").split("\n")
    dau = next(i for i, l in enumerate(tho) if l.startswith("### 8.1."))
    cuoi = next(
        (i for i, l in enumerate(tho[dau + 1:], dau + 1) if l.startswith(("## ", "### "))),
        len(tho),
    )
    return tho[dau:cuoi]


def _nhanh_schema(nhan: str) -> str:
    """Trả thân nhánh v2 (nhan='v2') hoặc nhánh legacy v1 (nhan='v1')."""
    nguon = _doc(DUONG_PREFLIGHT)
    i = nguon.find('if [ "$SCHEMA" = "2" ]')
    assert i > 0, "rollback-preflight.sh không còn phân biệt schema-version"
    j = nguon.find("else", i)
    k = nguon.find("\nfi", j)
    assert 0 < j < k, "không đọc được cấu trúc if/else của nhánh schema"
    return nguon[i:j] if nhan == "v2" else nguon[j:k]


def _doan_tien_de_schema() -> str:
    """Đoạn `rollback-preflight.sh` từ ``mapfile -t DICH_VU`` tới TRƯỚC nhánh schema.

    Vì sao cần một lát cắt RIÊNG: ``_nhanh_schema`` cắt từ ``if [ "$SCHEMA" = "2" ]``
    trở xuống, nên **sàn số hàng service** — nằm ngay TRÊN dòng ấy — rơi ra ngoài
    mọi lát cắt đang có. Đó đúng là lý do không ca nào từng nhìn thấy nó.
    """
    nguon = _doc(DUONG_PREFLIGHT)
    i = nguon.index("mapfile -t DICH_VU")
    j = nguon.index('if [ "$SCHEMA" = "2" ]', i)
    assert i < j, "rollback-preflight.sh đổi thứ tự: sàn không còn đứng trước nhánh schema"
    return nguon[i:j]


# ===========================================================================
# 1. BẤT BIẾN GỐC: mọi ảnh bị build ghi đè đều có tài sản rollback
#    Kiểm ngược: gỡ `nginx:` khỏi docker-compose.rollback.yml ⇒ ca này đỏ.
# ===========================================================================


class TestMoiAnhBiBuildDeuCoTaiSan:
    def test_rollback_yml_phu_het_service_bi_build(self, dich_vu_bi_build, rollback_yml):
        """Ca DUY NHẤT cưỡng chế bất biến đầu bài; sáu ca sau là hệ quả.

        Nó bắt CẢ hai hướng hỏng: gỡ ``nginx`` khỏi bản ghim, VÀ thêm một
        service ``build:`` thứ sáu mà quên ghim nó.
        """
        co_ghim = set(rollback_yml.get("services") or {})
        thieu = sorted(set(dich_vu_bi_build) - co_ghim)
        assert not thieu, (
            "service %r bị `compose build` dựng lại nhưng KHÔNG có mục ghim ảnh "
            "trong docker-compose.rollback.yml. Build kế tiếp ghi đè tag của "
            "chúng, ảnh cũ mất tên duy nhất ⇒ không còn đường lùi." % thieu
        )

    def test_nginx_that_su_nam_trong_tap_bi_build(self, dich_vu_bi_build):
        """Tiền đề của ca trên: `nginx` rơi khỏi tập này thì ca kia vô nghĩa."""
        assert "nginx" in dich_vu_bi_build, (
            "nginx không còn trong tập service bị build — hoặc compose đã đổi, hoặc "
            "phép đọc YAML merge key đã hỏng. Kiểm lại trước khi tin màu xanh."
        )


# ===========================================================================
# 2. BẤT BIẾN: danh sách ghim DẪN XUẤT, không chép tay
# ===========================================================================


class TestDanhSachGhimDanXuat:
    def test_deploy_khong_con_hang_chep_tay(self):
        nguon = _doc(DUONG_DEPLOY)
        assert '_RA_DICH_VU="backend celery-worker celery-beat frontend"' not in nguon, (
            "deploy.sh quay lại danh sách service CHÉP TAY — đúng hình dạng đã để "
            "lọt nginx. Danh sách phải dẫn xuất từ model Compose."
        )

    def test_deploy_dan_xuat_tu_model_compose(self):
        nguon = _doc(DUONG_DEPLOY)
        assert "_ra_dan_xuat_dich_vu" in nguon, "deploy.sh thiếu hàm dẫn xuất danh sách"
        assert "--no-interpolate" in nguon and "--no-env-resolution" in nguon, (
            "phép dẫn xuất phải dùng CẢ `--no-interpolate` LẪN `--no-env-resolution`: "
            "`compose config` trần render env_file ra plaintext — tự tạo một bản sao "
            "secret production trên stdout."
        )
        assert "--format json" in nguon, "phải render JSON mới phân giải được YAML anchor"


# ===========================================================================
# 3. BẤT BIẾN: preflight đọc danh sách service TỪ MANIFEST
# ===========================================================================


class TestPreflightDocTuManifest:
    def test_khong_con_ban_chep_thu_hai(self):
        nguon = _doc(DUONG_PREFLIGHT)
        assert "DICH_VU=(backend celery-worker celery-beat frontend)" not in nguon, (
            "rollback-preflight.sh giữ lại bản CHÉP THỨ HAI của danh sách service. "
            "Hai bản chép của cùng một danh sách sẽ trôi khỏi nhau, và bản yếu hơn "
            "là bản còn sống."
        )

    def test_doc_dich_vu_tu_manifest(self):
        nguon = _doc(DUONG_PREFLIGHT)
        assert re.search(r"DICH_VU.*<\(awk[^\n]*MANIFEST", nguon), (
            "preflight phải đọc danh sách service từ chính bản kê của lượt deploy ấy"
        )

    def test_doi_chieu_ca_reference_lan_image_id(self):
        nguon = _doc(DUONG_PREFLIGHT)
        assert "REF_GHI" in nguon and '[ "$REF_GHI" = "$REF" ]' in nguon, (
            "preflight tính `REF` nhưng không so nó với cột reference của bản kê ⇒ "
            "một bản kê ghi TAG KHÁC vẫn qua sạch, và ta lùi bằng một tag không "
            "phải tag bản kê nói."
        )


# ===========================================================================
# 4. BẤT BIẾN: mỗi mục ghim đều gỡ `build:`
# ===========================================================================


class TestRollbackYmlGoBuild:
    def test_moi_service_deu_reset_build(self, rollback_yml):
        tho = _doc(DUONG_ROLLBACK).replace("\r\n", "\n")
        for ten in sorted(rollback_yml.get("services") or {}):
            khoi = re.search(
                r"^  %s:\n(?:    .*\n|\n)*" % re.escape(ten), tho, re.MULTILINE
            )
            assert khoi, "không đọc được khối service %r" % ten
            assert "build: !reset null" in khoi.group(0), (
                "docker-compose.rollback.yml: %r thiếu `build: !reset null` ⇒ `up` "
                "có thể DỰNG LẠI từ mã MỚI thay vì dùng ảnh đã ghim." % ten
            )

    def test_nginx_dung_bien_tag_chung(self, rollback_yml):
        anh = (rollback_yml["services"]["nginx"] or {}).get("image", "")
        assert "QLTS_ROLLBACK_TAG" in anh, (
            "mục nginx phải ghim theo cùng biến tag với bốn service kia, nếu không "
            "một lệnh rollback sẽ lùi bốn ảnh về mốc A và nginx về mốc B."
        )


# ===========================================================================
# 5. BẤT BIẾN: bản kê v2 THIẾU nginx ⇒ ĐỎ
# ===========================================================================


class TestManifestV2DoiNginx:
    def test_preflight_chan_v2_thieu_nginx(self):
        nhanh = _nhanh_schema("v2")
        assert "error" in nhanh and "nginx" in nhanh, (
            "nhánh v2 phải DỪNG (error) khi bản kê thiếu hàng nginx — cảnh báo là "
            "chưa đủ: v2 nghĩa là mọi image bị build ghi đè đều có tài sản."
        )


# ===========================================================================
# 6. BẤT BIẾN: bản kê v1 vẫn chạy được, NHƯNG phải cảnh báo rõ
# ===========================================================================


class TestManifestV1Legacy:
    def test_v1_khong_bi_chan(self):
        assert "error" not in _nhanh_schema("v1"), (
            "nhánh bản kê LEGACY (v1) gọi `error` ⇒ chặn hẳn. Làm thế là huỷ đường "
            "lùi của mọi mốc cũ — 10 bản kê hiện có trên production đều là v1."
        )

    def test_v1_phai_canh_bao_khong_co_image_rollback(self):
        nhanh = _nhanh_schema("v1")
        assert "warn" in nhanh, "nhánh v1 không cảnh báo gì cả"
        assert "KHÔNG có image rollback" in nhanh, (
            "cảnh báo v1 phải nói THẲNG là không có image rollback cho nginx. Một "
            "dòng cảnh báo mơ hồ để người trực tưởng vẫn còn đường lùi."
        )

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_san_hang_service_cua_ban_ke_legacy_van_la_bon(self, tmp_path):
        """Sàn của `rollback-preflight.sh` phải là 4 — nâng lên 5 là chặn ĐƯỜNG LÙI.

        Bản kê v1 có đúng BỐN hàng service ứng dụng và KHÔNG có `nginx`: lúc
        chúng được ghi, nginx chưa từng được ghim. Nâng sàn lên 5 sẽ từ chối hết
        những bản kê ấy ở diễn tập §5.4 và rollback §8.1 — mà **không lượt deploy
        nào đỏ**, vì deploy chỉ gọi preflight với bản kê v2 nó vừa sinh. CI xanh
        toàn tập trong khi đường lùi đã chết. Hỏng đúng lúc không còn thời gian
        điều tra.

        Sàn này nằm NGOÀI lát cắt của ``_nhanh_schema`` (xem ``_doan_tien_de_schema``),
        và không ca nào khác thi hành ``rollback-preflight.sh`` — mọi harness deploy
        đều thay nó bằng stub. Nên trước ca này nó hoàn toàn không được canh.

        Ca này KHÔNG phủ "bản kê CỤT phải bị chặn". Đó là bất biến khác
        (fail-closed trên bản kê hỏng); trộn vào đây thì màu đỏ không nói được
        đỏ vì gì.
        """
        tien_de = _doan_tien_de_schema()

        # --- (1) sàn phải còn, đúng toán tử, đúng con số ---------------------
        m = re.search(
            r'\[ "\$\{#DICH_VU\[@\]\}" (-[a-z]+) (\d+) \]\s*\|\| error',
            tien_de,
        )
        assert m, (
            "không còn phép kiểm số hàng service nào giữa `mapfile` và nhánh "
            "schema. Gỡ nó đi thì một bản kê cụt đi thẳng vào phần restore."
        )
        assert m.group(1) == "-ge", (
            "sàn dùng toán tử %s. Nó phải là một SÀN DƯỚI (`-ge`): bản kê v2 có "
            "năm hàng, v1 có bốn, và cả hai đều hợp lệ." % m.group(1)
        )
        assert m.group(2) == "4", (
            "sàn là %s, không phải 4. Bản kê LEGACY v1 có đúng bốn hàng service "
            "ứng dụng; mọi giá trị lớn hơn 4 từ chối hết chúng, và phép từ chối "
            "ấy chỉ nổ ở đường ROLLBACK chứ không ở đường deploy." % m.group(2)
        )

        # --- (2) tiền đề chỉ được có ĐÚNG MỘT ràng buộc: chính cái sàn -------
        # Tiền đề CÓ nhắc `nginx` một cách hợp lệ — vòng dò `_co_nginx`. Dò thì
        # được; ĐÒI thì không. Yêu cầu `nginx` là việc của nhánh v2: kéo nó lên
        # tiền đề thì bản kê v1 chết trước khi tới nhánh legacy, và
        # `test_v1_khong_bi_chan` vẫn XANH vì nhánh `else` không hề đổi.
        rang_buoc = re.findall(r"\|\| error", tien_de)
        assert len(rang_buoc) == 1, (
            "phần tiền đề (trước nhánh schema) có %d ràng buộc `|| error`, phải "
            "đúng 1 — chính cái sàn. Thêm ràng buộc ở đây là áp nó cho CẢ bản kê "
            "legacy v1, mà ca canh nhánh v1 sẽ không thấy." % len(rang_buoc)
        )
        assert "nginx" in _nhanh_schema("v2"), (
            "nhánh v2 không còn đòi hàng `nginx` — vậy thì không tầng nào đòi nữa."
        )

        # --- (3) chạy THẬT: bản kê v1 bốn hàng phải ĐI QUA --------------------
        tab = chr(9)
        hang = []
        for k, s in enumerate(("backend", "celery-beat", "celery-worker", "frontend")):
            hex64 = str(k % 10) * 64
            hang.append(
                tab.join((s, hex64, "sha256:" + hex64, "qlts-%s:pre-cccccccc" % s, "PENDING_DIGEST"))
            )
        # KHÔNG có dòng `# schema-version` ⇒ đúng hình dạng bản kê v1.
        ban_ke = tmp_path / "rollback_manifest_pre-cccccccc.txt"
        ban_ke.write_text(chr(10).join(hang) + chr(10), encoding="utf-8")

        kich_ban = tmp_path / "chay-tien-de.sh"
        kich_ban.write_text(
            "set -u\n"
            "error() { printf '%s\\n' \"$*\" >&2; exit 1; }\n"
            'MANIFEST="$1"\n'
            + tien_de
            + "\n"
            + "printf 'SO_HANG=%s\\n' \"${#DICH_VU[@]}\"\n",
            encoding="utf-8",
        )
        p = subprocess.run(
            [_BASH, str(kich_ban), str(ban_ke)], capture_output=True
        )
        err = p.stderr.decode("utf-8", "replace").strip()
        assert p.returncode == 0, (
            "bản kê LEGACY v1 bốn hàng bị TỪ CHỐI: %s\n"
            "Mọi mốc rollback cũ vừa mất đường lùi, và không lượt deploy nào sẽ "
            "báo cho ai biết." % (err or "(không có stderr)")
        )
        assert "SO_HANG=4" in p.stdout.decode("utf-8", "replace"), (
            "đoạn tiền đề không đọc ra đủ bốn hàng service từ bản kê v1"
        )


# ===========================================================================
# 7. BẤT BIẾN: rollback KHÔNG BAO GIỜ `up -d` chạm nginx
#    Chính khối `nginx:` trong rollback.yml tự sinh lối fail-open này.
# ===========================================================================


def _loi_goi_nginx_apply(lenh: str) -> list:
    """Mỗi lời GỌI ``nginx-apply.sh`` ở vị trí LỆNH của một đoạn (``_cac_doan_lenh`` — cùng chỗ tách với
    ``_goi_script_doi_anh``) ⇒ tập TÊN biến gán ngay trước lời gọi ấy (``QLTS_NGINX_ANH_GHIM=… bash scripts/nginx-apply.sh``).
    Nhắc tên script trong ``echo "… nginx-apply.sh …"`` KHÔNG phải gọi."""
    return [gan for gan, dau in _cac_doan_lenh(lenh) if re.search(r"(?:^|/)nginx-apply\.sh$", dau)]


class TestRollbackKhongUpNginxTran:
    """RUNBOOK §8.1 đọc qua bộ đọc lệnh CHUNG (``_lenh_noi_dong`` → ``_lenh_trong_khoi`` của test_nginx_template_packaging),
    không còn đọc từng dòng thô qua ``_bo_nhay`` (Codex rà nợ ``--no-deps`` lượt 3 K1, owner 08-12-2026 vá luôn): một vùng tài
    liệu chỉ MỘT bộ đọc (§7). Bản đọc từng dòng né được bằng ``up -d \\``↵``nginx`` (lệnh nối dòng), ``up --wait nginx``
    (không có chữ ``up -d``), ``ssh prod '… up -d nginx'`` (phần trong nháy bị xoá) và ``up -d`` trần (dòng không có chữ nginx).
    ``_bo_nhay`` còn lại CHỈ cho các guard đọc MÃ script (``_vung_8_1`` không còn dùng nó)."""

    def test_khong_lenh_up_nao_cham_nginx_trong_8_1(self):
        n = _nguon_chung()
        lenh = _lenh_noi_dong("\n".join(_vung_8_1()))
        # chống xanh rỗng: §8.1 có lệnh `docker compose … up` thật (mở băng backend) — bộ đọc mất nó ⇒ ca này phải đỏ
        assert any(n._doi_so_lenh_up(l) is not None for _, l in lenh), (
            "bộ đọc chung không thấy lệnh `docker compose … up` nào trong §8.1 — guard thành xanh rỗng"
        )
        xau = [(so, ly_do, l[:100]) for so, l in lenh if (ly_do := n._ly_do_up_cham_nginx(l))]
        assert not xau, (
            "§8.1 có lệnh `up` chạm nginx: %r\n"
            "nginx PHẢI đi qua `nginx-apply.sh` (candidate → G1 → nginx-verify → G2). "
            "Một `up` thẳng bỏ qua toàn bộ chuỗi ấy — và khối `nginx:` trong "
            "docker-compose.rollback.yml làm điều đó trở nên KHẢ THI." % xau
        )

    def test_8_1_van_goi_nginx_apply_voi_anh_ghim(self):
        goi = [g for _, l in _lenh_noi_dong("\n".join(_vung_8_1())) for g in _loi_goi_nginx_apply(l)]
        assert goi, "§8.1 không còn gọi nginx-apply.sh"
        assert any("QLTS_NGINX_ANH_GHIM" in g for g in goi), (
            "§8.1 gọi nginx-apply.sh mà KHÔNG truyền ảnh ghim ⇒ nó sẽ áp ảnh đang "
            "nằm trên tag `:local`, không phải ảnh của mốc đang lùi về."
        )

    def test_checkout_nginx_dung_truoc_lenh_ap_anh_ghim(self):
        """G1 so ảnh với cây `nginx/` HIỆN TẠI ⇒ thứ tự này là bắt buộc.

        ⚠️ Neo vào ĐÚNG lời gọi mang ``QLTS_NGINX_ANH_GHIM``, không vào lời gọi
        ``nginx-apply.sh`` đầu tiên: §8.1 mở đầu bằng một bước đóng băng lại
        bằng cấu hình HIỆN TẠI — bước ấy CỐ Ý đứng trước checkout, và neo vào nó
        sẽ đỏ ở đúng ca đang làm đúng. So theo SỐ DÒNG đầu lệnh của bộ đọc chung.
        """
        lenh = _lenh_noi_dong("\n".join(_vung_8_1()))
        i_co = next(
            (so for so, l in lenh if re.search(r"\bgit\s+checkout\b.*\s--\s+(?:\S+\s+)*nginx/?(?:\s|$)", l)),
            None,
        )
        i_ap = next(
            (so for so, l in lenh if any("QLTS_NGINX_ANH_GHIM" in g for g in _loi_goi_nginx_apply(l))),
            None,
        )
        assert i_co is not None, "§8.1 không còn `git checkout … -- nginx/`"
        assert i_ap is not None, (
            "§8.1 không có lời gọi nginx-apply.sh nào mang QLTS_NGINX_ANH_GHIM — "
            "không có bước nào thật sự TIÊU THỤ tài sản rollback của nginx."
        )
        assert i_co < i_ap, (
            "lệnh áp ảnh ghim (dòng #%d của §8.1) đứng TRƯỚC `git checkout … nginx/` "
            "(#%d). G1 sẽ so ảnh cũ với cây MỚI và từ chối — người trực sẽ học cách "
            "bỏ qua cổng." % (i_ap, i_co)
        )


# ===========================================================================
# 8-9. Hai cổng phụ trợ — hai chỗ dễ bị nới nhất
# ===========================================================================


class TestPhepDanXuatChayDuoc:
    """Phép dẫn xuất phải CHẠY ĐƯỢC, không chỉ CÓ MẶT.

    Vì sao lớp này tồn tại: bản đầu của `_ra_dan_xuat_dich_vu` mang hai lỗi
    escape — một ``\\n`` literal cắt đôi lệnh ``docker compose``, và hai chuỗi
    Python bị xuống dòng thật. ``bash -n`` không thấy (chúng nằm trong chuỗi), và
    mọi phép kiểm "có chứa tên hàm" vẫn XANH. Guard xanh trên mã hỏng còn nguy
    hiểm hơn không có guard.
    """

    @staticmethod
    def _doan_nhung() -> str:
        nguon = _doc(DUONG_DEPLOY)
        i = nguon.index('"$_py" -c ' + "'") + len('"$_py" -c ' + "'")
        j = nguon.index("\n' || return 13", i)
        return nguon[i:j]

    @staticmethod
    def _chay(model: dict) -> tuple[int, str, str]:
        p = subprocess.run(
            [sys.executable, "-c", TestPhepDanXuatChayDuoc._doan_nhung()],
            input=json.dumps(model).encode("utf-8"),
            capture_output=True,
        )
        return (
            p.returncode,
            p.stdout.decode("utf-8", "replace").strip(),
            p.stderr.decode("utf-8", "replace").strip(),
        )

    def test_doan_python_nhung_compile_duoc(self):
        compile(self._doan_nhung(), "<nhung trong deploy.sh>", "exec")

    def test_lenh_compose_khong_bi_escape_lam_gay(self):
        nguon = _doc(DUONG_DEPLOY)
        i = nguon.index("_ra_dan_xuat_dich_vu() {")
        than = nguon[i : nguon.index("\n}", i)]
        dong_docker = [l for l in than.split("\n") if "docker compose" in l]
        assert dong_docker, "không tìm thấy lệnh `docker compose` trong hàm dẫn xuất"
        for l in dong_docker:
            assert "\\n" not in l, (
                "lệnh `docker compose` chứa `\\n` LITERAL — nó sẽ được truyền vào "
                "như một ĐỐI SỐ chứ không phải xuống dòng, và lệnh gãy khi chạy "
                "thật trong khi `bash -n` vẫn xanh: %r" % l.strip()[:110]
            )

    def test_cho_dung_nam_dai_dien(self):
        b = {"context": "/x", "dockerfile": "Dockerfile"}
        rc, ra, _ = self._chay(
            {
                "services": {
                    "backend": {"build": b},
                    "celery-worker": {"build": b},
                    "celery-beat": {"build": b},
                    "frontend": {"build": b},
                    "nginx": {"image": "qlts-nginx:local", "build": b, "profiles": ["production"]},
                    "nginx-candidate": {
                        "image": "qlts-nginx:local",
                        "build": b,
                        "profiles": ["candidate"],
                    },
                    "postgres": {"image": "postgres:16-alpine"},
                }
            }
        )
        assert rc == 0, "phép dẫn xuất đổ trên model hợp lệ"
        assert ra.split() == [
            "backend",
            "celery-beat",
            "celery-worker",
            "frontend",
            "nginx",
        ], ra

    def test_cung_anh_khac_build_thi_fail_closed(self):
        rc, _, er = self._chay(
            {
                "services": {
                    "nginx": {
                        "image": "qlts-nginx:local",
                        "build": {"context": "/a"},
                        "profiles": ["production"],
                    },
                    "nginx-khac": {
                        "image": "qlts-nginx:local",
                        "build": {"context": "/b"},
                        "profiles": ["candidate"],
                    },
                }
            }
        )
        assert rc != 0, (
            "hai cấu hình build KHÁC nhau cùng ghi `qlts-nginx:local` mà phép dẫn "
            "xuất vẫn chọn một đại diện ⇒ nó che mất một image."
        )
        assert "build" in er.lower()

    def test_placeholder_trong_ten_anh_thi_fail_closed(self):
        rc, _, _ = self._chay({"services": {"x": {"image": "qlts-x:${TAG}", "build": {"context": "/x"}}}})
        assert rc != 0, "tên ảnh còn `${…}` mà vẫn ghim ⇒ ghim một cái tên không tồn tại"

    def test_json_hong_thi_fail_closed(self):
        p = subprocess.run(
            [sys.executable, "-c", self._doan_nhung()],
            input=b"khong phai json",
            capture_output=True,
        )
        assert p.returncode != 0, "JSON hỏng mà vẫn trả 0 ⇒ danh sách rỗng đi tiếp"

    def test_khong_co_service_build_nao_thi_fail_closed(self):
        rc, _, _ = self._chay({"services": {"postgres": {"image": "postgres:16-alpine"}}})
        assert rc != 0, "0 service có build mà vẫn trả 0 ⇒ ghim rỗng, tưởng là đã ghim"


class TestHaiCongPhuTro:
    def test_tag_ghim_phai_duy_nhat(self):
        nguon = _doc(DUONG_DEPLOY)
        assert "DA TON TAI va tro vao anh khac" in nguon, (
            "deploy.sh không còn chặn ca tag ghim đã tồn tại mà trỏ vào ảnh KHÁC. "
            "`docker tag` khi ấy cướp tên khỏi một bản kê cũ, âm thầm."
        )

    def test_phien_ban_marker_GHI_va_phien_ban_marker_KIEM_phai_khop(self):
        """Hai con số này ở hai chỗ cách nhau ~750 dòng — chúng sẽ trôi khỏi nhau.

        Đã trôi một lần: bản đầu ghi ``marker-version 2`` trong khi
        ``_ra_kiem_schema_marker`` vẫn đòi ``'1'``. Deploy khi ấy đổ ở bước NIÊM
        PHONG — sau khi đã build, đã áp, đã health-check xong.
        """
        nguon = _doc(DUONG_DEPLOY)
        ghi = re.search(r"printf '# marker-version\\t(\d+)\\n'", nguon)
        assert ghi, "không tìm thấy chỗ GHI marker-version"
        kiem = re.search(
            r'\[ "\$_v" = "(\d+)" \] \|\| error "marker mới: marker-version', nguon
        )
        assert kiem, "không tìm thấy phép KIỂM marker-version của marker mới"
        assert ghi.group(1) == kiem.group(1), (
            "deploy.sh GHI marker-version %s nhưng phép kiểm marker MỚI đòi %s — "
            "deploy sẽ đổ ở bước niêm phong." % (ghi.group(1), kiem.group(1))
        )

    def test_doc_marker_chap_nhan_ca_v1_lan_v2(self):
        nguon = _doc(DUONG_DEPLOY)
        assert re.search(r'case "\$_RA_VER" in\s*\n\s*1\|2\)', nguon), (
            "đường ĐỌC marker phải chấp nhận cả v1 lẫn v2: marker đang nằm trên "
            "production là v1, chặn nó là chặn mọi lần deploy tiếp theo."
        )

    def test_anh_ghim_van_phai_qua_verify(self):
        nguon = _doc(DUONG_NGINX_APPLY)
        i = nguon.find('if [ -n "${QLTS_NGINX_ANH_GHIM:-}" ]')
        assert i > 0, "nginx-apply.sh chưa có nhánh chế độ ảnh ghim"
        sau = nguon[i:]
        assert "nginx-verify.sh" in sau, (
            "chế độ ảnh ghim phải nằm TRƯỚC nginx-verify.sh — đứng sau nghĩa là có "
            "một đường áp ảnh mà không đo hành vi thật."
        )
        assert "_cong_noi_dung" in sau, "chế độ ảnh ghim bỏ qua cổng NỘI DUNG (G1)"


# --------------------------------------------------------------------------
# Số dòng mà marker PHẢI có: dẫn xuất, không viết tay.
#
# Cùng một cặp GHI/KIỂM với ``marker-version`` ở trên, chỉ khác con số — nên nó
# ở cùng một tầng chủ sở hữu. Tách sang tệp khác là chia đôi một bất biến.
#
# Ba bộ guard `deploy.sh` khác (`test_deploy_startup_gates`,
# `test_deploy_atomic_writers`, `test_deploy_ghim_sha`) chạy trong một sân khấu
# stub khai ĐÚNG BỐN service, nên ở đó marker có 8 dòng và hằng `-eq 8` khớp
# tình cờ. Chúng không thể thấy lỗi này, và nâng stub lên năm là đẻ ra nguồn
# chuẩn thứ hai — chính chú thích trong các stub ấy cấm việc đó.
# --------------------------------------------------------------------------


#: `deployed-sha` của marker giả — phải khớp `$_RA_SHA_MOI` mà harness đặt.
_SHA_GIA = "c" * 40


def _trich_ham_shell(nguon: str, ten: str) -> str:
    """Cắt nguyên văn một hàm shell khỏi `deploy.sh`.

    Cùng thủ pháp với ``TestPhepDanXuatChayDuoc._doan_nhung``: thi hành CHÍNH mã
    đã ship, không chép lại logic sang test — một bản chép sẽ chứng minh giả
    định của người viết test chứ không chứng minh `deploy.sh`.
    """
    moc = ten + "() {"
    i = nguon.index(moc)
    dong = nguon[i:].split("\n")
    for k, d in enumerate(dong):
        if k and d == "}":
            return "\n".join(dong[: k + 1])
    raise AssertionError("khong tim thay dau dong cua ham %r" % ten)


def _chay_kiem_schema(tmp_path, noi_dung: str, dich_vu: str):
    """Chạy THẬT `_ra_kiem_schema_marker` trên một marker tổng hợp."""
    marker = tmp_path / "last-deploy.marker"
    marker.write_bytes(noi_dung.encode("utf-8"))
    than = _trich_ham_shell(_doc(DUONG_DEPLOY), "_ra_kiem_schema_marker")
    kich_ban = tmp_path / "chay.sh"
    kich_ban.write_text(
        "set -u\n"
        "error() { printf '%s\\n' \"$*\" >&2; exit 1; }\n"
        + than
        + "\n"
        + '_RA_SHA_MOI="' + _SHA_GIA + '"\n'
        + '_RA_DICH_VU="' + dich_vu + '"\n'
        + '_RA_SO_DICH_VU=$(printf %s "$_RA_DICH_VU" | wc -w)\n'
        + '_ra_kiem_schema_marker "$1"\n',
        encoding="utf-8",
    )
    p = subprocess.run(
        [_BASH, str(kich_ban), str(marker)], capture_output=True
    )
    return p.returncode, p.stderr.decode("utf-8", "replace").strip()


def _marker(dich_vu: list[str], tieu_de_them: list[str] | None = None,
            hang_them: list[str] | None = None) -> str:
    """Dựng một marker hợp lệ cho `dich_vu`, rồi chèn thêm nếu ca cần."""
    tab = chr(9)
    d = [
        "# marker-version" + tab + "2",
        "# deployed-sha" + tab + _SHA_GIA,
        "# deployed-at" + tab + "2026-09-24T00:00:00Z",
        "# asset-tag" + tab + "pre-cccccccc",
    ]
    d += list(tieu_de_them or [])
    for k, s in enumerate(dich_vu):
        hex64 = str(k % 10) * 64
        d.append(s + tab + "sha256:" + hex64 + tab + hex64)
    d += list(hang_them or [])
    return chr(10).join(d) + chr(10)


class TestSoDongMarkerPhaiDanXuat:
    """Cổng đếm dòng của marker phải dẫn xuất từ số service, không phải hằng."""

    # --- tầng CHỦ SỞ HỮU: đọc văn bản -----------------------------------
    def test_phep_dem_dong_khong_duoc_la_hang_viet_tay(self):
        """Hằng `-eq 8` làm deploy đổ ở bước niêm phong, SAU build và `up -d`.

        Bắt được ba biến thể phá: khôi phục `-eq 8`; đổi sang `-eq 9` (hằng số
        MỚI, vẫn hỏng khi có service thứ sáu); và nới `-eq` thành `-ge`.
        """
        nguon = _doc(DUONG_DEPLOY)
        m = re.search(
            r'\n\s*_n=\$\(wc -l < "\$_f"\)\n\s*'
            r'(?P<giua>.*?)'
            r'\[ "\$_n" (?P<op>-[a-z]+) (?P<ve_phai>\S+) \] \|\| error "marker mới: có \$_n dòng',
            nguon,
            re.S,
        )
        assert m, (
            "không tìm thấy cổng đếm dòng marker trong deploy.sh — nếu nó bị gỡ "
            "hẳn thì một marker thừa dòng rác sẽ lọt qua mọi cổng còn lại, vì "
            "`awk` bỏ qua mọi dòng bắt đầu bằng `#`."
        )
        assert m.group("op") == "-eq", (
            "cổng đếm dòng dùng toán tử %s thay vì -eq. Nới thành -ge/-le nghĩa "
            "là marker THỪA dòng vẫn lọt." % m.group("op")
        )
        canh = m.group("giua") + m.group("ve_phai")
        assert "_RA_SO_DICH_VU" in canh or "_RA_DICH_VU" in canh, (
            "vế phải của cổng đếm dòng là một hằng viết tay (%s). Nó phải dẫn "
            "xuất từ $_RA_SO_DICH_VU — danh sách service nay đến từ model "
            "Compose và sẽ đổi khi thêm/bớt service." % m.group("ve_phai").strip()
        )

    def test_so_hang_tieu_de_trong_phep_kiem_khop_voi_writer(self):
        """Số hạng cộng thêm phải bằng ĐÚNG số dòng tiêu đề writer ghi ra.

        Biến thể tinh vi nhất là lệch một: `4 + N` đổi thành `5 + N` vẫn "dẫn
        xuất", nên một guard chỉ hỏi "có nhắc `_RA_SO_DICH_VU` không" sẽ xanh.
        """
        nguon = _doc(DUONG_DEPLOY)
        m = re.search(r"_can=\$\(\( *(\d+) *\+ *_RA_SO_DICH_VU *\)\)", nguon)
        assert m, "không tìm thấy biểu thức dẫn xuất số dòng mong đợi"
        khai = int(m.group(1))

        i = nguon.index("printf '# marker-version")
        j = nguon.index('} >> "$_RA_MK_TMP"', i)
        khoi = nguon[i:j]
        # Hai nhánh `asset-skipped` / `asset-tag` loại trừ nhau ⇒ góp đúng 1 dòng.
        vo_dk = len(re.findall(r"printf '# (?:marker-version|deployed-sha|deployed-at)", khoi))
        cap = re.findall(r"printf '# (?:asset-skipped|asset-tag)", khoi)
        assert len(cap) == 2, (
            "khối ghi tiêu đề không còn đúng cặp asset-tag/asset-skipped loại trừ "
            "nhau (thấy %d) — phép đếm tiêu đề bên dưới mất cơ sở." % len(cap)
        )
        that = vo_dk + 1
        assert khai == that, (
            "phép kiểm cộng %d dòng tiêu đề nhưng writer ghi ra %d. Lệch một là "
            "đủ để deploy đổ ở bước niêm phong." % (khai, that)
        )

    def test_moi_loi_goi_validator_deu_sau_mot_lan_bao_dam_danh_sach(self):
        """`$_RA_SO_DICH_VU` phải luôn có giá trị tại điểm kiểm.

        Dưới `set -u` một biến chưa đặt sẽ giết script — ở đường bỏ qua tài sản,
        chỗ chết nằm SAU `mv` công bố marker.
        """
        nguon = _doc(DUONG_DEPLOY)
        dong = nguon.split(chr(10))
        goi_bao_dam = [k for k, d in enumerate(dong) if _bo_nhay(d).strip() == "_ra_bao_dam_dich_vu"]
        goi_kiem = [
            k for k, d in enumerate(dong)
            if "_ra_kiem_schema_marker " in _bo_nhay(d) and "()" not in _bo_nhay(d)
        ]
        assert goi_kiem, "không tìm thấy lời gọi _ra_kiem_schema_marker nào"
        assert goi_bao_dam, "không tìm thấy lời gọi _ra_bao_dam_dich_vu nào"
        for k in goi_kiem:
            assert any(b < k for b in goi_bao_dam), (
                "lời gọi _ra_kiem_schema_marker ở dòng %d không có "
                "_ra_bao_dam_dich_vu nào đứng trước — $_RA_SO_DICH_VU có thể "
                "chưa được đặt." % (k + 1)
            )

    def test_khong_con_bien_tat_qua_bien_moi_truong(self):
        """`_RA_DICH_VU` kế thừa từ môi trường = một bypass không khai báo."""
        nguon = _doc(DUONG_DEPLOY)
        assert re.search(r"^_RA_DICH_VU=\"\"$", nguon, re.M), (
            "deploy.sh không xoá giá trị kế thừa của _RA_DICH_VU. Một "
            "`export _RA_DICH_VU=...` từ ngoài sẽ bỏ qua toàn bộ phép dẫn xuất "
            "từ model Compose."
        )

    # --- tầng CHẠY THẬT: phòng thủ chiều sâu -----------------------------
    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy hàm shell")
    @pytest.mark.parametrize(
        "dich_vu",
        [
            ["backend", "celery-beat", "celery-worker", "frontend"],
            ["backend", "celery-beat", "celery-worker", "frontend", "nginx"],
            ["backend", "celery-beat", "celery-worker", "frontend", "nginx", "worker2"],
        ],
        ids=["bon-service", "nam-service-hien-tai", "sau-service-tuong-lai"],
    )
    def test_marker_dung_so_hang_thi_DAT(self, tmp_path, dich_vu):
        """Phải ĐẠT với mọi N, không riêng N=5.

        Cố định ở N=5 thì một hằng `-eq 9` vẫn xanh — vẫn là hằng viết tay, chỉ
        đổi con số, và sẽ hỏng đúng như vậy ở service thứ sáu.
        """
        rc, err = _chay_kiem_schema(tmp_path, _marker(dich_vu), " ".join(dich_vu))
        assert rc == 0, "marker %d service (%d dòng) bị từ chối: %s" % (
            len(dich_vu), 4 + len(dich_vu), err
        )
        assert err == ""

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy hàm shell")
    def test_marker_thua_mot_dong_khong_phai_service_thi_DO(self, tmp_path):
        """Ca DUY NHẤT phân biệt được cổng đếm dòng.

        Dòng thêm bắt đầu bằng `#` nên `awk` dò service lạ bỏ qua nó, và nó
        không phải một trong bốn khoá tiêu đề nên không `grep -c` nào thấy.
        Chỉ `wc -l` bắt được. Nới `-eq` thành `-ge` ⇒ ca này xanh trở lại.
        """
        dv = ["backend", "celery-beat", "celery-worker", "frontend", "nginx"]
        noi_dung = _marker(dv, tieu_de_them=["# ghi-chu" + chr(9) + "dong nay khong thuoc schema"])
        rc, err = _chay_kiem_schema(tmp_path, noi_dung, " ".join(dv))
        assert rc != 0, "marker 10 dòng vẫn được chấp nhận"
        assert "có 10 dòng (cần đúng 9" in err, (
            "đỏ nhưng KHÔNG phải vì cổng đếm dòng: %s" % err
        )

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy hàm shell")
    def test_marker_thieu_mot_service_thi_DO(self, tmp_path):
        """Đỏ ở cổng 'mỗi service đúng một dòng', KHÔNG phải cổng đếm dòng.

        Ghi rõ điều này vì neo bằng `rc != 0` sẽ khiến ca vẫn xanh sau khi cổng
        đếm dòng bị gỡ — đúng lớp 'phép kiểm gộp vẫn xanh'.
        """
        dv = ["backend", "celery-beat", "celery-worker", "frontend", "nginx"]
        thieu = [s for s in dv if s != "nginx"]
        rc, err = _chay_kiem_schema(tmp_path, _marker(thieu), " ".join(dv))
        assert rc != 0
        assert "service 'nginx' xuất hiện 0 lần" in err, err

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy hàm shell")
    def test_marker_thua_mot_service_thi_DO(self, tmp_path):
        """Đỏ ở cổng 'dòng service LẠ', KHÔNG phải cổng đếm dòng."""
        dv = ["backend", "celery-beat", "celery-worker", "frontend", "nginx"]
        hex64 = "6" * 64
        noi_dung = _marker(dv, hang_them=["postgres" + chr(9) + "sha256:" + hex64 + chr(9) + hex64])
        rc, err = _chay_kiem_schema(tmp_path, noi_dung, " ".join(dv))
        assert rc != 0
        assert "dòng service LẠ: postgres" in err, err


# --------------------------------------------------------------------------
# Chế độ ẢNH GHIM của `nginx-apply.sh` giữ được tham chiếu ảnh cũ (F90, review 25-10).
#
# Thi hành CHÍNH vùng mã đã ship — từ `_ANH_LOCAL_CU=''` tới `fi` của khối
# `QLTS_NGINX_ANH_GHIM` — với một `docker` giả mô phỏng store containerd: đổi tag
# mà ảnh cũ không còn tên nào thì ảnh bị GỠ (đo trên Docker Desktop 25-10). Cắt
# theo VÙNG chứ không theo tên hàm để cùng bộ ca chạy được trên bản trước vá
# (đối chứng §3: bản cũ phải đỏ đúng lý do ở từng ca).
# --------------------------------------------------------------------------

_ANH_CU_LOCAL = "sha256:" + "a" * 64   # `qlts-nginx:local` TRƯỚC khi lùi (bản build vừa hỏng)
_ANH_GHIM = "sha256:" + "b" * 64       # tài sản rollback, có tag riêng

_DOCKER_GIA_STORE = r'''#!/usr/bin/env bash
set -u
S="$DOCKER_GIA"
echo "$*" >> "$S/goi.log"
f() { printf '%s' "$1" | tr ':/@' '___'; }
id_cua() {
    if [ -f "$S/tag/$(f "$1")" ]; then cat "$S/tag/$(f "$1")"; return 0; fi
    case "$1" in sha256:*) [ -e "$S/anh/${1#sha256:}" ] && { echo "$1"; return 0; } ;; esac
    return 1
}
gc() { grep -rqx "$1" "$S/tag" 2>/dev/null || rm -f "$S/anh/${1#sha256:}"; }
case "${1:-} ${2:-}" in
    "image inspect")
        ref="${!#}"
        if [ -f "$S/insp_loi" ] && [ "$(cat "$S/insp_loi")" = "$ref" ]; then
            echo "Cannot connect to the Docker daemon" >&2; exit 1
        fi
        if id=$(id_cua "$ref") && [ -e "$S/anh/${id#sha256:}" ]; then echo "$id"; exit 0; fi
        echo "Error response from daemon: No such image: $ref" >&2; exit 1 ;;
    "image rm")
        id=$(id_cua "$3") || exit 1
        rm -f "$S/tag/$(f "$3")"; gc "$id"; exit 0 ;;
esac
if [ "${1:-}" = tag ]; then
    n=$(( $(cat "$S/tag.dem" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$S/tag.dem"
    [ "$(cat "$S/tag_hong_lan" 2>/dev/null)" = "$n" ] && exit 1
    [ "$(cat "$S/tag_noop_lan" 2>/dev/null)" = "$n" ] && exit 0
    if ! id=$(id_cua "$2") || [ ! -e "$S/anh/${id#sha256:}" ]; then
        echo "Error response from daemon: No such image: $2" >&2; exit 1
    fi
    cu=$(cat "$S/tag/$(f "$3")" 2>/dev/null || true)
    echo "$id" > "$S/tag/$(f "$3")"
    if [ -n "$cu" ] && [ "$cu" != "$id" ]; then gc "$cu"; fi
    exit 0
fi
echo "docker gia: lenh khong ho tro: $*" >&2
exit 99
'''


def _vung_anh_ghim(nguon: str) -> str:
    """Nguyên văn vùng chế độ ảnh ghim: từ `_ANH_LOCAL_CU=''` tới `fi` đóng khối."""
    i = nguon.index("_ANH_LOCAL_CU=''\n")
    j = nguon.index('if [ -n "${QLTS_NGINX_ANH_GHIM:-}" ]; then', i)
    k = nguon.index("\nfi\n", j)
    return nguon[i:k + 4]


def _ten_tep_tag(ref: str) -> str:
    return ref.replace(":", "_").replace("/", "_").replace("@", "_")


def _chay_anh_ghim(tmp_path, ket_cuc: str, chuan_bi=None):
    """Chạy vùng ảnh ghim rồi kết thúc 'thanh-cong' (như cuối script thật) hoặc 'hong'."""
    st = tmp_path / "st"
    (st / "tag").mkdir(parents=True)
    (st / "anh").mkdir()
    for anh in (_ANH_CU_LOCAL, _ANH_GHIM):
        (st / "anh" / anh[len("sha256:"):]).write_text("")
    (st / "tag" / _ten_tep_tag("qlts-nginx:local")).write_text(_ANH_CU_LOCAL + "\n")
    (st / "tag" / _ten_tep_tag("qlts-nginx:pre-ghim")).write_text(_ANH_GHIM + "\n")
    if chuan_bi:
        chuan_bi(st)
    thu_muc_bin = tmp_path / "bin"
    thu_muc_bin.mkdir()
    gia = thu_muc_bin / "docker"
    gia.write_bytes(_DOCKER_GIA_STORE.encode("utf-8"))
    gia.chmod(0o755)
    kich_ban = tmp_path / "chay.sh"
    kich_ban.write_bytes((
        "set -euo pipefail\n"
        "RED=''; GREEN=''; NC=''\n"
        'log() { echo "[NGINX] $1"; }\n'
        'error() { echo "[ERROR] $1" >&2; exit 1; }\n'
        "_don_candidate() { :; }\n"
        "trap _don_candidate EXIT\n"
        + _vung_anh_ghim(_doc(DUONG_NGINX_APPLY))
        + 'case "$1" in\n'
        + "    thanh-cong) _GHIM_DA_AP=1; exit 0 ;;\n"
        + '    *) error "gia lap: candidate hong" ;;\n'
        + "esac\n"
    ).encode("utf-8"))
    env = dict(os.environ, PATH=str(thu_muc_bin) + os.pathsep + os.environ.get("PATH", ""),
               DOCKER_GIA=str(st), QLTS_NGINX_ANH_GHIM="qlts-nginx:pre-ghim")
    p = subprocess.run([_BASH, str(kich_ban), ket_cuc], capture_output=True, env=env)
    return p, st


def _id_tag(st, ref: str):
    t = st / "tag" / _ten_tep_tag(ref)
    return t.read_text().strip() if t.exists() else None


def _con_anh(st, anh: str) -> bool:
    return (st / "anh" / anh[len("sha256:"):]).exists()


def _tag_cuu_ho(st) -> list:
    return sorted(p.name for p in (st / "tag").iterdir() if p.name.startswith("qlts-nginx_truoc-ghim-"))


class TestAnhGhimGiuThamChieuAnhCu:
    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_hong_thi_tra_local_ve_anh_cu_du_doi_tag_lam_mat_ten(self, tmp_path):
        p, st = _chay_anh_ghim(tmp_path, "hong")
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode != 0, err
        assert _con_anh(st, _ANH_CU_LOCAL), (
            "ảnh local cũ bị GỠ khi đổi tag sang ảnh ghim — phải ghim tag cứu hộ TRƯỚC khi đổi")
        assert _id_tag(st, "qlts-nginx:local") == _ANH_CU_LOCAL, (
            "hỏng mà qlts-nginx:local không về ảnh cũ: %r · %s" % (_id_tag(st, "qlts-nginx:local"), err))
        assert _tag_cuu_ho(st) == [], "đã trả xong mà vẫn còn tag cứu hộ: %r" % _tag_cuu_ho(st)

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_tra_tag_hong_thi_bao_va_giu_tag_cuu_ho(self, tmp_path):
        # lần `tag` 1 = ghim cứu hộ · 2 = trỏ local sang ảnh ghim · 3 = trả local
        p, st = _chay_anh_ghim(tmp_path, "hong", lambda st: (st / "tag_hong_lan").write_text("3"))
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode != 0
        assert "KHÔNG trả được qlts-nginx:local" in err, "trả tag hỏng mà không báo: %s" % err
        cuu = _tag_cuu_ho(st)
        assert len(cuu) == 1 and (st / "tag" / cuu[0]).read_text().strip() == _ANH_CU_LOCAL, cuu
        assert _con_anh(st, _ANH_CU_LOCAL), "trả tag hỏng và ảnh cũ đã mất"

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_tra_tag_tra_0_ma_khong_lam_gi_van_bi_bat(self, tmp_path):
        p, st = _chay_anh_ghim(tmp_path, "hong", lambda st: (st / "tag_noop_lan").write_text("3"))
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode != 0
        assert "KHÔNG trả được qlts-nginx:local" in err, (
            "`docker tag` trả 0 mà không đổi gì vẫn được coi là đã trả: %s" % err)
        cuu = _tag_cuu_ho(st)
        assert len(cuu) == 1 and (st / "tag" / cuu[0]).read_text().strip() == _ANH_CU_LOCAL, cuu

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_thanh_cong_thi_local_giu_anh_ghim_va_cuu_ho_giu_anh_cu(self, tmp_path):
        # Ảnh cũ có thêm một tag khác ⇒ không bị gỡ dù không ghim: ca này cô lập riêng
        # vế "trap EXIT chạy cả khi THÀNH CÔNG" (bản cũ trả local về ảnh cũ).
        p, st = _chay_anh_ghim(tmp_path, "thanh-cong", lambda st: (
            st / "tag" / _ten_tep_tag("qlts-nginx:khac")).write_text(_ANH_CU_LOCAL + "\n"))
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode == 0, err
        assert _id_tag(st, "qlts-nginx:local") == _ANH_GHIM, (
            "lùi THÀNH CÔNG mà qlts-nginx:local không trỏ ảnh đang phục vụ: %r" % _id_tag(st, "qlts-nginx:local"))
        cuu = _tag_cuu_ho(st)
        assert len(cuu) == 1 and (st / "tag" / cuu[0]).read_text().strip() == _ANH_CU_LOCAL, (
            "thành công mà không còn tag cứu hộ giữ ảnh trước khi lùi (mất đường tiến lại): %r" % cuu)

    @pytest.mark.skipif(_BASH is None, reason="không có bash để chạy đoạn shell")
    def test_doc_local_loi_thi_dung_truoc_khi_doi_tag(self, tmp_path):
        p, st = _chay_anh_ghim(tmp_path, "hong", lambda st: (st / "insp_loi").write_text("qlts-nginx:local"))
        err = p.stderr.decode("utf-8", "replace")
        assert p.returncode != 0
        assert "không đọc được qlts-nginx:local" in err, "lỗi ĐỌC bị hiểu thành 'chưa có': %s" % err
        assert not (st / "tag.dem").exists(), "đã gọi `docker tag` dù không đọc được tag local"
        assert _id_tag(st, "qlts-nginx:local") == _ANH_CU_LOCAL

    def test_co_thanh_cong_dat_sau_phep_do_cuoi(self):
        """Wiring (§10): cờ chỉ được bật SAU phép đo cuối trên container đang phục vụ."""
        dong = _doc(DUONG_NGINX_APPLY).splitlines()
        dat = [k for k, d in enumerate(dong) if d == "_GHIM_DA_AP=1"]
        assert len(dat) == 1, "phải có ĐÚNG một dòng bật cờ ở cấp script: %r" % dat
        do_cuoi = max(k for k, d in enumerate(dong) if 'nginx-verify.sh" "$_CID_NGINX"' in d)
        assert dat[0] > do_cuoi, "cờ thành công bật TRƯỚC phép đo cuối — hỏng sau đó sẽ không trả tag"



# ══════════════════════ B27 — G4 + `scripts/rollback-up.sh` (lượt L1b, kế hoạch bản 3 §2.4 / §4) ══════════════════════
DUONG_ROLLBACK_UP = _GOC / "scripts" / "rollback-up.sh"
DUONG_GATE = _GOC / "scripts" / "nav_contract_gate.py"
DUONG_GUIDE = _GOC / "Documents" / "PRODUCTION_DEPLOY_GUIDE.md"
DUONG_CLAUDE_MD = _GOC / "CLAUDE.md"
CO_CHO_PHEP = "QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED"
TAG_THU = "pre-abc12345-from-def67890-20261205T000000Z"
BON_DV = ("backend", "celery-worker", "celery-beat", "frontend")
LENH_UP = (
    "compose -f docker-compose.yml -f docker-compose.rollback.yml --env-file .env.production --profile production "
    "up -d --wait %sbackend celery-worker celery-beat frontend"
)


def _gate():
    import importlib.util

    spec = importlib.util.spec_from_file_location("nav_contract_gate_thu", DUONG_GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _van_tay(tep) -> str:
    """``van_tay`` của bản kê nguồn: sha256 các dòng ``tep``, mỗi dòng kết thúc ``\\n`` (``source-manifest.sh``)."""
    import hashlib

    return hashlib.sha256("".join(d + "\n" for d in tep).encode("utf-8")).hexdigest()


def _ban_ke_nguon(*duong: str, van_tay: str | None = None) -> str:
    tep = ["a" * 64 + "  " + d for d in duong]
    return json.dumps({"schema": 2, "so_tep": len(tep), "van_tay": _van_tay(tep) if van_tay is None else van_tay, "tep": tep})


_HANG_BE_2 = "NAV_CONTRACT_VERSION = 2\n"


_BANG_G4 = [
        ("i-doi-0", '{"required_nav_contract": 0}', None, None, False, True, []),
        ("ii-doi-2-hang-2", '{"required_nav_contract": 2}', None, _HANG_BE_2, False, True, []),
        ("iii-doi-2-be-vang", '{"required_nav_contract": 2}', None, None, False, False, []),
        ("iii-doi-2-hang-1", '{"required_nav_contract": 2}', None, "NAV_CONTRACT_VERSION = 1\n", False, False, []),
        ("iii-b-true", '{"required_nav_contract": true}', None, _HANG_BE_2, False, False, []),
        ("iii-b-chuoi", '{"required_nav_contract": "2"}', None, _HANG_BE_2, False, False, []),
        ("iii-b-hai-khoa", '{"required_nav_contract": 0, "x": 1}', None, _HANG_BE_2, False, False, []),
        ("iv-truoc-l1b", None, _ban_ke_nguon("src/app/page.tsx", "package.json"), None, False, True, ["ANH_TRUOC_L1B"]),
        ("v-co-dau-goi-menu", None, _ban_ke_nguon("src/lib/api/navigation.ts"), None, False, False, []),
        ("vi-nguon-co-hop-dong", None, _ban_ke_nguon("nav-contract.json", "package.json"), None, False, False, []),
        ("vii-ban-ke-vang", None, None, None, False, False, []),
        ("vii-ban-ke-hong", None, "khong phai json", None, False, False, []),
        ("vii-schema-la", None, json.dumps({"schema": 1, "so_tep": 0, "tep": []}), None, False, False, []),
        ("vii-co-cho-phep", None, None, None, True, True, ["CO_CHO_PHEP"]),
        ("vii-co-khong-cuu-anh-goi-menu", None, _ban_ke_nguon("src/lib/api/navigation.ts"), None, True, False, []),
]


@pytest.mark.parametrize("ten,fe,ban_ke,be,cho_phep,dat,ghi_chu", _BANG_G4, ids=[c[0] for c in _BANG_G4])
def test_b27_luat_g4(ten, fe, ban_ke, be, cho_phep, dat, ghi_chu):
    ok, ly_do, gc = _gate().g4(fe, ban_ke, be, allow_unreadable_manifest=cho_phep)
    assert (ok, gc) == (dat, ghi_chu), (ten, ly_do)


def test_b27_g4_ban_ke_du_so_dong_sai_dau_bam_khong_la_truoc_l1b():
    """Codex L1b lượt 1 K3/K4: bản kê của một ảnh GỌI API menu bị sửa — dòng ``src/lib/api/navigation.ts`` thay bằng một
    dòng đúng dạng khác, ĐỦ số dòng, giữ ``van_tay`` cũ ⇒ KHÔNG được nhận là "ảnh trước L1b" (chỉ khác ở dấu băm)."""
    goc = ["a" * 64 + "  src/app/page.tsx", "a" * 64 + "  src/lib/api/navigation.ts"]
    sua = ["a" * 64 + "  src/app/page.tsx", "a" * 64 + "  src/lib/api/khac.ts"]
    ban_ke = json.dumps({"schema": 2, "so_tep": len(sua), "van_tay": _van_tay(goc), "tep": sua})
    neo = json.dumps({"schema": 2, "so_tep": len(sua), "van_tay": _van_tay(sua), "tep": sua})
    assert _gate().g4(None, neo, None)[2] == ["ANH_TRUOC_L1B"], "neo: cùng danh sách, dấu băm ĐÚNG ⇒ phải đạt"
    ok, ly_do, gc = _gate().g4(None, ban_ke, None)
    assert (ok, gc) == (False, []) and "van_tay" in ly_do, ly_do


@pytest.mark.skipif(_BASH is None, reason="không có bash để chạy source-manifest.sh")
def test_b27_g4_nhan_dung_ban_ke_do_source_manifest_sh_sinh(tmp_path):
    """Một nguồn (CLAUDE.md §7): dấu băm G4 tính lại PHẢI BẰNG dấu băm ``frontend/scripts/source-manifest.sh`` (bản ảnh
    giao diện nướng vào ``/app/.qlts-source-manifest.json``) ghi — chạy THẬT script ấy trên một cây nhỏ trước L1b."""
    cay = tmp_path / "cay"
    (cay / "src" / "app").mkdir(parents=True)
    (cay / "src" / "app" / "page.tsx").write_text("export default 1\n", encoding="utf-8")
    (cay / "package.json").write_text("{}\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("NEXT_PUBLIC_")}
    p = subprocess.run([_BASH, str(_GOC / "frontend" / "scripts" / "source-manifest.sh"), str(cay)], env=env,
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    ban_ke = p.stdout.decode("utf-8")
    assert json.loads(ban_ke)["so_tep"] == 3, ban_ke  # hai tệp + mục build-arg
    ok, ly_do, gc = _gate().g4(None, ban_ke, None)
    assert (ok, gc) == (True, ["ANH_TRUOC_L1B"]), ly_do


# --- `rollback-up.sh` chạy THẬT với `docker` GIẢ ---------------------------------------------------------------------
_DOCKER_GIA_LUI = r'''#!/usr/bin/env bash
# docker GIẢ cho rollback-up.sh — trạng thái ở thư mục $DG_LUI.
echo "docker $*" >> "$DG_LUI/log"
a="$*"
# DN3: CID 64 hex thường như production (marker Step 8c đòi đúng dạng ấy) — tra ngược dịch vụ qua $DG_LUI/cid/<dv>.
_dv_cua_cid() {
    local f
    for f in "$DG_LUI"/cid/*; do
        [ "$(cat "$f")" = "$1" ] && { basename "$f"; return 0; }
    done
    return 1
}
case "$a" in
    "image inspect -f {{.Id}} "*)
        ref="${a##* }"; f="$DG_LUI/tag/${ref//[:\/]/_}"
        [ -f "$f" ] || { echo "Error: No such image: $ref" >&2; exit 1; }
        cat "$f"; exit 0 ;;
    "run --rm --pull never --network none --entrypoint cat "*)
        set -- $a; f="$DG_LUI/img/${9#sha256:}${10}"
        [ -f "$f" ] || { echo "cat: can't open '${10}': No such file or directory" >&2; exit 1; }
        cat "$f"; exit 0 ;;
    "compose -f docker-compose.yml --profile production config --no-interpolate --no-env-resolution --format json")
        # DN3: model Compose cho phép dẫn xuất danh sách dịch vụ (hàm chép từ deploy.sh).
        cat "$DG_LUI/config.json"; exit 0 ;;
    compose*" up "*)
        # Sửa Codex K5(a): `DG_UP_RC` ≠ 0 ⇒ `up` ĐÃ chạy (ghi sổ) rồi trả mã lỗi — container có thể đã đổi.
        echo "$a" >> "$DG_LUI/up"; exit "${DG_UP_RC:-0}" ;;
    compose*" ps -q "*)
        s="${a##* }"; [ -f "$DG_LUI/cid/$s" ] && cat "$DG_LUI/cid/$s"; exit 0 ;;
    "inspect -f {{.Image}} "*)
        s=$(_dv_cua_cid "${a##* }") || { echo "Error: No such object: ${a##* }" >&2; exit 1; }
        if [ "${DG_LECH:-}" = "$s" ]; then echo "sha256:lech"; exit 0; fi
        # Ảnh ĐANG CHẠY khác tag lùi (vd nginx chưa lùi ở RUNBOOK §8.1 Step 4) ⇒ $DG_LUI/song/<dv>.
        if [ -f "$DG_LUI/song/$s" ]; then cat "$DG_LUI/song/$s"; exit 0; fi
        cat "$DG_LUI/tag/qlts-${s}_${QLTS_ROLLBACK_TAG}"; exit 0 ;;
    "inspect -f {{.State.Status}} "*)
        _dv_cua_cid "${a##* }" >/dev/null || { echo "Error: No such object: ${a##* }" >&2; exit 1; }
        echo running; exit 0 ;;
esac
echo "docker GIẢ: lệnh lạ: $a" >&2
exit 99
'''


def _id_gia(i: int) -> str:
    return "sha256:%064d" % i


#: DN3 — SHA bản LÙI VỀ (`# git-rev` của bản kê). Trùng `_SHA_GIA` để chạy được `_chay_kiem_schema` (validator THẬT của
#: deploy.sh Step 8c) trên marker mà rollback-up.sh ghi.
_GIT_REV_LUI = _SHA_GIA
#: DN3 — SHA bản LỖI vừa deploy: marker CŨ ghi nó, và bản kê ghi nó ở `# target-rev` (như deploy.sh Step 3b).
_SHA_BAN_MOI = "e" * 40
#: Danh sách dịch vụ mà phép dẫn xuất (model Compose giả bên dưới) phải ra — thứ tự của chính hàm dẫn xuất (sorted).
_DV_DAN_XUAT = ("backend", "celery-beat", "celery-worker", "frontend", "nginx")
_MODEL_COMPOSE_GIA = {
    "services": {
        "backend": {"build": {"context": "Backend_FastAPI"}},
        "celery-worker": {"build": {"context": "Backend_FastAPI"}},
        "celery-beat": {"build": {"context": "Backend_FastAPI"}},
        "frontend": {"build": {"context": "frontend"}},
        "nginx": {"image": "qlts-nginx:local", "build": {"context": "nginx"}},
        "postgres": {"image": "postgres:16-alpine"},
    }
}


def _cid_gia(s: str) -> str:
    """CID 64 hex thường (đúng dạng `docker compose ps -q` của production) cho container đang chạy SAU lùi."""
    return "%064x" % (0xC1D00 + _DV_DAN_XUAT.index(s))


def _marker_cu() -> str:
    """Marker v2 mà deploy.sh Step 8c đã ghi cho bản LỖI: SHA mới + ảnh / CID của các container TRƯỚC khi lùi."""
    d = ["# marker-version\t2", "# deployed-sha\t" + _SHA_BAN_MOI, "# deployed-at\t2026-12-08T13:43:00Z",
         "# asset-tag\t" + TAG_THU]
    for k, s in enumerate(_DV_DAN_XUAT):
        d.append("%s\tsha256:%064x\t%064x" % (s, 0xABC00 + k, 0xDEF00 + k))
    return "\n".join(d) + "\n"


def _shim_ngu_canh_root(thu_muc) -> None:
    """Shim `id` / `stat` của bộ test deploy.sh (MỘT nguồn, §7): cổng $OPS / tệp tạm / marker cũ của Step 8c đòi uid 0 và
    `root:root`; runner CI chạy user thường. Nạp MUỘN, đổi lỗi nạp (kể cả `skip` lúc nạp) thành ĐỎ."""
    try:
        from tests.unit.test_deploy_startup_gates import _viet_shim_ngu_canh
    except (Exception, pytest.skip.Exception) as e:  # `Skipped` của pytest KHÔNG phải `Exception`
        raise AssertionError("không nạp được shim ngữ cảnh root của test_deploy_startup_gates: %r" % (e,)) from None
    _viet_shim_ngu_canh(thu_muc)


def _san_khau_lui(tmp_path, dich_vu=BON_DV + ("nginx",), fe=None, ban_ke=None, be=None,
                  dong_git_rev=("# git-rev\t" + _GIT_REV_LUI,), marker_cu=True, song=None):
    """Cây dự án tối thiểu: script THẬT + bản kê tài sản + ảnh giả (tag ⇒ ID, tệp trong ảnh).

    DN3 (marker sau lùi): ``dong_git_rev`` = các dòng ``# git-rev`` của bản kê (mặc định một dòng hợp lệ);
    ``marker_cu`` = có marker của bản LỖI trong ``ops/`` (600, thư mục 700); ``song`` = {dịch vụ: ảnh ĐANG CHẠY khác tag
    lùi}. Mỗi dịch vụ của model Compose có một container (CID 64 hex); ảnh đang chạy mặc định = ảnh của tag lùi."""
    goc = tmp_path / "qlts"
    (goc / "scripts").mkdir(parents=True)
    for p in (DUONG_ROLLBACK_UP, DUONG_GATE):
        shutil.copy(p, goc / "scripts" / p.name)
    for ten in ("docker-compose.yml", "docker-compose.rollback.yml"):
        (goc / ten).write_text("services: {}\n", encoding="utf-8")
    (goc / ".env.production").write_text("DOMAIN=vidu.test\n", encoding="utf-8")
    dg = tmp_path / "dg"
    (dg / "tag").mkdir(parents=True)
    hang = ["# schema-version\t2", *dong_git_rev, "# target-rev\t" + _SHA_BAN_MOI]
    for i, s in enumerate(dich_vu, 1):
        hang.append("%s\tcid%d\t%s\tqlts-%s:%s\tdg" % (s, i, _id_gia(i), s, TAG_THU))
        (dg / "tag" / ("qlts-%s_%s" % (s, TAG_THU))).write_text(_id_gia(i), encoding="utf-8")
        (dg / "img" / ("%064d" % i) / "app" / "app" / "core").mkdir(parents=True)
    (goc / ("rollback_manifest_%s.txt" % TAG_THU)).write_text("\n".join(hang) + "\n", encoding="utf-8", newline="\n")
    anh_fe = dg / "img" / ("%064d" % (BON_DV.index("frontend") + 1)) / "app"
    anh_be = dg / "img" / ("%064d" % 1) / "app"
    if fe is not None:
        (anh_fe / "nav-contract.json").write_text(fe, encoding="utf-8")
    if ban_ke is not None:
        (anh_fe / ".qlts-source-manifest.json").write_text(ban_ke, encoding="utf-8")
    if be is not None:
        (anh_be / "app" / "core" / "navigation_contract.py").write_text(be, encoding="utf-8")
    # DN3: model Compose + container đang chạy + thư mục marker đúng trạng thái production (700 / 600).
    (dg / "config.json").write_text(json.dumps(_MODEL_COMPOSE_GIA), encoding="utf-8")
    (dg / "cid").mkdir()
    for s in _DV_DAN_XUAT:
        (dg / "cid" / s).write_text(_cid_gia(s), encoding="utf-8")
    (dg / "song").mkdir()
    for s, anh in (song or {}).items():
        (dg / "song" / s).write_text(anh, encoding="utf-8")
    ops = goc / "ops"
    ops.mkdir(mode=0o700)
    os.chmod(ops, 0o700)
    if marker_cu:
        mk = ops / "last-deploy.marker"
        mk.write_text(_marker_cu(), encoding="utf-8", newline="\n")
        os.chmod(mk, 0o600)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    _shim_ngu_canh_root(tmp_path)
    (bin_ / "docker").write_text(_DOCKER_GIA_LUI, encoding="utf-8")
    (bin_ / "docker").chmod(0o755)
    return goc, dg


def _chay_lui(goc, dg, *doi_so, **env_them):
    # DN3: biến lái shim ngữ cảnh / hạn Docker chỉ được đến từ kịch bản của ca, không từ shell người chạy.
    env = {k: v for k, v in os.environ.items()
           if k != CO_CHO_PHEP and not k.startswith("QLTS_ROLLBACK_")
           and k not in ("QLTS_TEST_UID", "QLTS_TEST_CHU_SO_HUU", "QLTS_HAN_LENH_DOCKER")}
    env.update(PATH=str(dg.parent / "bin") + os.pathsep + os.environ.get("PATH", ""), DG_LUI=str(dg),
               QLTS_ROLLBACK_TAG=TAG_THU,
               # Marker ghi vào thư mục của SÂN KHẤU — tuyệt đối không phải /opt/qlts-ops/rollback của máy chạy test.
               QLTS_ROLLBACK_OPS_DIR=str(goc / "ops"),
               # Ngữ cảnh root:root mà shim `stat` mô phỏng: mọi đường dưới tmp_path của ca.
               QLTS_TEST_SANDBOX=str(goc.parent))
    env.update(env_them)
    return subprocess.run([_BASH, "scripts/rollback-up.sh", *doi_so], cwd=str(goc), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


def _ke_hoach(goc) -> pathlib.Path:
    return goc / ("rollback_plan_%s.txt" % TAG_THU)


def _so_up(dg) -> list:
    f = dg / "up"
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


_TRUOC_L1B = dict(ban_ke=_ban_ke_nguon("src/app/page.tsx", "package.json"))
_khong_bash = pytest.mark.skipif(_BASH is None or os.name == "nt", reason="cần bash + PATH kiểu POSIX")


@_khong_bash
def test_b27_vii_b_co_tu_moi_truong_lenh_thi_dat_va_ghi_lai(tmp_path):
    goc, dg = _san_khau_lui(tmp_path)  # ảnh giao diện: không hợp đồng, KHÔNG bản kê nguồn
    p = _chay_lui(goc, dg, "plan", **{CO_CHO_PHEP: "true"})
    assert p.returncode == 0, p.stdout + p.stderr
    assert CO_CHO_PHEP in p.stderr
    assert "# co-cho-phep\t%s=true" % CO_CHO_PHEP in _ke_hoach(goc).read_text(encoding="utf-8")


@_khong_bash
def test_b27_vii_c_co_chi_trong_env_production_thi_do(tmp_path):
    goc, dg = _san_khau_lui(tmp_path)
    with open(goc / ".env.production", "a", encoding="utf-8") as f:
        f.write("%s=true\n" % CO_CHO_PHEP)
    p = _chay_lui(goc, dg, "plan")
    assert p.returncode != 0 and "có trong .env.production" in p.stderr, p.stderr
    assert not _ke_hoach(goc).exists()


@_khong_bash
def test_b27_vii_d_wrapper_co_o_ca_hai_noi_do_truoc_up(tmp_path):
    """Codex lượt 4 K5: chạy WRAPPER (apply) với cờ CẢ ở môi trường lệnh LẪN tệp env ⇒ ĐỎ TRƯỚC `up`."""
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    with open(goc / ".env.production", "a", encoding="utf-8") as f:
        f.write("%s=true\n" % CO_CHO_PHEP)
    p = _chay_lui(goc, dg, "apply", **{CO_CHO_PHEP: "true"})
    assert p.returncode != 0 and "có trong .env.production" in p.stderr, p.stderr
    assert _so_up(dg) == []


@_khong_bash
def test_b27_viii_ban_ke_thieu_frontend_thi_khong_ke_hoach_khong_up(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, dich_vu=("backend", "celery-worker", "celery-beat", "nginx"), **_TRUOC_L1B)
    p = _chay_lui(goc, dg, "plan")
    assert p.returncode != 0 and "ĐÚNG bốn dịch vụ" in p.stderr, p.stderr
    assert not _ke_hoach(goc).exists()
    assert _chay_lui(goc, dg, "apply").returncode != 0
    assert _so_up(dg) == []


@_khong_bash
def test_b27_ix_apply_up_dung_danh_sach_va_ke_hoach_bat_bien(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    sha_truoc = _ke_hoach(goc).read_bytes()
    for doi_so in (("apply",), ("apply", "--no-deps"), ("apply", "--no-deps")):
        p = _chay_lui(goc, dg, *doi_so)
        assert p.returncode == 0, p.stdout + p.stderr
    assert _so_up(dg) == [LENH_UP % "", LENH_UP % "--no-deps ", LENH_UP % "--no-deps "]
    assert _ke_hoach(goc).read_bytes() == sha_truoc, "apply đã GHI vào tệp kế hoạch (Codex lượt 4 K1)"
    nhat_ky = (goc / ("rollback_apply_%s.log" % TAG_THU)).read_text(encoding="utf-8")
    assert nhat_ky.count("ket-qua\tDAT") == 3


@_khong_bash
@pytest.mark.parametrize("hong", ["vang", "sha-lech", "tag-khac"])
def test_b27_x_apply_khong_co_hoac_sai_ke_hoach_thi_do(tmp_path, hong):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    if hong != "vang":
        assert _chay_lui(goc, dg, "plan").returncode == 0
    if hong == "sha-lech":
        with open(_ke_hoach(goc), "a", encoding="utf-8") as f:
            f.write("#")
    env = {"QLTS_ROLLBACK_TAG": "pre-khac"} if hong == "tag-khac" else {}
    if hong == "tag-khac":
        shutil.copy(goc / ("rollback_manifest_%s.txt" % TAG_THU), goc / "rollback_manifest_pre-khac.txt")
        shutil.copy(_ke_hoach(goc), goc / "rollback_plan_pre-khac.txt")
        shutil.copy(str(_ke_hoach(goc)) + ".sha256", goc / "rollback_plan_pre-khac.txt.sha256")
    p = _chay_lui(goc, dg, "apply", **env)
    assert p.returncode != 0, p.stdout
    assert _so_up(dg) == []


@_khong_bash
@pytest.mark.parametrize("doi_so", [("plan", "backend"), ("apply", "backend"), ("apply", "--no-deps", "frontend")],
                         ids=["plan-backend", "apply-backend", "apply-no-deps-frontend"])
def test_b27_xi_khong_nhan_ten_dich_vu(tmp_path, doi_so):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    if doi_so[0] == "apply":
        assert _chay_lui(goc, dg, "plan").returncode == 0
    p = _chay_lui(goc, dg, *doi_so)
    assert p.returncode != 0 and "không nhận tên dịch vụ" in p.stderr, p.stderr
    assert _so_up(dg) == []


@_khong_bash
def test_b27_xi_nginx_trong_ban_ke_khong_vao_up(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)  # bản kê CÓ hàng nginx (schema 2)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    assert _chay_lui(goc, dg, "apply").returncode == 0
    assert _so_up(dg) and not any("nginx" in d for d in _so_up(dg))


@_khong_bash
def test_b27_xii_anh_doi_giua_plan_va_apply_thi_do(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    (dg / "tag" / ("qlts-frontend_%s" % TAG_THU)).write_text(_id_gia(99), encoding="utf-8")
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode != 0 and "tag trôi" in p.stderr, p.stderr
    assert _so_up(dg) == []


@_khong_bash
def test_b27_xiii_plan_khong_ghi_de(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    truoc = _ke_hoach(goc).read_bytes()
    p = _chay_lui(goc, dg, "plan")
    assert p.returncode != 0 and "không ghi đè" in p.stderr, p.stderr
    assert _ke_hoach(goc).read_bytes() == truoc


@_khong_bash
def test_b27_xiv_up_tra_0_ma_container_van_anh_cu_thi_do(tmp_path):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B)
    assert _chay_lui(goc, dg, "plan").returncode == 0
    p = _chay_lui(goc, dg, "apply", DG_LECH="frontend")
    assert p.returncode != 0 and "KHÔNG lùi" in p.stderr, p.stderr
    assert len(_so_up(dg)) == 1  # `up` ĐÃ chạy — đỏ đến từ phép ĐO sau nó


# ══════════════ DN3 — `rollback-up.sh apply` ghi lại `last-deploy.marker` (gói dọn nhỏ lượt 3, owner 09-12-2026) ══════════════
# Sau lùi, marker phải nói THẬT: `# deployed-sha` = `# git-rev` của bản kê, dòng ảnh = ảnh đang chạy, CÙNG định dạng
# deploy.sh Step 8c. Mỗi ca dưới lệch khỏi sân khấu chuẩn ĐÚNG MỘT điểm (§3).
DUONG_SETUP_SSL = _GOC / "scripts" / "setup-ssl.sh"


def _duong_marker(goc) -> pathlib.Path:
    return goc / "ops" / "last-deploy.marker"


def _cac_stale(goc) -> list:
    return sorted((goc / "ops").glob("last-deploy.marker.stale-*"))


def _doc_marker(goc) -> dict:
    """{khoá tiêu đề '# …': giá trị, dịch vụ: (image ID, CID)} của marker ở đường đọc."""
    ra = {}
    for d in _duong_marker(goc).read_text(encoding="utf-8").splitlines():
        cot = d.split("\t")
        ra[cot[0]] = cot[1] if d.startswith("#") else tuple(cot[1:])
    return ra


def _lui_qua_plan(tmp_path, **kw):
    goc, dg = _san_khau_lui(tmp_path, **_TRUOC_L1B, **kw)
    p = _chay_lui(goc, dg, "plan")
    assert p.returncode == 0, "tiền đề: plan phải đạt\n" + p.stdout + p.stderr
    return goc, dg


def _khang_dinh_marker_cu_da_vo_hieu(goc) -> None:
    """Cách vô hiệu đã chọn: đường đọc TRỐNG (deploy.sh / setup-ssl.sh gặp "THIẾU marker" ⇒ DỪNG), bản cũ còn nguyên ở
    ĐÚNG MỘT tệp `.stale-…` (không xoá — bằng chứng)."""
    assert not _duong_marker(goc).exists() and not _duong_marker(goc).is_symlink(), (
        "marker vẫn nằm ở đường đọc: " + _duong_marker(goc).read_text(encoding="utf-8"))
    stale = _cac_stale(goc)
    assert len(stale) == 1, stale
    assert stale[0].read_text(encoding="utf-8") == _marker_cu(), "tệp .stale không phải marker cũ nguyên vẹn"


@_khong_bash
def test_dn3_lui_dat_marker_mang_sha_ban_lui(tmp_path):
    """(1a) Lùi đạt ⇒ `# deployed-sha` = `# git-rev` của bản kê (không còn SHA bản lỗi)."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode == 0, p.stdout + p.stderr
    assert _doc_marker(goc)["# deployed-sha"] == _GIT_REV_LUI, _duong_marker(goc).read_text(encoding="utf-8")


@_khong_bash
def test_dn3_lui_dat_marker_ghi_dung_anh_va_container_dang_chay(tmp_path):
    """(1b) Dòng dịch vụ = ĐÚNG danh sách dẫn xuất (kể cả nginx), mỗi dòng = ảnh + CID của container đang chạy."""
    goc, dg = _lui_qua_plan(tmp_path)
    assert _chay_lui(goc, dg, "apply").returncode == 0
    mk = _doc_marker(goc)
    thu_tu_ban_ke = BON_DV + ("nginx",)
    mong = {s: (_id_gia(thu_tu_ban_ke.index(s) + 1), _cid_gia(s)) for s in _DV_DAN_XUAT}
    assert {k: v for k, v in mk.items() if not k.startswith("#")} == mong, mk


@_khong_bash
def test_dn3_setup_ssl_doc_duoc_sha_ban_lui_tu_marker(tmp_path):
    """(1c) Bộ đọc THẬT của setup-ssl.sh Step 0a-1 (cắt nguyên văn từ tệp) đọc ra đúng SHA bản lùi từ marker vừa ghi."""
    goc, dg = _lui_qua_plan(tmp_path)
    assert _chay_lui(goc, dg, "apply").returncode == 0
    nguon = _doc(DUONG_SETUP_SSL)
    i = nguon.index('    _RA_OPS="${QLTS_ROLLBACK_OPS_DIR:-/opt/qlts-ops/rollback}"')
    j = nguon.index("    if ! _sha_cay=$(git rev-parse HEAD", i)
    kich_ban = tmp_path / "doc_kieu_setup_ssl.sh"
    kich_ban.write_text("set -euo pipefail\nerror() { printf '%s\\n' \"$1\" >&2; exit 1; }\n" + nguon[i:j]
                        + "printf '%s\\n' \"$_RA_SRC\"\n", encoding="utf-8", newline="\n")
    env = {**os.environ, "QLTS_ROLLBACK_OPS_DIR": str(goc / "ops")}
    p = subprocess.run([_BASH, str(kich_ban)], env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL)
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == _GIT_REV_LUI, p.stdout


@_khong_bash
def test_dn3_marker_sau_lui_qua_validator_step8c_cua_deploy(tmp_path):
    """(4) Định dạng DÙNG CHUNG: `_ra_kiem_schema_marker` cắt từ deploy.sh (không phải bản trong rollback-up.sh) nhận
    marker mà rollback-up.sh ghi, với đúng danh sách dịch vụ dẫn xuất."""
    goc, dg = _lui_qua_plan(tmp_path)
    assert _chay_lui(goc, dg, "apply").returncode == 0
    rc, err = _chay_kiem_schema(tmp_path, _duong_marker(goc).read_text(encoding="utf-8"), " ".join(_DV_DAN_XUAT))
    assert rc == 0, err


@_khong_bash
def test_dn3_lui_do_thi_marker_khong_mang_sha_ban_lui(tmp_path):
    """(2) `up` trả 0 nhưng một container vẫn ảnh cũ (đo ĐỎ) ⇒ KHÔNG có marker nào ở đường đọc mang SHA bản lùi."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", DG_LECH="frontend")
    assert p.returncode != 0 and "KHÔNG lùi" in p.stderr, "tiền đề: đỏ ở phép ĐO sau up\n" + p.stderr
    mk = _duong_marker(goc)
    assert not (mk.is_file() and _GIT_REV_LUI in mk.read_text(encoding="utf-8")), mk.read_text(encoding="utf-8")


@_khong_bash
def test_dn3_lui_do_sau_up_thi_vo_hieu_marker_cu(tmp_path):
    """(2b) Đỏ SAU `up`: container có thể đã đổi ⇒ marker cũ (SHA bản lỗi) không còn chắc đúng ⇒ bị vô hiệu."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", DG_LECH="frontend")
    assert p.returncode != 0 and len(_so_up(dg)) == 1, "tiền đề: đỏ SAU up\n" + p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_do_truoc_up_thi_marker_cu_nguyen_ven(tmp_path):
    """(2c) Đỏ TRƯỚC `up` (tag trôi): chưa container nào đổi ⇒ marker cũ còn ĐÚNG ⇒ giữ nguyên byte, không `.stale`."""
    goc, dg = _lui_qua_plan(tmp_path)
    (dg / "tag" / ("qlts-frontend_%s" % TAG_THU)).write_text(_id_gia(99), encoding="utf-8")
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode != 0 and _so_up(dg) == [], "tiền đề: đỏ TRƯỚC up\n" + p.stderr
    assert _duong_marker(goc).read_text(encoding="utf-8") == _marker_cu()
    assert _cac_stale(goc) == []


_GIT_REV_HONG = [
    ("thieu", ()),
    ("39-hex", ("# git-rev\t" + "c" * 39,)),
    ("hex-hoa", ("# git-rev\t" + "C" * 40,)),
    ("hai-dong", ("# git-rev\t" + "c" * 40, "# git-rev\t" + "d" * 40)),
]


@_khong_bash
@pytest.mark.parametrize("dong_git_rev", [c[1] for c in _GIT_REV_HONG], ids=[c[0] for c in _GIT_REV_HONG])
def test_dn3_khong_xac_dinh_duoc_sha_thi_vo_hieu_marker_cu_va_thoat_khac_0(tmp_path, dong_git_rev):
    """(3) `# git-rev` không cho ra đúng MỘT SHA 40 hex thường ⇒ SAU khi lùi xong: mã thoát ≠ 0 (đúng lý do) + marker cũ
    bị vô hiệu. `# target-rev` (SHA bản LỖI) vẫn hợp lệ trong bản kê — không được lấy nó thế chỗ."""
    goc, dg = _lui_qua_plan(tmp_path, dong_git_rev=dong_git_rev)
    p = _chay_lui(goc, dg, "apply")
    nhat_ky = (goc / ("rollback_apply_%s.log" % TAG_THU)).read_text(encoding="utf-8")
    assert nhat_ky.count("ket-qua\tDAT") == 1, "tiền đề: việc lùi container phải XONG trước phần marker\n" + p.stderr
    assert p.returncode != 0, p.stdout + p.stderr
    assert "KHÔNG xác định được SHA bản lùi" in p.stderr, p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_nginx_chua_chay_anh_ban_lui_thi_vo_hieu_khong_ghi(tmp_path):
    """(3b) RUNBOOK §8.1 Step 4: bốn dịch vụ đã lùi nhưng nginx còn ảnh bản lỗi (lùi ở Step 5b) ⇒ marker KHÔNG được ghi
    (SHA bản lùi không mô tả ảnh nginx) và marker cũ bị vô hiệu; việc lùi vẫn ĐẠT (thoát 0) để §8.1 đi tiếp."""
    goc, dg = _lui_qua_plan(tmp_path, song={"nginx": "sha256:" + "f" * 64})
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "marker CHƯA ghi" in p.stderr and "nginx" in p.stderr, p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_ghi_marker_loi_thi_vo_hieu_marker_cu_va_thoat_khac_0(tmp_path):
    """(3c) Ghi marker hỏng giữa chừng (cổng $OPS của Step 8c: không phải root) ⇒ mã thoát ≠ 0 + marker cũ bị vô hiệu."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", QLTS_TEST_UID="1000")
    assert p.returncode != 0 and "không phải root" in p.stderr, p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


# --- Sửa Codex rà mã gói dọn nhỏ (09-12-2026): K5(a), K5(b), K4(a), K4(b) ----------------------------------------------
_KHOI_LUI_DAT_MARKER_HONG = "[ROLLBACK-UP][LÙI ĐẠT — CHỈ MARKER HỎNG]"


@_khong_bash
def test_dn3_up_tra_khac_0_thi_vo_hieu_marker_cu_va_thoat_khac_0(tmp_path):
    """K5(a) `up` ĐÃ chạy nhưng trả ≠ 0 (container có thể đã đổi một phần) ⇒ marker cũ bị vô hiệu + thoát ≠ 0.

    Bản phá: dời dòng bật cờ vô hiệu (`_CAN_VO_HIEU_MARKER=1`) xuống SAU `up` ⇒ marker cũ còn nằm ở đường đọc ⇒ ca này đỏ.
    (Trước ca này `up` giả luôn trả 0 nên đột biến ấy vẫn xanh.)"""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", DG_UP_RC="1")
    assert p.returncode != 0 and "lệnh up của compose THẤT BẠI" in p.stderr, p.stdout + p.stderr
    assert len(_so_up(dg)) == 1, "tiền đề: `up` đã được gọi"
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_ban_ke_v1_khong_hang_nginx_thi_khong_ghi_thoat_0_vo_hieu(tmp_path):
    """K5(b) Bản kê v1 (làm tay §5.4, KHÔNG có hàng nginx), nginx chạy một ảnh hợp lệ bất kỳ ⇒ SHA `# git-rev` không mô tả
    được ảnh nginx ⇒ KHÔNG ghi marker, thoát 0 (lùi bốn dịch vụ đạt), marker cũ bị vô hiệu.

    Bản phá: đối chiếu bản kê BỎ QUA dịch vụ vắng (0 hàng) ⇒ marker được ghi ⇒ ca này đỏ. (Sân khấu cũ luôn là bản kê v2.)"""
    goc, dg = _lui_qua_plan(tmp_path, dich_vu=BON_DV, song={"nginx": "sha256:" + "f" * 64})
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "marker CHƯA ghi" in p.stderr, p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_nginx_khong_chay_o_buoc_4_thi_nhanh_d1_thoat_0(tmp_path):
    """K4(a) RUNBOOK §8.1 Step 4: bốn dịch vụ đã lùi nhưng nginx KHÔNG có container đang chạy ⇒ nhánh D1 (thoát 0,
    "marker CHƯA ghi", marker cũ vô hiệu) — không phải lỗi, để `|| exit 1` không cắt §8.1 trước Step 5b.

    Bản phá: bỏ phép xét trước tệp tạm (`_lech_truoc_ghi`) ⇒ vòng ghi dòng dịch vụ báo "không thấy container" ⇒ thoát ≠ 0 ⇒
    ca này đỏ."""
    goc, dg = _lui_qua_plan(tmp_path)
    (dg / "cid" / "nginx").unlink()  # `ps -q nginx` trả rỗng = không có container đang chạy
    p = _chay_lui(goc, dg, "apply")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "marker CHƯA ghi" in p.stderr and "nginx(không có container đang chạy)" in p.stderr, p.stderr
    _khang_dinh_marker_cu_da_vo_hieu(goc)


@_khong_bash
def test_dn3_marker_hong_sau_lui_dat_thi_in_khoi_lui_dat(tmp_path):
    """K4(b) Lỗi THẬT của phần marker SAU dòng "ĐẠT — bốn dịch vụ" (cổng $OPS: không phải root) ⇒ vẫn thoát ≠ 0 nhưng in
    rõ "lùi container ĐÃ ĐẠT — CHỈ marker hỏng" + việc tiếp theo (RUNBOOK §8.1 "Gặp dòng LÙI ĐẠT — CHỈ MARKER HỎNG")."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", QLTS_TEST_UID="1000")
    assert p.returncode != 0 and "không phải root" in p.stderr, "tiền đề: đỏ ở phần marker\n" + p.stderr
    assert _KHOI_LUI_DAT_MARKER_HONG in p.stderr and "Step 5b" in p.stderr, p.stderr


@_khong_bash
def test_dn3_do_do_truoc_dat_thi_khong_in_khoi_lui_dat(tmp_path):
    """K4(b) chiều ngược: đỏ ở phép ĐO (TRƯỚC dòng "ĐẠT") ⇒ KHÔNG được in "lùi container ĐÃ ĐẠT" — câu ấy sẽ bảo người trực
    đi tiếp trên một lượt lùi CHƯA đạt.

    Bản phá: bật cờ "đã đạt" trước vòng ĐO ⇒ ca này đỏ."""
    goc, dg = _lui_qua_plan(tmp_path)
    p = _chay_lui(goc, dg, "apply", DG_LECH="frontend")
    assert p.returncode != 0 and "KHÔNG lùi" in p.stderr, "tiền đề: đỏ ở phép ĐO\n" + p.stderr
    assert _KHOI_LUI_DAT_MARKER_HONG not in p.stderr, p.stderr


#: Sáu hàm chép NGUYÊN VĂN từ deploy.sh sang rollback-up.sh (một khuôn ghi marker — §7, hai bản ⇒ khoá bằng nhau).
_HAM_MARKER_CHUNG = ("_ra_dan_xuat_dich_vu", "_ra_bao_dam_dich_vu", "_ra_cong_ops", "_ra_kiem_tmp",
                     "_ra_kiem_schema_marker", "_ra_kiem_marker_vs_live")


@pytest.mark.parametrize("ten", _HAM_MARKER_CHUNG)
def test_dn3_ham_marker_trung_tung_byte_voi_deploy(ten):
    """(4) Đổi một bên mà quên bên kia ⇒ hai định dạng / hai luật marker trôi khỏi nhau."""
    assert _trich_ham_shell(_doc(DUONG_ROLLBACK_UP), ten) == _trich_ham_shell(_doc(DUONG_DEPLOY), ten), (
        "%s trong rollback-up.sh KHÁC deploy.sh — chép lại đúng từng byte từ deploy.sh" % ten)


#: Các dòng GHI marker của Step 8c (tiêu đề + dòng dịch vụ) mà rollback-up.sh dùng y nguyên.
_DONG_GHI_MARKER_CHUNG = (
    "printf '# marker-version\\t2\\n'",
    "printf '# deployed-sha\\t%s\\n' \"$_RA_SHA_MOI\"",
    "printf '# deployed-at\\t%s\\n'  \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"",
    "printf '# asset-skipped\\t%s\\n' \"$_RA_REASON_GIATRI\"",
    "printf '%s\\t%s\\t%s\\n' \"$_S\" \"$_RA_IMG_MOI\" \"$_RA_CID_MOI\" >> \"$_RA_MK_TMP\"",
)


@pytest.mark.parametrize("dong", _DONG_GHI_MARKER_CHUNG, ids=["marker-version", "deployed-sha", "deployed-at",
                                                              "asset-skipped", "dong-dich-vu"])
def test_dn3_dong_ghi_marker_trung_voi_step8c(dong):
    """(4) Dòng ghi có mặt NGUYÊN VĂN (bỏ thụt đầu dòng) ở CẢ deploy.sh lẫn rollback-up.sh."""
    for duong in (DUONG_DEPLOY, DUONG_ROLLBACK_UP):
        assert dong in {d.strip() for d in _doc(duong).splitlines()}, "%s thiếu dòng ghi marker: %s" % (duong.name, dong)


def test_dn3_ghi_marker_chi_sau_khi_do_bon_container():
    """Thứ tự: lời gọi ghi marker đứng SAU dòng ghi kết quả ĐẠT của vòng ĐO bốn container (đúng MỘT lời gọi).

    Tĩnh vì phép đối chiếu bản kê trong `_ghi_marker_sau_lui` tự đo lại ảnh mọi dịch vụ: dời lời gọi lên ngay sau `up`
    không đổi kết quả cuối ở các sân khấu trên (biến thể r2 — chỉ ca này và B27[xiv] đỏ)."""
    dong = [_bo_nhay(d).strip() for d in _doc(DUONG_ROLLBACK_UP).splitlines()]
    goi = [i for i, d in enumerate(dong) if d == "_ghi_marker_sau_lui"]
    dat = [i for i, d in enumerate(_doc(DUONG_ROLLBACK_UP).splitlines())
           if d.strip() == "printf 'ket-qua\\tDAT\\n' >> \"$NHAT_KY\""]
    assert len(goi) == 1, "cần ĐÚNG MỘT lời gọi _ghi_marker_sau_lui (thấy %d)" % len(goi)
    assert len(dat) == 1, "không thấy ĐÚNG MỘT dòng ghi 'ket-qua DAT' của vòng ĐO"
    assert goi[0] > dat[0], "marker được ghi TRƯỚC khi đo xong bốn container (dòng %d < %d)" % (goi[0] + 1, dat[0] + 1)


# --- B27[xv] — tài liệu vận hành + nguồn script (tĩnh) ---------------------------------------------------------------
def _lenh_noi_dong(van_ban: str) -> list:
    """[(số dòng đầu, lệnh)] của các lệnh nằm trong khối mã ``` của ``van_ban`` (văn xuôi nhắc tới lệnh không phải lệnh) —
    qua bộ đọc CHUNG ``_lenh_trong_khoi`` của test_nginx_template_packaging (một nguồn, §7). Nợ Codex K3 (08-12): bản riêng ở
    đây từng lệch bộ chung (không bỏ dòng chú thích giữa lệnh nối, cắt ``#`` trong nháy, nối xuyên hai khối). Truyền VĂN BẢN
    (không phải danh sách dòng): hàng rào ``` là thứ ngăn hai khối nối xuyên nhau; script ``.sh`` thì bọc trong một khối."""
    return [(so, lenh) for so, _, lenh in _nguon_chung()._lenh_trong_khoi(van_ban)]


def _la_up_ung_dung(lenh: str) -> bool:
    """``lenh`` là ``docker compose … up`` chạm dịch vụ ứng dụng — qua ``_dich_vu_cua_up`` (một nguồn với guard (d) và vế
    ``--no-deps``): ``up`` không tên = mọi dịch vụ; tên không phải dịch vụ của Compose (biến, ``{}``, gõ sai) = mọi dịch vụ."""
    up = _dich_vu_cua_up(lenh, _nguon_chung())
    return up is not None and bool(up[1])


def test_b27_xv_runbook_8_1_dung_thu_tu_va_khong_up_tay():
    lenh = _lenh_noi_dong("\n".join(_vung_8_1()))

    def vt(dieu_kien, ten):
        k = [i for i, l in lenh if dieu_kien(l)]
        assert k, "§8.1 thiếu %s" % ten
        return k

    preflight = vt(lambda l: "rollback-preflight.sh" in l and l.startswith("bash"), "rollback-preflight.sh")[0]
    plan = vt(lambda l: re.search(r"rollback-up\.sh plan\b", l), "rollback-up.sh plan")
    restore = vt(lambda l: "restore-db.sh" in l, "restore-db.sh")[0]
    apply_ = vt(lambda l: re.search(r"rollback-up\.sh apply$|rollback-up\.sh apply \|\|", l), "rollback-up.sh apply")
    apply_nd = vt(lambda l: "rollback-up.sh apply --no-deps" in l, "rollback-up.sh apply --no-deps")
    assert len(plan) == 1 and preflight < plan[0] < restore < apply_[0] < apply_nd[0], (preflight, plan, restore, apply_, apply_nd)
    up_tay = [l for i, l in lenh if i > plan[0] and _la_up_ung_dung(l)]
    assert not up_tay, "§8.1 còn `docker compose … up` gõ tay chạm dịch vụ ứng dụng sau khi lập kế hoạch lùi: %s" % up_tay


# Dạng dài thì cửa sổ đang giữ khoá chạy lại nó vẫn giữ nguyên khoá.
_DONG_GIU_KHOA_DAI = re.compile(
    r"\{ \[ /proc/self/fd/9 -ef (/run/lock/qlts-deploy\.lock) \] \|\| exec 9>>\1; \} && flock -n 9 \|\| .*\bexit 1\b")
_DONG_GIU_KHOA = re.compile(r"exec 9>>/run/lock/qlts-deploy\.lock && flock -n 9 \|\| .*\bexit 1\b")


def test_runbook_8_1_giu_khoa_deploy_tu_dau_toi_cuoi():
    """`rollback-up.sh`, `nginx-apply.sh` không tự giữ khoá nào. Thiếu khoá thì một lượt deploy, hay `rollback-keep-data.sh`, đổi
    container ngay giữa lúc đang lùi. `restore-db.sh` thì tự lấy khoá, nhưng thoát là nhả."""
    lenh = [l for _, l in _lenh_noi_dong("\n".join(_vung_8_1()))]
    giu = [i for i, l in enumerate(lenh) if _DONG_GIU_KHOA_DAI.match(l)]
    nha = [i for i, l in enumerate(lenh) if l == "exec 9>&-"]
    doi_may = [i for i, l in enumerate(lenh)
               if re.search(r"\bdocker compose\b.* (?:up|build|exec|stop) |rollback-up\.sh apply|nginx-apply\.sh|restore-db\.sh", l)]
    assert len(giu) == 1 and len(nha) == 1 and len(doi_may) > 5, (giu, nha, doi_may)
    assert giu[0] < min(doi_may) and max(doi_may) < nha[0], (giu, nha, doi_may)
    truoc_khoa = [l for l in lenh[: giu[0]] if re.search(r"\b(?:docker|git|curl|psql|bash)\b", l)]
    assert not truoc_khoa, f"đo trước khi giữ khoá thì tới lúc làm số đo có thể đã cũ: {truoc_khoa}"


def test_noi_khac_tom_tat_cach_lui_cung_bat_dau_bang_giu_khoa():
    claude = _doc(DUONG_CLAUDE_MD)
    muc = claude[claude.index("### Rollback"):]
    dau = _lenh_noi_dong(muc[: muc.index("\n---")])[0][1]
    assert _DONG_GIU_KHOA.match(dau), dau
    guide = _doc(DUONG_GUIDE)
    rb = guide[guide.index("\n## Rollback"):]
    assert "\n0. **Giữ khoá deploy** (§8.1 Step 0)" in rb and "`scripts/restore-db.sh check`" in rb


def test_b27_xv_claude_md_va_huong_dan_deploy_di_qua_script():
    claude = _doc(DUONG_CLAUDE_MD)
    muc = claude[claude.index("### Rollback"):]
    muc = muc[: muc.index("\n---")]
    assert "rollback-up.sh plan" in muc and "rollback-up.sh apply" in muc
    assert not [l for _, l in _lenh_noi_dong(muc) if _la_up_ung_dung(l)], "CLAUDE.md mục Rollback còn `up` gõ tay"
    # Codex lượt 4 K1: hướng dẫn deploy tay không còn đường dựng riêng frontend / lùi bằng checkout + build.
    lenh = _lenh_noi_dong(_doc(DUONG_GUIDE))
    le = [l for _, l in lenh if _la_up_ung_dung(l) and not all(re.search(r"(?<![\w-])%s(?![\w-])" % s, l) for s in BON_DV)
          and "frontend" in l]
    assert not le, "hướng dẫn deploy còn `up` frontend lẻ (đi vòng G2): %s" % le
    build_fe_le = [l for _, l in lenh if "docker compose" in l and " build " in l and "frontend" in l and "backend" not in l]
    assert not build_fe_le, "hướng dẫn deploy còn `build frontend` lẻ: %s" % build_fe_le
    guide = _doc(DUONG_GUIDE)
    rb = guide[guide.index("\n## Rollback"):]
    rb = rb[: rb.index("\n---")]
    assert "rollback-up.sh plan" in rb and "rollback-up.sh apply" in rb
    assert not [l for _, l in _lenh_noi_dong(rb) if "git checkout" in l or _la_up_ung_dung(l)], (
        "mục Rollback của hướng dẫn deploy còn checkout + up gõ tay"
    )


def test_b27_xv_guide_rollback_dung_thu_tu_runbook_plan_khoi_phuc_apply():
    """Codex L1b lượt 1 K5 CHẶN: mục Rollback của hướng dẫn deploy từng có khối lệnh chạy `rollback-up.sh apply` TRƯỚC khi
    phát lại CSDL — người trực dán cả khối là bật ảnh cũ trên lược đồ MỚI. Mục ấy trỏ về RUNBOOK §8.1 (một nguồn); nếu còn
    lệnh lùi trong khối mã thì phải ĐÚNG thứ tự RUNBOOK: `plan` → khôi phục CSDL → `apply`."""
    guide = _doc(DUONG_GUIDE)
    rb = guide[guide.index("\n## Rollback"):]
    rb = rb[: rb.index("\n---")]
    assert "RUNBOOK §8.1" in rb, "mục Rollback không trỏ về RUNBOOK §8.1"
    lenh = _lenh_noi_dong(rb)
    plan = [i for i, l in lenh if re.search(r"rollback-up\.sh plan\b", l)]
    khoi_phuc = [i for i, l in lenh if re.search(r"\bpg_restore\b|\bgunzip\b|\bpsql\b", l)]
    ap = [i for i, l in lenh if re.search(r"rollback-up\.sh apply\b", l)]
    if khoi_phuc or ap:
        assert plan and max(plan) < min(khoi_phuc + ap), ("khôi phục CSDL / apply đứng TRƯỚC `plan`", plan, khoi_phuc, ap)
    if khoi_phuc and ap:
        assert max(khoi_phuc) < min(ap), (
            "mục Rollback chạy `rollback-up.sh apply` TRƯỚC khi khôi phục CSDL (ảnh cũ trên lược đồ mới)", khoi_phuc, ap)


def test_b27_xv_nguon_rollback_up_mang_du_co_compose_va_preflight_khong_goi_g4():
    n = _nguon_chung()
    # script `.sh` (không có hàng rào ```) ⇒ bọc trong MỘT khối để đi qua cùng bộ đọc; `up` là lệnh con thật của compose
    # (`_doi_so_lenh_up`), không phải chữ "up" trong thông báo `die "… sau up"`
    lenh_up = [l for _, l in _lenh_noi_dong("```\n" + _doc(DUONG_ROLLBACK_UP) + "\n```") if n._doi_so_lenh_up(l) is not None]
    assert lenh_up, "rollback-up.sh không còn lệnh `up` nào — guard thành xanh rỗng"
    for l in lenh_up:
        for co in ("-f docker-compose.yml", "-f docker-compose.rollback.yml", "--env-file .env.production", "--profile production"):
            assert co in l, (co, l)
    pre = _doc(DUONG_PREFLIGHT)
    assert "nav_contract_gate" not in pre and "rollback-up" not in pre, "G4 không chạy trong preflight (V-B40)"


# --- B27[xv] lượt L2 + SỬA Codex L2 lượt 1 (owner 07-12: Q2 (b), Q3 bỏ miễn trừ g4) — `up` dịch vụ ứng dụng GÕ TAY ------
#: Tài liệu vận hành + hướng dẫn agent mà người trực / agent chép lệnh ra chạy trên production.
TAI_LIEU_LENH_TAY = (DUONG_GUIDE, DUONG_RUNBOOK, DUONG_CLAUDE_MD, _GOC / "AGENTS.md")


def _nguon_chung():
    """Bộ nhận dạng DÙNG CHUNG với guard MFA pha B (``test_nginx_template_packaging.py``, L1b lượt 2) — MỘT nguồn (§7):
    ``_doi_so_lenh_up`` / ``_service_cua_up`` (mọi cách viết ``up``, cờ có giá trị), ``_GAN_ANH_TAG`` + ``_la_tag_compose``
    (tag Compose KHỚP NGUYÊN VẸN ``qlts-<dv>`` / ``qlts-<dv>:latest``), ``_GAN_ANH_CONTAINER``, ``_GAN_TU_LENH`` (marker),
    ``_SO_BANG_HAI_BIEN`` (``=`` / ``==``, KHÔNG ``!=``), ``_la_lenh_chan`` (nhánh hỏng ``exit`` khác 0); và (nợ Codex K3 08-12)
    BỘ ĐỌC LỆNH ``_lenh_trong_khoi`` (nối ``\\``, chú thích đóng lệnh, ``#`` trong nháy là chữ — R KHÔNG còn bản riêng) cùng
    ``_moi_service_compose`` (đâu là tên dịch vụ; tên lạ ở vị trí tên ``up`` ⇒ chạm mọi dịch vụ).
    Nạp MUỘN và đổi ``skip`` lúc nạp (``_tim_goc`` không thấy gốc repo) thành ĐỎ: hai ca dưới không được im lặng bị bỏ qua."""
    try:
        from tests.unit import test_nginx_template_packaging as n
    except (Exception, pytest.skip.Exception) as e:  # `Skipped` của pytest KHÔNG phải `Exception`
        raise AssertionError("không nạp được bộ nhận dạng chung test_nginx_template_packaging: %r" % (e,)) from None
    return n


#: Lệnh có thể trỏ lại TAG giữa phép so và ``up`` (NỢ Codex L2 lượt 1: ``docker build`` trần): đứng SAU phép so ⇒ phép so
#: mất giá trị, phải so lại.
_DOI_TAG_DOCKER = re.compile(
    r"\bdocker\s+(?:buildx\s+build|image\s+(?:build|tag|pull|load|import)|build|tag|pull|load|import)\b"
)
_DOI_TAG_COMPOSE = re.compile(r"\bdocker\s+compose\b[^;&|)]*?\s(?:build|pull)(?![\w-])(?P<dv>[^;&|)]*)")
_GAN_BIEN = re.compile(r"^\s*(?:export\s+|local\s+|readonly\s+)?(?P<bien>[A-Za-z_]\w*)=")


def _co_the_doi_tag(lenh: str, dv: str, n) -> bool:
    if _DOI_TAG_DOCKER.search(lenh):
        ten = {t.split(":")[0] for t in re.findall(r"qlts-[\w.-]+", lenh)}
        return not ten or ("qlts-" + dv) in ten  # không đọc ra tên ảnh ⇒ coi như chạm mọi tag
    for m in _DOI_TAG_COMPOSE.finditer(lenh):
        ds = [t.strip("'\"") for t in m.group("dv").split() if not t.startswith("-")]
        # tên KHÔNG phải dịch vụ của Compose (qua biến `build "$DV"`, chỗ giữ `{}` / `<dich-vu>`, gõ sai) không đọc tĩnh được ⇒
        # coi như chạm mọi tag — cùng luật với `up` (NỢ Codex rà nợ `--no-deps` mục 5 và K4, §6). Giá trị của cờ build
        # (`--build-arg X=1`) cũng lọt vào `ds` ⇒ thà đỏ thừa còn hơn xanh sai.
        if not ds or dv in ds or any(t not in n._moi_service_compose() for t in ds):
            return True
    return False


#: Script đổi ẢNH container của MỌI dịch vụ ứng dụng (Codex L2 lượt 2 SỬA 2): GỌI giữa phép so và ``up`` ⇒ phép so đã cũ.
_DOI_ANH_SCRIPT = re.compile(r"(?:^|/)(?:deploy|rollback-up)\.sh$")
_TIEN_TO_LENH = {"sudo", "bash", "sh", "exec", "time", "nohup", "env", "command", "source", "."}


def _cac_doan_lenh(lenh: str) -> list:
    """MỘT chỗ (§7) tách một lệnh thành các ĐOẠN lệnh (theo ``;`` ``&&`` ``||`` ``|`` ngoặc) ⇒ ``[(tập tên biến gán trước, token
    đầu tiên ở VỊ TRÍ LỆNH)]`` — đã bỏ tiền tố ``bash`` / ``sudo`` / cờ / gán biến ``X=…``. Dùng bởi ``_goi_script_doi_anh`` và
    ``_loi_goi_nginx_apply``.

    Mở rộng tham số ``${…}`` được thay bằng một chữ TRƯỚC khi tách: ngoặc nhọn của nó KHÔNG phải ngoặc nhóm lệnh — tách theo
    nó cắt ``QLTS_NGINX_ANH_GHIM="${NGINX_ANH_GHIM:-}" bash scripts/nginx-apply.sh`` làm đôi và lời gọi biến mất (mô phỏng lượt
    vá §8.1, 08-12-2026: hai ca đỏ oan trên RUNBOOK thật; cùng khuôn đó làm ``X="${Y:-}" bash scripts/deploy.sh`` lọt khỏi
    ``_goi_script_doi_anh`` — xanh sai). Thay LẶP tới khi hết: một lượt chỉ gỡ lớp trong cùng của ``${A:-${B}}`` và ngoặc của
    lớp ngoài còn lại cắt lời gọi (Codex lượt 3b K3, 08-12-2026)."""
    while True:
        go = re.sub(r"\$\{[^{}]*\}", "_", lenh)
        if go == lenh:
            break
        lenh = go
    doan_ra = []
    for doan in re.split(r"&&|\|\||[;|(){}]", lenh):
        tu = [t.strip("'\"") for t in doan.split()]
        gan = set()
        while tu and (tu[0] in _TIEN_TO_LENH or tu[0].startswith("-") or re.match(r"^[A-Za-z_]\w*=", tu[0])):
            m = re.match(r"^([A-Za-z_]\w*)=", tu.pop(0))
            if m:
                gan.add(m.group(1))
        if tu:
            doan_ra.append((gan, tu[0]))
    return doan_ra


def _goi_script_doi_anh(lenh: str) -> bool:
    """Lệnh GỌI ``deploy.sh`` / ``rollback-up.sh`` ở vị trí LỆNH của một đoạn (``_cac_doan_lenh``) — kể cả bọc
    ``ssh prod '… && bash scripts/deploy.sh'``, có tiền tố ``bash`` / ``sudo`` / gán biến. Nhắc tên script trong câu
    ``echo "… đi đường deploy.sh"`` KHÔNG phải gọi (tài liệu thật có hàng chục câu như thế)."""
    return any(_DOI_ANH_SCRIPT.search(dau) for _, dau in _cac_doan_lenh(lenh))


def test_cac_doan_lenh_mo_rong_tham_so_khong_cat_doi_loi_goi():
    """``${…}`` gán trước lời gọi script không cắt lời gọi làm đôi (``_cac_doan_lenh``) — cả hai nơi dùng chung đều thấy lời gọi."""
    assert _goi_script_doi_anh('X="${Y:-}" bash scripts/deploy.sh')
    assert _goi_script_doi_anh('X="${A:-${B}}" bash scripts/deploy.sh')  # lồng hai lớp (lượt 3b K3)
    assert _loi_goi_nginx_apply('QLTS_NGINX_ANH_GHIM="${NGINX_ANH_GHIM:-}" bash scripts/nginx-apply.sh "$DOMAIN"') == [
        {"QLTS_NGINX_ANH_GHIM"}
    ]
    assert _loi_goi_nginx_apply('echo "đi đường QLTS_NGINX_ANH_GHIM=… nginx-apply.sh"') == []


def _ten_dich_vu_up(doi_so: list, tap: set, n) -> set:
    """Dịch vụ trong ``tap`` mà đối số của ``up`` nhắm tới — ``n._service_cua_up`` (không tên = MỌI dịch vụ; bỏ giá trị của cờ
    có giá trị; token ở VỊ TRÍ tên dịch vụ mà KHÔNG phải dịch vụ của Compose — ``"$DV"``, ``${DV}``, backtick, ``$(…)``, ``{}`` của
    ``xargs -I{}``, ``<dich-vu>``, gõ sai ``bakend`` — ⇒ MỌI dịch vụ trong ``tap``, fail-closed).

    NỢ Codex rà nợ ``--no-deps`` mục 5 + K2 / K4 (08-12): các tên ấy trước đây không đọc ra dịch vụ nào ⇒ cả guard (d) lẫn vế
    ``--no-deps`` bỏ qua lệnh. Giá trị của cờ (``--wait-timeout "$T"``) KHÔNG phải tên dịch vụ ⇒ không tính (vị trí tên do CHÍNH
    ``n._service_cua_up`` quyết, không chép lại luật bỏ cờ; "đâu là dịch vụ" do ``n._moi_service_compose`` quyết). MỘT chỗ cho
    cả hai guard."""
    return n._service_cua_up(doi_so, set(tap), n._moi_service_compose())


def _dich_vu_cua_up(lenh: str, n):
    """Dịch vụ ứng dụng mà một lệnh ``docker compose … up`` chạm (``up`` không tên dịch vụ = MỌI dịch vụ; tên KHÔNG phải dịch vụ
    của Compose — qua biến, ``{}``, ``<dich-vu>``, gõ sai — = MỌI dịch vụ); không phải ``up`` ⇒ ``None``. MỘT chỗ đọc cho cả bộ dò ``up`` lẫn mốc "``up`` gần nhất" của ``_co_so_tag_truoc``."""
    # "..." viết tắt cờ đứng giữa `docker compose` và `up`: N `_doi_so_lenh_up` tự bỏ (một chỗ, §7 — lượt 3b).
    doi_so = n._doi_so_lenh_up(lenh)
    if doi_so is None:
        return None
    doi_so = [t.strip("'\"") for t in doi_so]  # lệnh bọc trong `ssh prod '…'`: token cuối mang dấu nháy
    return doi_so, sorted(_ten_dich_vu_up(doi_so, set(BON_DV), n))


def _la_moc_doi_container(lenh: str, dv: str, n) -> bool:
    """Lệnh TẠO LẠI / đổi ảnh container ``qlts-<dv>-1``: một ``up`` chạm ``dv``, hoặc ``deploy.sh`` / ``rollback-up.sh`` (chạm cả
    bốn dịch vụ). Phép so đứng TRƯỚC mốc ấy đã được "dùng" — container sau mốc có thể là ảnh khác (Codex L2 lượt 2 SỬA 2)."""
    if _goi_script_doi_anh(lenh):
        return True
    up = _dich_vu_cua_up(lenh, n)
    return up is not None and dv in up[1]


def _co_so_tag_truoc(truoc: list, dv: str, n) -> bool:
    """Trong ``truoc`` (các lệnh ĐỨNG TRƯỚC ``up``, cùng khối, theo thứ tự) có phép so CHẶN giữa image ID của TAG Compose của
    ``dv`` (gán bằng lệnh CHẶN — tag thiếu thì biến không rỗng-bằng-rỗng) và ảnh container ``qlts-<dv>-1`` đang chạy hoặc dòng
    ``dv`` của marker — mọi biến gán TRƯỚC phép so, và SAU lệnh cuối cùng có thể trỏ lại tag ấy.

    Codex L2 lượt 2 SỬA 2: mỗi ``up`` cần phép so RIÊNG — phép so phải đứng SAU cả ``up`` / ``deploy.sh`` / ``rollback-up.sh``
    gần nhất chạm ``dv`` (``_la_moc_doi_container``). Trước đây phép so T+0:15 của dòng thời gian RUNBOOK (một khối) vẫn được tính
    cho ``up`` T+3:15 dù giữa hai lần ``up`` đã deploy ảnh MỚI ⇒ xoá bản chép thứ hai (trông như thừa) mà R vẫn xanh."""
    moc = max(
        (i for i, l in enumerate(truoc) if _co_the_doi_tag(l, dv, n) or _la_moc_doi_container(l, dv, n)), default=-1
    )
    tag, anh = set(), set()
    for l in truoc[moc + 1:]:
        m = n._GAN_ANH_TAG.match(l)
        if m and n._la_tag_compose(m.group("dich").strip("'\""), dv) and n._la_lenh_chan(l):
            tag.add(m.group("bien"))
            anh.discard(m.group("bien"))
            continue
        m = n._GAN_ANH_CONTAINER.match(l)
        if m and m.group("dich").strip("'\"") == "qlts-%s-1" % dv:
            anh.add(m.group("bien"))
            tag.discard(m.group("bien"))
            continue
        m = n._GAN_TU_LENH.match(l)
        if m and "marker" in m.group("than").lower() and re.search(r"[\"']%s[\"']" % re.escape(dv), m.group("than")):
            anh.add(m.group("bien"))
            tag.discard(m.group("bien"))
            continue
        m = _GAN_BIEN.match(l)
        if m:  # gán lại bằng thứ khác ⇒ giá trị đã đo mất
            tag.discard(m.group("bien"))
            anh.discard(m.group("bien"))
            continue
        if n._la_lenh_chan(l):
            for so_sanh in n._SO_BANG_HAI_BIEN.finditer(l.split("||", 1)[0]):
                cap = {so_sanh.group("a"), so_sanh.group("b")}
                if cap & tag and cap & anh:
                    return True
    return False


#: Ngoại lệ ĐÓNG — (tên tệp, lệnh ``up`` NGUYÊN VĂN đã gộp khoảng trắng) ➜ vế được miễn. Mỗi cặp phải gặp ĐÚNG MỘT lần
#: (chết ⇒ dọn; chép lần hai, hay chép sang tệp khác ⇒ đỏ).
_UP_CA_HE = (
    "docker compose -f docker-compose.yml --env-file .env.production --profile production "
    "up -d --wait postgres redis backend celery-worker celery-beat frontend"
)
#: Dòng chặn BẮT BUỘC đứng NGAY TRƯỚC lệnh bật cả hệ (Codex L2 lượt 2 K4 / N3, owner R-L2-C3): lệnh ấy không `--no-build`,
#: không so TAG ⇒ chỉ hợp lệ khi CHƯA có container backend nào; trên hệ đang chạy nó dựng lại từ tag latest (đúng rủi ro Q2).
_CHAN_HE_DANG_CHAY = (
    '[ -z "$(docker ps -aq --filter name=qlts-backend)" ] '
    '|| { echo "Đã có hệ chạy — đổi ảnh qua scripts/deploy.sh"; exit 1; }'
)
_NGOAI_LE_UP_UNG_DUNG = {
    # Bật CẢ HỆ: khối đọc-hiểu Step 4 / 7 của deploy.sh (GUIDE, ngay sau `build` đủ năm ảnh) và tóm tắt "Production" của
    # CLAUDE.md. Lần bật đầu KHÔNG có container đang chạy để so; mọi lần ĐỔI ẢNH đi qua scripts/deploy.sh (G2 / G3, Step 3b).
    # Miễn cả hai vế CHỈ KHI lệnh đứng ngay trước (cùng khối) là `_CHAN_HE_DANG_CHAY` — thiếu / khác ⇒ đỏ.
    ("PRODUCTION_DEPLOY_GUIDE.md", _UP_CA_HE): "ca-hai-ve-khi-chua-co-he",
    ("CLAUDE.md", _UP_CA_HE): "ca-hai-ve-khi-chua-co-he",
    # DEV: không `-f`, Compose tự nạp docker-compose.override.yml — không phải lệnh production.
    ("CLAUDE.md", "docker compose up -d"): "ca-hai-ve",
    # GUIDE mục 6b "đường B" bước 3 — ĐANG CẤM chạy trên production (R152). `--no-build` + so container↔marker trước / sau
    # đã có; so TAG là NỢ owner ngoài L1b (bàn giao L1b §23.3) — cùng lệnh với `_NGOAI_LE_KHONG_SO_TAG` của guard MFA.
    (
        "PRODUCTION_DEPLOY_GUIDE.md",
        "docker compose -f docker-compose.yml --env-file .env.production --profile production "
        "up -d --no-deps --no-build --wait celery-worker",
    ): "chi-ve-so-tag",
}


def _up_ung_dung_vi_pham(van_ban: str, ten_tep: str) -> tuple:
    """Mọi lệnh ``docker compose … up`` chạm backend / celery-worker / celery-beat / frontend (``up`` không tên dịch vụ = MỌI
    dịch vụ) trong khối mã phải (i) có ``--no-build`` VÀ (ii) đứng SAU — CÙNG khối, đơn vị người trực chép — một phép so CHẶN
    ``[ "$TAG" = "$ANH" ] || { …; exit 1; }`` cho ĐÚNG từng dịch vụ ấy (``_co_so_tag_truoc``). ``up`` qua
    ``docker-compose.rollback.yml`` ⇒ đỏ thẳng: lùi CHỈ qua scripts/rollback-up.sh. KHÔNG còn miễn trừ "có
    ``nav_contract_gate.py g4`` trước ``up``" (owner Q3 07-12): g4 so HỢP ĐỒNG, không so ẢNH; dán tay ``g4 … || true`` hay
    ``g4 …; up`` thì lệnh sau vẫn chạy.
    → (phạm, ngoại lệ đã gặp, số ``up`` chạm dịch vụ ứng dụng, số ``up`` qua ĐỦ hai vế mà không nhờ ngoại lệ)."""
    n = _nguon_chung()
    lenh = n._lenh_trong_khoi(van_ban)
    pham, gap, so_up, so_dat = [], [], 0, 0
    for vt, (so, khoi, l) in enumerate(lenh):
        up = _dich_vu_cua_up(l, n)
        if up is None:
            continue
        doi_so, dv = up
        if not dv:
            continue
        so_up += 1
        noi = "%s:%d" % (ten_tep, so)
        if "docker-compose.rollback.yml" in l:
            pham.append("%s: `up` %s gõ tay qua docker-compose.rollback.yml — lùi CHỈ qua scripts/rollback-up.sh" % (noi, dv))
            continue
        khoa = (ten_tep, l)
        mien = _NGOAI_LE_UP_UNG_DUNG.get(khoa)
        if mien:
            gap.append(khoa)
        if mien == "ca-hai-ve-khi-chua-co-he":
            ngay_truoc = lenh[vt - 1] if vt > 0 else None
            if ngay_truoc is None or ngay_truoc[1] != khoi or ngay_truoc[2] != _CHAN_HE_DANG_CHAY:
                pham.append("%s: bật cả hệ (%s) thiếu dòng chặn `%s` NGAY TRƯỚC, cùng khối — trên hệ đang chạy lệnh này dựng "
                            "lại từ tag latest" % (noi, ", ".join(dv), _CHAN_HE_DANG_CHAY))
            continue
        if mien == "ca-hai-ve":
            continue
        loi = []
        if "--no-build" not in doi_so:
            loi.append("%s: `up` chạm %s thiếu `--no-build` (thiếu thì `up` có thể DỰNG ảnh mới)" % (noi, ", ".join(dv)))
        if mien != "chi-ve-so-tag":
            truoc = [x for _, k, x in lenh[:vt] if k == khoi]
            loi += [
                "%s: `up` chạm %s mà TRƯỚC nó, cùng khối, không có phép so CHẶN image ID của TAG qlts-%s:latest với ảnh "
                "container đang chạy / marker" % (noi, s, s)
                for s in dv
                if not _co_so_tag_truoc(truoc, s, n)
            ]
        pham += loi
        so_dat += 0 if (loi or mien) else 1
    return pham, gap, so_up, so_dat


def test_b27_xv_up_ung_dung_go_tay_phai_no_build_va_so_tag():
    """Owner 07-12 (Q2 (b)): ``up`` gõ tay CHỈ được đổi ENV, không được đổi ẢNH. Thiếu ``--no-build`` thì ``up`` có thể DỰNG
    ảnh mới; có ``--no-build`` thì Compose tạo container từ TAG ``qlts-<dv>:latest`` — mà một lượt deploy.sh dừng sau Step 4
    (build) để lại tag trỏ ẢNH ỨNG VIÊN chưa qua G3 trong khi container đang chạy vẫn ảnh cũ. Cần gạt đóng băng (RUNBOOK
    §6.1b) chạy đúng lúc ấy là đưa ảnh ứng viên lên (backend tự ``alembic upgrade head``) — đi vòng G2 / G3 và Step 3b, không
    log nào báo. Q3: bỏ miễn trừ g4. Từ lượt L2 giao diện đòi hợp đồng menu > 0 (neo giữ)."""
    doi = json.loads((_GOC / "frontend" / "nav-contract.json").read_text(encoding="utf-8"))["required_nav_contract"]
    assert doi > 0, "giao diện chưa đòi hợp đồng — khoá này vẫn phải chạy (NỢ L1b), nhưng neo L2 đã đổi"
    pham, gap, so_up, so_dat, so_compose = [], [], 0, 0, 0
    for duong in TAI_LIEU_LENH_TAY:
        assert duong.is_file(), "thiếu %s" % duong
        van_ban = _doc(duong)
        so_compose += sum(1 for _, _, l in _nguon_chung()._lenh_trong_khoi(van_ban) if "docker compose" in l)
        p, g, u, d = _up_ung_dung_vi_pham(van_ban, duong.name)
        pham, gap, so_up, so_dat = pham + p, gap + g, so_up + u, so_dat + d
    # Thứ tự khẳng định: phạm TRƯỚC (đỏ đúng lý do), rồi neo, rồi ngoại lệ.
    assert not pham, "`up` gõ tay chạm dịch vụ ứng dụng không chứng minh được là CHỈ đổi env:\n  " + "\n  ".join(pham)
    # neo — không xanh rỗng (8 `up` chạm dịch vụ ứng dụng, 4 qua đủ hai vế: RUNBOOK 2, CLAUDE.md 1, GUIDE MFA 1). Cần gạt đóng băng không
    # còn gõ tay: hai vế ấy của `scripts/admission-freeze.sh` do các ca `test_can_gat_…` ở test_nginx_template_packaging.py giữ.
    assert so_compose >= 20, "bộ đọc lệnh đã mù: %d lệnh compose" % so_compose
    assert so_up >= 8 and so_dat >= 4, "bộ đọc `up` đã mù: %d `up` chạm dịch vụ ứng dụng, %d qua đủ hai vế" % (so_up, so_dat)
    assert sorted(gap) == sorted(_NGOAI_LE_UP_UNG_DUNG), (
        "ngoại lệ phải gặp ĐÚNG MỘT lần mỗi cặp (chết ⇒ dọn; chép lần hai ⇒ đỏ): %s" % gap
    )


_KHOI = "```bash\n%s\n```\n"
_F = "docker compose -f docker-compose.yml --env-file .env.production --profile production"
_CHAN = ' \\\n    || { echo "DUNG LAI"; exit 1; }'
_GAN_TRUOC = "TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1)" + _CHAN
_GAN_TAG = "TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest)" + _CHAN
_SO_TAG = '[ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ]' + _CHAN
_UP_NB = _F + " up -d --no-deps --no-build --wait backend"
_SACH = "\n".join((_GAN_TRUOC, _GAN_TAG, _SO_TAG, _UP_NB))
_G4 = "python3 -I scripts/nav_contract_gate.py g4 --frontend-contract fc.json --manifest-absent --backend-contract nc.py"
_THIEU_NB = "thiếu `--no-build`"
_THIEU_SO = "không có phép so CHẶN"


def _tien_so_anh(dich_vu: str, hau_to: str) -> str:
    """Ba dòng so ảnh (container ↔ tag ↔ phép so CHẶN) cho MỘT dịch vụ; biến mang hậu tố riêng để bốn khối đứng chung một khối mã."""
    return "\n".join((
        "TRUOC_%s=$(docker inspect -f '{{.Image}}' qlts-%s-1)" % (hau_to, dich_vu) + _CHAN,
        "TAG_%s=$(docker image inspect -f '{{.Id}}' qlts-%s:latest)" % (hau_to, dich_vu) + _CHAN,
        '[ -n "$TRUOC_%s" ] && [ "$TAG_%s" = "$TRUOC_%s" ]' % (hau_to, hau_to, hau_to) + _CHAN,
    ))


#: Phép so ảnh cho CẢ BỐN dịch vụ ứng dụng: dùng cho hàng mà `up` chạm mọi dịch vụ (đối số lạ như ``\\``) nhưng chỉ được phạm
#: ĐÚNG MỘT bất biến (thiếu `--no-build`), không kéo thêm lý do "thiếu phép so" của ba dịch vụ kia.
_TIEN_4 = "\n".join(_tien_so_anh(s, v) for s, v in (
    ("backend", "BE"), ("celery-worker", "CW"), ("celery-beat", "CB"), ("frontend", "FE")))
_UP_4_THIEU_NB = _F + " up -d --no-deps --wait backend celery-worker celery-beat frontend"
_UP_4 = _UP_4_THIEU_NB.replace("--wait", "--no-build --wait")

#: (tên, văn bản, lý do đỏ — None = sạch). Mỗi mẫu âm vi phạm ĐÚNG MỘT bất biến; mọi dòng phạm phải mang ĐÚNG lý do ấy.
_MAU_UP = [
    ("sach-so-container", _KHOI % _SACH, None),
    ("sach-so-marker", _KHOI % "\n".join((
        "MARKER=/opt/qlts-ops/rollback/last-deploy.marker",
        "GHI_BE=$(awk -F'\\t' '$1==\"backend\"{print $2}' \"$MARKER\")",
        _GAN_TAG, '[ "$TAG_BE" = "$GHI_BE" ]' + _CHAN, _UP_NB)), None),
    ("a-up-thieu-no-build", _KHOI % _SACH.replace(" --no-build", ""), _THIEU_NB),
    ("a2-up-build-mot-lenh", _KHOI % _SACH.replace("--no-build", "--build"), _THIEU_NB),
    ("b-no-build-thieu-so-anh", _KHOI % "\n".join((_GAN_TRUOC, _GAN_TAG, _UP_NB)), _THIEU_SO),
    ("c-so-backend-up-celery-beat", _KHOI % _SACH.replace("--wait backend", "--wait celery-beat"), "chạm celery-beat mà TRƯỚC"),
    ("d-g4-or-true-roi-up", _KHOI % (_G4 + " || true\n" + _UP_NB), _THIEU_SO),
    ("d2-g4-cham-phay-up-cung-dong", _KHOI % (_G4 + "; " + _UP_NB), _THIEU_SO),
    ("e-so-khong-chan", _KHOI % _SACH.replace(_SO_TAG, _SO_TAG.replace(" exit 1;", "")), _THIEU_SO),
    ("f-so-truoc-khi-gan", _KHOI % "\n".join((_SO_TAG, _GAN_TRUOC, _GAN_TAG, _UP_NB)), _THIEU_SO),
    ("g-docker-build-tran-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, "docker build -t qlts-backend:latest Backend_FastAPI\n" + _UP_NB), _THIEU_SO),
    ("h-ssh-prod-boc-nhay", _KHOI % ("ssh prod 'cd /opt/qlts && " + _UP_NB + "'"), _THIEU_SO),
    ("i-so-tag-lui-khong-phai-tag-compose", _KHOI % _SACH.replace("qlts-backend:latest", "qlts-backend:pre-x"), _THIEU_SO),
    ("j-gan-tag-khong-chan", _KHOI % _SACH.replace(_GAN_TAG, _GAN_TAG.replace(_CHAN, "")), _THIEU_SO),
    ("k-up-qua-tep-rollback", _KHOI % _SACH.replace(_F, _F.replace("-f docker-compose.yml", "-f docker-compose.yml -f "
                                                                       "docker-compose.rollback.yml")), "rollback-up.sh"),
    ("l-up-khong-ten-dich-vu-la-moi-dich-vu", _KHOI % _SACH.replace("--wait backend", "--wait"), _THIEU_SO),
    ("m-ba-cham-giua-co-va-up", _KHOI % _SACH.replace(_UP_NB, "docker compose -f docker-compose.yml ... up -d --no-deps "
                                                              "--wait backend"), _THIEU_NB),
    ("n-so-o-khoi-khac", _KHOI % "\n".join((_GAN_TRUOC, _GAN_TAG, _SO_TAG)) + "\nvăn xuôi\n\n" + _KHOI % _UP_NB, _THIEU_SO),
    ("o-up-dich-vu-ngoai-ung-dung", _KHOI % (_F + " --profile candidate up -d --no-deps nginx-candidate"), None),
    ("p-lenh-trong-van-xuoi-khong-tinh", _UP_NB.replace(" --no-build", "") + "\n", None),
    # Codex L2 lượt 2 SỬA 2 — mỗi `up` một phép so RIÊNG, đứng sau `up` / deploy.sh / rollback-up.sh gần nhất của cùng dịch vụ.
    ("q-hai-up-mot-khoi-mot-phep-so", _KHOI % (_SACH + "\n" + _UP_NB), _THIEU_SO),
    ("q2-deploy-sh-giua-so-va-up", _KHOI % _SACH.replace(_UP_NB, "bash scripts/deploy.sh\n" + _UP_NB), _THIEU_SO),
    ("q3-rollback-up-sh-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, "QLTS_ROLLBACK_TAG=pre-x bash scripts/rollback-up.sh apply\n" + _UP_NB), _THIEU_SO),
    ("q4-ssh-deploy-sh-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, "ssh prod 'cd /opt/qlts && bash scripts/deploy.sh'\n" + _UP_NB), _THIEU_SO),
    ("r3-echo-nhac-deploy-sh-khong-phai-goi", _KHOI % _SACH.replace(
        "DUNG LAI", "DUNG LAI — KHÔNG dựng lại, đi đường deploy.sh hoặc rollback-up.sh"), None),
    ("r-hai-up-hai-phep-so", _KHOI % (_SACH + "\n" + _SACH), None),
    ("r2-up-dich-vu-khac-khong-dung-phep-so", _KHOI % _SACH.replace(
        _UP_NB, _F + " --profile candidate up -d --no-deps nginx-candidate\n" + _UP_NB), None),
    # NỢ Codex rà nợ `--no-deps` mục 4 — chú thích chen giữa lệnh nối `\`: bash đóng lệnh ở chú thích ⇒ `--no-build` sau nó
    # KHÔNG thuộc `up` (tên dịch vụ đặt TRƯỚC chú thích để phép so TAG của backend vẫn khớp — chỉ thiếu `--no-build`).
    ("s-chu-thich-thut-dau-chen-giua-noi-dong", _KHOI % _SACH.replace(
        _UP_NB, _F + " up -d --no-deps --wait backend \\\n    # ghi chú\n    --no-build"), _THIEU_NB),
    ("s2-chu-thich-cot-0-chen-giua-noi-dong", _KHOI % _SACH.replace(
        _UP_NB, _F + " up -d --no-deps --wait backend \\\n# ghi chú\n    --no-build"), _THIEU_NB),
    ("s3-gach-truoc-chu-thich-cuoi-dong-khong-noi", _KHOI % _SACH.replace(
        _UP_NB, _F + " up -d --no-deps --wait backend \\  # ghi chú\n    --no-build"), _THIEU_NB),
    ("sach-chu-thich-dung-truoc-lenh-noi", _KHOI % _SACH.replace(
        _UP_NB, "# ghi chú\n" + _F + " up -d --no-deps \\\n    --no-build --wait backend"), None),
    ("sach-chu-thich-cuoi-dong-sau-lenh-noi-hoan-chinh", _KHOI % _SACH.replace(
        _UP_NB, _F + " up -d --no-deps \\\n    --no-build --wait backend  # ghi chú"), None),
    # NỢ Codex rà nợ `--no-deps` mục 5 — tên dịch vụ qua biến ⇒ MỌI dịch vụ: phép so chỉ có cho backend ⇒ thiếu cho ba dịch vụ kia.
    ("t-ten-dich-vu-qua-bien-nhay-kep", _KHOI % _SACH.replace("--wait backend", '--wait "$DV"'), _THIEU_SO),
    ("t2-ten-dich-vu-ngoac-nhon", _KHOI % _SACH.replace("--wait backend", "--wait ${DV}"), _THIEU_SO),
    ("t3-ten-dich-vu-backtick", _KHOI % _SACH.replace("--wait backend", "--wait `cat dv.txt`"), _THIEU_SO),
    ("t4-ten-dich-vu-lenh-con", _KHOI % _SACH.replace("--wait backend", "--wait $(cat dv.txt)"), _THIEU_SO),
    ("t5-compose-build-ten-qua-bien-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, _F + ' build "$DV"\n' + _UP_NB), _THIEU_SO),
    ("t6-compose-build-backtick-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, _F + " build `cat dv.txt`\n" + _UP_NB), _THIEU_SO),
    ("sach-bien-o-gia-tri-co-khong-phai-ten", _KHOI % _SACH.replace(
        "--wait backend", '--wait --wait-timeout "$T" backend'), None),
    # NỢ Codex K3 / K4 (08-12) — bộ đọc CHUNG (N): `#` TRONG nháy không phải chú thích. Bản cũ cắt nửa dòng ở `  #` ⇒ không thấy `up`.
    ("u-nhay-chua-thang-trong-nhay-khong-phai-chu-thich", _KHOI % _SACH.replace(
        _UP_NB, 'echo "b1  # x" && ' + _UP_NB.replace(" --no-build", "")), _THIEU_NB),
    ("sach-nhay-chua-thang-sau-lenh-hoan-chinh", _KHOI % _SACH.replace(_UP_NB, _UP_NB + ' && echo "b1  # x"'), None),
    # `\\` cuối dòng là một dấu `\` đã thoát — bash KHÔNG nối; bản cũ nối ⇒ `--no-build` ở dòng sau được tính. `\\` là đối số lạ ⇒
    # `up` chạm mọi dịch vụ ⇒ dùng `_TIEN_4` (phép so đủ bốn dịch vụ) để hàng chỉ còn MỘT lý do đỏ.
    ("sach-bon-dich-vu-du-phep-so", _KHOI % (_TIEN_4 + "\n" + _UP_4), None),
    ("u2-hai-gach-cuoi-dong-khong-noi", _KHOI % (_TIEN_4 + "\n" + _UP_4_THIEU_NB + " \\\\\n    --no-build"), _THIEU_NB),
    ("sach-ba-gach-cuoi-dong-van-noi", _KHOI % (_TIEN_4 + "\n" + _UP_4_THIEU_NB + " \\\\\\\n    --no-build"), None),
    # Tên KHÔNG phải dịch vụ của Compose ở vị trí tên ⇒ chạm mọi dịch vụ (fail-closed): gõ sai, `xargs -I{}`, chỗ giữ `<dich-vu>`.
    ("u3-ten-go-sai", _KHOI % _SACH.replace("--wait backend", "--wait bakend"), _THIEU_SO),
    ("u4-xargs-ngoac-nhon-rong", _KHOI % _SACH.replace(
        _UP_NB, "echo backend | xargs -I{} " + _F + " up -d --no-deps --no-build --wait {}"), _THIEU_SO),
    ("u5-ten-giu-cho", _KHOI % _SACH.replace("--wait backend", "--wait <dich-vu>"), _THIEU_SO),
    # §6: cùng câu hỏi ở `docker compose build/pull <tên>` giữa phép so và `up` — tên lạ ⇒ chạm mọi tag ⇒ phép so mất giá trị.
    ("t7-compose-build-ten-go-sai-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, _F + " build bakend\n" + _UP_NB), _THIEU_SO),
    ("t8-compose-build-xargs-giua-so-va-up", _KHOI % _SACH.replace(
        _UP_NB, "echo backend | xargs -I{} " + _F + " build {}\n" + _UP_NB), _THIEU_SO),
    ("sach-compose-build-ten-that-dich-vu-khac", _KHOI % _SACH.replace(
        _UP_NB, _F + " build nginx\n" + _UP_NB), None),
]


def test_b27_xv_moi_up_mot_phep_so_rieng_dong_bi_bat_la_up_thu_hai():
    """Codex L2 lượt 2 SỬA 2 (khuôn dòng thời gian RUNBOOK T+0:15 / T+3:15): hai ``up`` backend cùng khối, một phép so ⇒ ĐÚNG
    MỘT dòng phạm, ở ``up`` THỨ HAI (dòng 9 của mẫu); ``up`` thứ nhất vẫn đạt nhờ phép so của chính nó."""
    pham, gap, so_up, so_dat = _up_ung_dung_vi_pham(_KHOI % (_SACH + "\n" + _UP_NB), "mau.md")
    assert (gap, so_up, so_dat) == ([], 2, 1), (gap, so_up, so_dat)
    assert len(pham) == 1 and pham[0].startswith("mau.md:9: ") and _THIEU_SO in pham[0], pham


_THIEU_CHAN_HE = "thiếu dòng chặn"
#: (tên, văn bản bọc lệnh bật cả hệ, lý do đỏ — None = sạch). Ngoại lệ đóng tính theo TÊN TỆP ⇒ mẫu đặt tên "CLAUDE.md".
_MAU_CA_HE = [
    ("sach-dong-chan-ngay-truoc", _KHOI % (_CHAN_HE_DANG_CHAY + "\n" + _UP_CA_HE), None),
    ("sach-chu-thich-giua-khong-tinh", _KHOI % (_CHAN_HE_DANG_CHAY + "\n# ghi chú\n" + _UP_CA_HE), None),
    ("a-thieu-dong-chan", _KHOI % _UP_CA_HE, _THIEU_CHAN_HE),
    ("b-dong-chan-khong-exit", _KHOI % (_CHAN_HE_DANG_CHAY.replace(" exit 1;", "") + "\n" + _UP_CA_HE), _THIEU_CHAN_HE),
    ("c-mot-lenh-chen-giua", _KHOI % (_CHAN_HE_DANG_CHAY + "\necho tiep\n" + _UP_CA_HE), _THIEU_CHAN_HE),
    ("d-dong-chan-o-khoi-khac", _KHOI % _CHAN_HE_DANG_CHAY + "\nvăn xuôi\n\n" + _KHOI % _UP_CA_HE, _THIEU_CHAN_HE),
    ("e-dong-chan-dung-sau", _KHOI % (_UP_CA_HE + "\n" + _CHAN_HE_DANG_CHAY), _THIEU_CHAN_HE),
]


@pytest.mark.parametrize("ten,van_ban,ly_do", _MAU_CA_HE, ids=[c[0] for c in _MAU_CA_HE])
def test_b27_xv_bat_ca_he_doi_dong_chan_ngay_truoc(ten, van_ban, ly_do):
    """Codex L2 lượt 2 N3: ngoại lệ "bật cả hệ" ĐÒI dòng chặn hệ-đang-chạy đứng ngay trước (cùng khối). Hằng dòng chặn tự nó phải
    là lệnh CHẶN theo bộ nhận dạng chung (sửa hằng thành `|| echo …` cùng lúc với tài liệu ⇒ đỏ ở đây)."""
    assert _nguon_chung()._la_lenh_chan(_CHAN_HE_DANG_CHAY), "_CHAN_HE_DANG_CHAY không còn là lệnh CHẶN"
    pham, gap, so_up, _ = _up_ung_dung_vi_pham(van_ban, "CLAUDE.md")
    assert (gap, so_up) == ([("CLAUDE.md", _UP_CA_HE)], 1), (ten, gap, so_up)
    if ly_do is None:
        assert pham == [], (ten, pham)
    else:
        assert len(pham) == 1 and ly_do in pham[0], (ten, ly_do, pham)


@pytest.mark.parametrize("ten,van_ban,ly_do", _MAU_UP, ids=[c[0] for c in _MAU_UP])
def test_b27_xv_bo_do_up_ung_dung_mau(ten, van_ban, ly_do):
    pham, gap, _, _ = _up_ung_dung_vi_pham(van_ban, "mau.md")
    assert gap == [], (ten, gap)
    if ly_do is None:
        assert pham == [], (ten, pham)
    else:
        assert pham and all(ly_do in p for p in pham), (ten, ly_do, pham)


# --- B27[xv] NỢ 7 Codex L2 lượt 3 (owner 07-12) — `up` gõ tay chạm dịch vụ ứng dụng phải mang `--no-deps` --------------------
def _phu_thuoc_bac_cau() -> dict:
    """{dịch vụ: tập dịch vụ nó phụ thuộc BẮC CẦU theo ``depends_on``} — đọc ``docker-compose.yml`` bằng ``yaml.safe_load``
    (giải merge key: ``nginx`` lấy cấu hình qua anchor). MỘT nguồn: đồ thị lấy từ tệp Compose, không chép tay."""
    sv = yaml.safe_load(_doc(DUONG_COMPOSE))["services"]
    truc_tiep = {}
    for ten, cau in sv.items():
        d = (cau or {}).get("depends_on") or []
        truc_tiep[ten] = set(d) if isinstance(d, (dict, list)) else set()
    kin = {}
    for ten, dau in truc_tiep.items():
        da, cho = set(), list(dau)
        while cho:
            x = cho.pop()
            if x not in da:
                da.add(x)
                cho.extend(truc_tiep.get(x, ()))
        kin[ten] = da
    return kin


#: Ngoại lệ ĐÓNG của vế ``--no-deps`` — (tên tệp, lệnh ``up`` NGUYÊN VĂN đã gộp khoảng trắng) ➜ lý do; mỗi cặp gặp ĐÚNG MỘT
#: lần. CHỈ được là cặp mà ``_NGOAI_LE_UP_UNG_DUNG`` đã miễn CẢ HAI vế (ca thật khoá điều này) — không mở cửa mới.
_MIEN_NO_DEPS = {
    # Bật cả hệ LẦN ĐẦU: lệnh đã ghi TÊN mọi phụ thuộc (postgres redis backend …) ⇒ `--no-deps` không bớt được dịch vụ nào,
    # lại có thể khiến Compose bỏ thứ tự chờ `service_healthy` giữa chúng [SUY]. Chỉ hợp lệ khi CHƯA có container backend:
    # dòng chặn `_CHAN_HE_DANG_CHAY` đứng ngay trước — guard (d) (`…_phai_no_build_va_so_tag`) canh vế ấy.
    ("PRODUCTION_DEPLOY_GUIDE.md", _UP_CA_HE): "bat-ca-he-lan-dau",
    ("CLAUDE.md", _UP_CA_HE): "bat-ca-he-lan-dau",
    # DEV (không `-f`, Compose tự nạp docker-compose.override.yml): không phải lệnh production, không có tag ứng viên nào.
    ("CLAUDE.md", "docker compose up -d"): "dev",
}
_THIEU_NO_DEPS = "thiếu `--no-deps`"


def _up_thieu_no_deps(van_ban: str, ten_tep: str) -> tuple:
    """Mọi ``docker compose … up`` trong khối mã mà tập dịch vụ nó dựng — dịch vụ có tên (không tên = MỌI dịch vụ) CỘNG phụ
    thuộc bắc cầu theo ``depends_on`` — chạm backend / celery-worker / celery-beat / frontend phải mang ``--no-deps`` trong
    ĐỐI SỐ CỦA CHÍNH lệnh ``up`` ấy: ``--no-deps`` của lệnh khác cùng dòng / cùng khối KHÔNG tính.

    NỢ 7 Codex L2 lượt 3: celery-worker, celery-beat, frontend (và nginx, certbot) phụ thuộc backend; guard (d) chỉ đòi phép
    so TAG cho dịch vụ CÓ TÊN trong lệnh. ``up`` thiếu ``--no-deps`` thì Compose dựng kèm phụ thuộc — và có thể dựng LẠI nó khi
    lệch, kể cả lệch vì tag đã dời [SUY theo tài liệu Compose; PHẢI-ĐO trên Compose của VPS] ⇒ backend lên ảnh ứng viên rồi
    tự ``alembic upgrade head`` (rủi ro Q2 qua cửa sau).
    → (phạm, ngoại lệ đã gặp, số ``up`` chạm dịch vụ ứng dụng, số ``up`` ấy có ``--no-deps``)."""
    n = _nguon_chung()
    kin = _phu_thuoc_bac_cau()
    pham, gap, so_up, so_co = [], [], 0, 0
    for so, _, l in n._lenh_trong_khoi(van_ban):
        up = _dich_vu_cua_up(l, n)
        if up is None:
            continue
        doi_so = up[0]
        co_ten = _ten_dich_vu_up(doi_so, set(kin), n)
        cham = sorted({d for s in co_ten for d in kin[s] | {s}} & set(BON_DV))
        if not cham:
            continue
        so_up += 1
        if "--no-deps" in doi_so:
            so_co += 1
            continue
        khoa = (ten_tep, l)
        if khoa in _MIEN_NO_DEPS:
            gap.append(khoa)
            continue
        pham.append("%s: `up` %s chạm dịch vụ ứng dụng %s mà %s trong đối số của chính nó — Compose dựng kèm (có thể dựng "
                    "LẠI) phụ thuộc: backend lên ảnh của tag rồi tự chạy migration" % (
                        "%s:%d" % (ten_tep, so), sorted(co_ten) if len(co_ten) < len(kin) else "(mọi dịch vụ)",
                        ", ".join(cham), _THIEU_NO_DEPS))
    return pham, gap, so_up, so_co


def test_b27_xv_up_go_tay_cham_ung_dung_phai_no_deps():
    """NỢ 7 Codex L2 lượt 3 — MỘT bất biến: ``up`` gõ tay chạm dịch vụ ứng dụng (trực tiếp hoặc qua ``depends_on``) mang
    ``--no-deps``. Hai vế ``--no-build`` + so TAG là việc của ``…_phai_no_build_va_so_tag`` (không gộp, để lý do đỏ rõ)."""
    pham, gap, so_up, so_co = [], [], 0, 0
    for duong in TAI_LIEU_LENH_TAY:
        assert duong.is_file(), "thiếu %s" % duong
        p, g, u, c = _up_thieu_no_deps(_doc(duong), duong.name)
        pham, gap, so_up, so_co = pham + p, gap + g, so_up + u, so_co + c
    assert not pham, "`up` gõ tay chạm dịch vụ ứng dụng thiếu `--no-deps`:\n  " + "\n  ".join(pham)
    # neo (8 `up` chạm dịch vụ ứng dụng — 5 có `--no-deps`: RUNBOOK 2, CLAUDE.md 1, GUIDE 2; 3 ngoại lệ)
    assert so_up >= 8 and so_co >= 5, "bộ đọc đã mù: %d `up` chạm dịch vụ ứng dụng, %d có --no-deps" % (so_up, so_co)
    assert sorted(gap) == sorted(_MIEN_NO_DEPS), "ngoại lệ --no-deps phải gặp ĐÚNG MỘT lần mỗi cặp: %s" % gap
    hai_ve = {k: _NGOAI_LE_UP_UNG_DUNG.get(k) for k in _MIEN_NO_DEPS}
    assert all(v in ("ca-hai-ve-khi-chua-co-he", "ca-hai-ve") for v in hai_ve.values()), (
        "ngoại lệ --no-deps chỉ được là cặp guard (d) đã miễn CẢ HAI vế: %s" % hai_ve
    )


_SACH_CW = _SACH.replace("qlts-backend", "qlts-celery-worker").replace("--wait backend", "--wait celery-worker")
_TIEN_CW = _SACH_CW.rsplit("\n", 1)[0]  # phép so TAG ↔ container của celery-worker (bỏ dòng `up`)
_UP_CW_THIEU_ND = _F + " up -d --no-build --wait celery-worker"
_RUN_ND = _F + " run --rm --no-deps backend alembic current"
#: (tên, tên tệp, văn bản, lý do đỏ — None = sạch). Mỗi mẫu âm có ĐÚNG MỘT dòng phạm, ở dòng ``up``; a / c / d có đủ
#: ``--no-build`` + phép so TAG (guard (d) hai vế XANH) ⇒ chỉ thiếu ``--no-deps``. Ngoại lệ tính theo TÊN TỆP ⇒ mẫu
#: "sach-mien-…" đặt tên "CLAUDE.md".
_MAU_NO_DEPS = [
    ("sach-lenh-that-no-deps-no-build", "mau.md", _KHOI % _SACH, None),
    ("sach-celery-worker-co-phep-so-va-no-deps", "mau.md", _KHOI % _SACH_CW, None),
    ("sach-ssh-boc-nhay", "mau.md", _KHOI % ("ssh prod 'cd /opt/qlts && " + _UP_NB + "'"), None),
    ("sach-up-postgres-redis-khong-cham-ung-dung", "mau.md", _KHOI % (_F + " up -d --wait postgres redis"), None),
    ("sach-nginx-candidate-khong-phu-thuoc", "mau.md",
     _KHOI % (_F + " --profile candidate up -d --force-recreate nginx-candidate"), None),
    ("sach-mien-bat-ca-he-dung-tep", "CLAUDE.md", _KHOI % (_CHAN_HE_DANG_CHAY + "\n" + _UP_CA_HE), None),
    ("a-celery-worker-co-phep-so-thieu-no-deps", "mau.md", _KHOI % _SACH_CW.replace(" --no-deps", ""), _THIEU_NO_DEPS),
    ("b-up-khong-ten-dich-vu-thieu-no-deps", "mau.md", _KHOI % (_F + " up -d --no-build --wait"), _THIEU_NO_DEPS),
    ("c-no-deps-o-lenh-khac-cung-dong", "mau.md", _KHOI % (_TIEN_CW + "\n" + _RUN_ND + " && " + _UP_CW_THIEU_ND),
     _THIEU_NO_DEPS),
    ("d-no-deps-o-lenh-khac-cung-khoi", "mau.md", _KHOI % (_TIEN_CW + "\n" + _RUN_ND + "\n" + _UP_CW_THIEU_ND),
     _THIEU_NO_DEPS),
    ("e-up-nginx-keo-backend-frontend", "mau.md", _KHOI % (_F + " up -d --no-build nginx"), _THIEU_NO_DEPS),
    ("f-bat-ca-he-o-tep-khong-mien", "mau.md", _KHOI % (_CHAN_HE_DANG_CHAY + "\n" + _UP_CA_HE), _THIEU_NO_DEPS),
    # NỢ Codex rà nợ `--no-deps` mục 4 — `--no-deps` đứng SAU chú thích chen giữa lệnh nối: bash không chạy nó cùng `up`.
    ("g-chu-thich-thut-dau-chen-giua-noi-dong", "mau.md",
     _KHOI % (_TIEN_CW + "\n" + _UP_CW_THIEU_ND + " \\\n    # ghi chú\n    --no-deps"), _THIEU_NO_DEPS),
    ("g2-chu-thich-cot-0-chen-giua-noi-dong", "mau.md",
     _KHOI % (_TIEN_CW + "\n" + _UP_CW_THIEU_ND + " \\\n# ghi chú\n    --no-deps"), _THIEU_NO_DEPS),
    ("g3-gach-truoc-chu-thich-cuoi-dong-khong-noi", "mau.md",
     _KHOI % (_TIEN_CW + "\n" + _UP_CW_THIEU_ND + " \\  # ghi chú\n    --no-deps"), _THIEU_NO_DEPS),
    ("sach-chu-thich-dung-truoc-lenh-noi", "mau.md",
     _KHOI % (_TIEN_CW + "\n# ghi chú\n" + _F + " up -d --no-build \\\n    --no-deps --wait celery-worker"), None),
    ("sach-chu-thich-cuoi-dong-sau-lenh-hoan-chinh", "mau.md", _KHOI % (_SACH_CW + "  # ghi chú"), None),
    # NỢ Codex rà nợ `--no-deps` mục 5 — tên dịch vụ qua biến ⇒ MỌI dịch vụ ⇒ chạm dịch vụ ứng dụng.
    ("h-ten-dich-vu-qua-bien-nhay-kep", "mau.md", _KHOI % (_F + ' up -d --no-build --wait "$DV"'), _THIEU_NO_DEPS),
    ("h2-ten-dich-vu-ngoac-nhon", "mau.md", _KHOI % (_F + " up -d --no-build --wait ${DV}"), _THIEU_NO_DEPS),
    ("h3-ten-dich-vu-backtick", "mau.md", _KHOI % (_F + " up -d --no-build --wait `cat dv.txt`"), _THIEU_NO_DEPS),
    ("h4-ten-dich-vu-lenh-con", "mau.md", _KHOI % (_F + " up -d --no-build --wait $(cat dv.txt)"), _THIEU_NO_DEPS),
    ("sach-ten-qua-bien-co-no-deps", "mau.md", _KHOI % (_F + ' up -d --no-deps --no-build --wait "$DV"'), None),
    ("sach-bien-o-gia-tri-co-khong-phai-ten", "mau.md",
     _KHOI % (_F + ' up -d --no-build --wait-timeout "$T" postgres redis'), None),
    # NỢ Codex K3 / K4 (08-12) — `#` TRONG nháy là chữ; `\\` cuối dòng không nối; tên lạ ở vị trí tên ⇒ chạm mọi dịch vụ.
    ("i-nhay-chua-thang-trong-nhay-khong-phai-chu-thich", "mau.md",
     _KHOI % (_TIEN_CW + '\necho "b1  # x" && ' + _UP_CW_THIEU_ND), _THIEU_NO_DEPS),
    ("sach-nhay-chua-thang-sau-lenh-hoan-chinh", "mau.md", _KHOI % (_SACH_CW + ' && echo "b1  # x"'), None),
    ("i2-hai-gach-cuoi-dong-khong-noi", "mau.md",
     _KHOI % (_TIEN_CW + "\n" + _UP_CW_THIEU_ND + " \\\\\n    --no-deps"), _THIEU_NO_DEPS),
    ("sach-ba-gach-cuoi-dong-van-noi", "mau.md",
     _KHOI % (_TIEN_CW + "\n" + _UP_CW_THIEU_ND + " \\\\\\\n    --no-deps"), None),
    ("i3-ten-go-sai", "mau.md", _KHOI % (_F + " up -d --no-build --wait bakend"), _THIEU_NO_DEPS),
    ("i4-xargs-ngoac-nhon-rong", "mau.md", _KHOI % ("echo backend | xargs -I{} " + _F + " up -d --no-build --wait {}"),
     _THIEU_NO_DEPS),
    ("i5-ten-giu-cho", "mau.md", _KHOI % (_F + " up -d --no-build --wait <dich-vu>"), _THIEU_NO_DEPS),
    ("sach-ten-go-sai-co-no-deps", "mau.md", _KHOI % (_F + " up -d --no-deps --no-build --wait bakend"), None),
]


@pytest.mark.parametrize("ten,ten_tep,van_ban,ly_do", _MAU_NO_DEPS, ids=[c[0] for c in _MAU_NO_DEPS])
def test_b27_xv_bo_do_no_deps_mau(ten, ten_tep, van_ban, ly_do):
    pham, gap, _, _ = _up_thieu_no_deps(van_ban, ten_tep)
    assert gap == ([(ten_tep, _UP_CA_HE)] if ten.startswith("sach-mien-") else []), (ten, gap)
    if ly_do is None:
        assert pham == [], (ten, pham)
        return
    dong_up = [i for i, d in enumerate(van_ban.splitlines(), 1) if "docker compose" in d and re.search(r"\bup\b", d)]
    assert len(pham) == 1 and ly_do in pham[0] and pham[0].startswith("%s:%d: " % (ten_tep, dong_up[-1])), (
        ten, ly_do, dong_up, pham)


#: (tên, văn bản, số lệnh `up` chạm dịch vụ ứng dụng mà `_lenh_noi_dong` + `_la_up_ung_dung` thấy). NỢ Codex K3 (08-12): ba ca rollback
#: cũ (RUNBOOK §8.1 / CLAUDE.md / GUIDE mục Rollback) đi qua đây — bản cũ khớp TÊN dịch vụ trong chuỗi ⇒ `up` trần, `up "$DV"`, `up bakend`
#: không bị coi là `up` ứng dụng. Nay cùng bộ đọc chung + `_dich_vu_cua_up` với guard (d) và vế `--no-deps`.
_MAU_LA_UP_UNG_DUNG = [
    ("up-ten-tinh", _KHOI % _UP_NB, 1),
    ("up-khong-ten-la-moi-dich-vu", _KHOI % (_F + " up -d --wait"), 1),
    ("up-ten-qua-bien", _KHOI % (_F + ' up -d --wait "$DV"'), 1),
    ("up-ten-go-sai", _KHOI % (_F + " up -d --wait bakend"), 1),
    ("up-sau-nhay-chua-thang", _KHOI % ('echo "b1  # x" && ' + _UP_NB), 1),
    # lệnh bọc trong nháy `ssh prod '…'`: phần trong nháy PHẢI được giữ (bản riêng cũ `_bo_nhay` xoá nó ⇒ không thấy `up`)
    ("up-boc-ssh-trong-nhay", _KHOI % ("ssh prod 'cd /opt/qlts && " + _UP_NB + "'"), 1),
    ("up-dich-vu-ngoai-ung-dung", _KHOI % (_F + " up -d --wait postgres redis"), 0),
    ("compose-ps-khong-phai-up", _KHOI % (_F + " ps -q backend"), 0),
    ("up-nam-trong-chu-thich", _KHOI % ("# " + _UP_NB), 0),
    ("up-nam-trong-van-xuoi", _UP_NB + "\n", 0),
]


@pytest.mark.parametrize("ten,van_ban,ky_vong", _MAU_LA_UP_UNG_DUNG, ids=[c[0] for c in _MAU_LA_UP_UNG_DUNG])
def test_b27_xv_la_up_ung_dung_qua_bo_doc_chung_mau(ten, van_ban, ky_vong):
    up = [l for _, l in _lenh_noi_dong(van_ban) if _la_up_ung_dung(l)]
    assert len(up) == ky_vong, (ten, up)
