#!/usr/bin/env python3
"""Diễn tập lùi bản — gọi thử phần mềm qua ĐÚNG đường người dùng đi (HTTPS, tên miền thật của cụm thử, qua nginx).

    python3 kiem_lui_ban.py <pha> --ten-mien <DOMAIN> --ca <tệp chứng thư> --du-lieu <json> --trang-thai <json>

Pha:
  cu-truoc         bản CŨ, trước khi đưa bản mới lên: tạo lần xét toàn năm, điểm sàn, chạy kiểm.
  moi-tao          bản MỚI: tạo hai lần xét theo danh sách (một đã kiểm, một chưa kiểm).
  moi-khong-ds     bản MỚI, không tạo danh sách: lần xét toàn năm vẫn đọc và kiểm được.
  cu-sau-ds        bản CŨ sau khi lùi, CSDL ĐÃ có lần xét theo danh sách — chỉ các việc PHẢI bị chặn và các việc chỉ đọc.
  cu-sau-ds-ghi    như trên — các việc ghi bình thường vẫn phải làm được.
  cu-sau-khong-ds  bản CŨ sau khi lùi, CHƯA có lần xét theo danh sách: mọi việc của bản cũ làm được.
  moi-lai-ds       lên lại bản MỚI: danh sách dùng tiếp được.
  moi-lai-khong-ds lên lại bản MỚI, không có danh sách.
  moi-kpi          bản MỚI: lập kế hoạch KPI, giao cho ba cán bộ (chỉ từ tháng 3), hai người trả về, đặt tay một tháng, đặt định mức.
  cu-kpi           bản CŨ sau khi lùi: mở mọi trang KPI trên dữ liệu ấy, số phải đúng như bản mới đã ghi.
  moi-lai-kpi      về lại bản MỚI: số còn nguyên, giao tiếp được.
  cu-kpi-tinh-lai  bản CŨ: bấm "Tính lại" một kế hoạch cán bộ. Đo đúng cái hại mà tờ hướng dẫn cảnh báo.

Mỗi phép kiểm in MỘT dòng ``KIEM|<mã>|DAT`` hoặc ``KIEM|<mã>|HONG|<lý do>``; số đo in ``DO|<mã>|<giá trị>``. Có HONG ⇒ thoát 1.
Không in mật khẩu, cookie, thân phản hồi. Dữ liệu toàn bộ là giả.
"""
import argparse
import datetime
import http.client
import json
import os
import ssl
import sys
import urllib.parse

GOC_XET = "/api/admission-config/review-sessions"
SO_HONG = 0


def kiem(ma: str, dat: bool, ly_do: str = "") -> bool:
    global SO_HONG
    if dat:
        print("KIEM|%s|DAT" % ma)
    else:
        SO_HONG += 1
        print("KIEM|%s|HONG|%s" % (ma, ly_do))
    return dat


def do(ma: str, gia_tri) -> None:
    print("DO|%s|%s" % (ma, gia_tri))


class Khach:
    """Khách HTTPS tối giản: SNI + Host là tên miền thật, chứng thư được kiểm, cookie + mã chống giả mạo như trình duyệt."""

    def __init__(self, ten_mien: str, ca: str, cookie=None):
        self.ten_mien = ten_mien
        self.ctx = ssl.create_default_context(cafile=ca)
        self.cookie = dict(cookie or {})

    def goi(self, phuong_thuc, duong, than=None, bieu_mau=False):
        dau = {"Host": self.ten_mien, "User-Agent": "dien-tap-lui", "Accept": "application/json", "Origin": "https://" + self.ten_mien}
        if self.cookie:
            dau["Cookie"] = "; ".join("%s=%s" % kv for kv in self.cookie.items())
            for ten, gia_tri in self.cookie.items():
                if "csrf" in ten.lower():
                    dau["X-CSRF-Token"] = gia_tri
        du_lieu = None
        if than is not None:
            if bieu_mau:
                du_lieu = urllib.parse.urlencode(than).encode()
                dau["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                du_lieu = json.dumps(than).encode()
                dau["Content-Type"] = "application/json"
        noi = http.client.HTTPSConnection(self.ten_mien, 443, context=self.ctx, timeout=60)
        try:
            noi.request(phuong_thuc, duong, body=du_lieu, headers=dau)
            tra = noi.getresponse()
            tho = tra.read()
            for dong in tra.headers.get_all("Set-Cookie") or []:
                ten, _, gia_tri = dong.split(";", 1)[0].partition("=")
                self.cookie[ten.strip()] = gia_tri.strip()
        finally:
            noi.close()
        try:
            return tra.status, json.loads(tho)
        except ValueError:
            return tra.status, None


def ma_loi(than) -> str:
    return str(than.get("error_code")) if isinstance(than, dict) else "khong-json"


class Buoi:
    def __init__(self, a):
        self.a = a
        with open(a.du_lieu, encoding="utf-8") as f:
            self.d = json.load(f)
        self.tt = {}
        if os.path.exists(a.trang_thai):
            with open(a.trang_thai, encoding="utf-8") as f:
                self.tt = json.load(f)
        self.pha = a.pha
        self.ad = None

    def luu(self):
        tam = self.a.trang_thai + ".tam"
        with open(tam, "w", encoding="utf-8") as f:
            json.dump(self.tt, f)
        os.replace(tam, self.a.trang_thai)

    def k(self, ma, dat, ly_do=""):
        return kiem("%s.%s" % (self.pha, ma), dat, ly_do)

    def vao(self, tk="dt_admin"):
        kh = Khach(self.a.ten_mien, self.a.ca)
        s, t = kh.goi("POST", "/api/auth/login", {"username": tk, "password": self.d["mk"][tk]}, bieu_mau=True)
        self.k("dang-nhap-" + tk, s == 200 and "access_token" in kh.cookie, "HTTP %s %s" % (s, ma_loi(t)))
        return kh

    def chi_tiet(self, sid):
        return self.ad.goi("GET", "%s/%d" % (GOC_XET, sid))

    def phien_ban(self, sid):
        s, t = self.chi_tiet(sid)
        if s != 200:
            raise SystemExit("không đọc được lần xét %d (HTTP %s)" % (sid, s))
        return t["version"]

    def tao(self, ma, **them):
        s, t = self.ad.goi("POST", GOC_XET, dict(academic_year=self.d["nam"], admission_round_id=self.d["vong"], **them))
        self.k("tao-" + ma, s == 201, "HTTP %s %s" % (s, ma_loi(t)))
        if s != 201:
            raise SystemExit("không tạo được lần xét " + ma)
        return t["id"]

    def dat_san(self, sid, oto="15.00", duoc="29.00"):
        san = [
            {"offering_academic_info_id": self.d["ai"]["oto_cd"], "floor_score": oto},
            {"offering_academic_info_id": self.d["ai"]["duoc_cd"], "floor_score": duoc},
        ]
        return self.ad.goi("PUT", "%s/%d/floors" % (GOC_XET, sid), {"version": self.phien_ban(sid), "floors": san})

    def chay(self, sid):
        return self.ad.goi("POST", "%s/%d/runs" % (GOC_XET, sid), {"kind": "evaluate", "session_version": self.phien_ban(sid)})

    @staticmethod
    def dem(than):
        """Số đếm từng nhóm của một lượt kiểm — chuỗi cố định để so hai lần chạy."""
        tab = ((than or {}).get("summary") or {}).get("tab_counts") or {}
        return ",".join("%s=%s" % kv for kv in sorted(tab.items()))

    # ── các pha ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def pha_cu_truoc(self):
        self.ad = self.vao()
        y1 = self.tt["y1"] = self.tao("toan-nam")
        s, t = self.dat_san(y1)
        self.k("dat-san", s == 200 and len(t["floors"]) == 2, "HTTP %s" % s)
        s, t = self.chay(y1)
        self.k("chay-kiem", s == 202, "HTTP %s %s" % (s, ma_loi(t)))
        self.tt["y1_dem"] = self.dem(t)
        do("cu-truoc.dem", self.tt["y1_dem"])
        self.k("dem-co-em-dat", "auto=30" in self.tt["y1_dem"], self.tt["y1_dem"])

    def pha_moi_tao(self):
        self.ad = self.vao()
        s, t = self.chi_tiet(self.tt["y1"])
        self.k("toan-nam-cu-con-nguyen", s == 200 and t["scope_kind"] == "year" and t["member_count"] is None, "HTTP %s" % s)
        l1 = self.tt["l1"] = self.tao("danh-sach-1", scope_kind="list", old_decision_number="GIA-01/QĐ", old_decision_date="2026-09-01")
        ma = self.d["ma"]["dat"][:20] + self.d["ma"]["duoi_san"] + self.d["ma"]["thieu_giay_hp"]
        s, t = self.ad.goi("POST", "%s/%d/members/preview" % (GOC_XET, l1), {"codes": ma})
        self.k("xem-truoc", s == 200 and t["ok_count"] == 28 and t["can_confirm"], "HTTP %s" % s)
        ids = [r["profile"]["profile_id"] for r in t["rows"] if r["profile"]]
        s, t = self.ad.goi("POST", "%s/%d/members" % (GOC_XET, l1), {"profile_ids": ids, "version": t["session_version"]})
        self.k("them-em", s == 200 and t["member_count"] == 28, "HTTP %s %s" % (s, ma_loi(t)))
        s, t = self.dat_san(l1)
        self.k("dat-san", s == 200, "HTTP %s" % s)
        s, t = self.chay(l1)
        self.k("chay-kiem", s == 202 and t["scope_kind"] == "list", "HTTP %s %s" % (s, ma_loi(t)))
        self.tt["l1_dem"], self.tt["l1_run"] = self.dem(t), t["id"]
        do("moi-tao.dem", self.tt["l1_dem"])
        self.k("dem-co-em-dat", "auto=20" in self.tt["l1_dem"], self.tt["l1_dem"])
        l2 = self.tt["l2"] = self.tao("danh-sach-2", scope_kind="list")
        s, t = self.ad.goi("POST", "%s/%d/members" % (GOC_XET, l2), {"profile_ids": self.d["pid"]["dat"][20:25], "version": self.phien_ban(l2)})
        self.k("them-em-2", s == 200 and t["member_count"] == 5, "HTTP %s %s" % (s, ma_loi(t)))
        self.tt["cookie"] = self.ad.cookie

    def pha_moi_khong_ds(self):
        self.ad = self.vao()
        s, t = self.chi_tiet(self.tt["y1"])
        self.k("toan-nam-con-nguyen", s == 200 and t["scope_kind"] == "year", "HTTP %s" % s)
        s, t = self.chay(self.tt["y1"])
        self.k("chay-kiem", s == 202 and self.dem(t) == self.tt["y1_dem"], "HTTP %s %s" % (s, self.dem(t)))
        self.tt["cookie"] = self.ad.cookie

    def _phien_cu(self):
        """Người đang đăng nhập ở bản mới có bị đá ra khi lùi không. PHẢI gọi TRƯỚC ``vao()``: đăng nhập lại cùng tài khoản, cùng máy
        thì phần mềm thay phiên cũ, và phép đo ra 401 vì chính script chứ không vì lùi bản."""
        cu = Khach(self.a.ten_mien, self.a.ca, self.tt["cookie"])
        s, _ = cu.goi("GET", "/api/me/navigation")
        self.k("phien-dang-nhap-truoc-khi-lui-con-dung", s == 200, "HTTP %s" % s)

    def _doc_chung(self, so_lan_xet):
        """Các việc chỉ đọc của bản cũ (cả hai ca)."""
        s, _ = self.ad.goi("GET", "/api/me/navigation")
        self.k("menu", s == 200, "HTTP %s" % s)
        s, t = self.ad.goi("GET", "/api/admissions?page=1&page_size=10")
        self.k("danh-sach-ho-so", s == 200, "HTTP %s" % s)
        s, _ = self.ad.goi("GET", "/api/leads?page=1&page_size=10")
        self.k("danh-sach-lead", s == 200, "HTTP %s" % s)
        s, t = self.ad.goi("GET", GOC_XET + "?page_size=50")
        self.k("danh-sach-lan-xet", s == 200 and t["total"] == so_lan_xet, "HTTP %s total=%s" % (s, (t or {}).get("total")))
        self.k("dung-la-ban-cu", s == 200 and "supports_list_scope" not in t, "phản hồi mang khoá của bản mới")
        cb = self.vao("dt_canbo")
        s, _ = cb.goi("GET", GOC_XET)
        self.k("can-bo-khong-xem-duoc-lan-xet", s == 403, "HTTP %s" % s)

    def pha_cu_sau_ds(self):
        self._phien_cu()
        self.ad = self.vao()
        self._doc_chung(3)
        l1, l2, y1 = self.tt["l1"], self.tt["l2"], self.tt["y1"]
        s, t = self.chi_tiet(l1)
        self.k("doc-danh-sach-1", s == 200 and len(t["floors"]) == 2, "HTTP %s" % s)
        s, t = self.ad.goi("GET", "%s/%d/runs/%d/rows?page_size=50" % (GOC_XET, l1, self.tt["l1_run"]))
        self.k("doc-ket-qua-danh-sach-1", s == 200 and t["total"] == 28, "HTTP %s total=%s" % (s, (t or {}).get("total")))
        # Các việc PHẢI bị CSDL chặn: bản cũ không biết phạm vi danh sách. Đỏ đúng = HTTP 500, không ghi gì (bash so vân tay dữ liệu).
        for ma, sid in (("danh-sach-da-kiem", l1), ("danh-sach-chua-kiem", l2), ("toan-nam-khi-da-co-danh-sach", y1)):
            s, _ = self.chay(sid)
            self.k("bi-chan.chay-kiem-" + ma, s == 500, "HTTP %s (cần 500)" % s)
        s, _ = self.dat_san(l1, oto="16.00")
        self.k("bi-chan.sua-diem-san-danh-sach", s == 500, "HTTP %s (cần 500)" % s)
        s, _ = self.ad.goi("POST", "%s/%d/cancel" % (GOC_XET, l2), {"version": self.phien_ban(l2), "reason": "thử huỷ khi đang lùi"})
        self.k("bi-chan.huy-danh-sach", s == 500, "HTTP %s (cần 500)" % s)

    def _ghi_chung(self):
        """Các việc ghi bình thường của bản cũ."""
        y1 = self.tt["y1"]
        s, t = self.dat_san(y1, oto="15.50")
        self.k("sua-diem-san-toan-nam", s == 200, "HTTP %s" % s)
        s, t = self.dat_san(y1)
        self.k("tra-diem-san-toan-nam", s == 200, "HTTP %s" % s)
        y2 = self.tao("toan-nam-moi")
        s, t = self.ad.goi("POST", "%s/%d/cancel" % (GOC_XET, y2), {"version": self.phien_ban(y2), "reason": "thử huỷ lần xét toàn năm"})
        self.k("huy-toan-nam-moi", s == 200 and t["status"] == "cancelled", "HTTP %s" % s)
        pid = self.d["pid"]["dat"][29]
        s, t = self.ad.goi("GET", "/api/admissions/%d" % pid)
        self.k("mo-mot-ho-so", s == 200, "HTTP %s" % s)
        if s == 200:
            s, t = self.ad.goi("POST", "/api/admissions/%d/claim" % pid, {"version": t["version"]})
            self.k("nhan-xet-mot-ho-so", s == 200, "HTTP %s %s" % (s, ma_loi(t)))
            if s == 200:
                s, t = self.ad.goi("POST", "/api/admissions/%d/unclaim" % pid, {"version": t["version"]})
                self.k("tra-lai-ho-so", s == 200, "HTTP %s %s" % (s, ma_loi(t)))

    def pha_cu_sau_ds_ghi(self):
        self.ad = self.vao()
        self._ghi_chung()

    def pha_cu_sau_khong_ds(self):
        self._phien_cu()
        self.ad = self.vao()
        self._doc_chung(self.a.so_lan_xet)
        s, t = self.chay(self.tt["y1"])
        self.k("chay-kiem-toan-nam", s == 202 and self.dem(t) == self.tt["y1_dem"], "HTTP %s %s" % (s, self.dem(t)))
        self._ghi_chung()

    def _doc_luot_toan_nam(self, so_luot):
        """Bản MỚI đọc được mọi lượt kiểm của lần xét toàn năm, kể cả lượt do bản cũ chạy trong lúc lùi."""
        s, t = self.ad.goi("GET", "%s/%d/runs?page_size=50" % (GOC_XET, self.tt["y1"]))
        self.k(
            "doc-moi-luot-toan-nam",
            s == 200 and t["total"] == so_luot and t["scope_kind"] == "year",
            "HTTP %s total=%s (cần %d)" % (s, (t or {}).get("total"), so_luot),
        )

    def pha_moi_lai_ds(self):
        self.ad = self.vao()
        self._doc_luot_toan_nam(1)
        l1, l2, y1 = self.tt["l1"], self.tt["l2"], self.tt["y1"]
        s, t = self.chi_tiet(l1)
        self.k(
            "danh-sach-1-con-nguyen",
            s == 200 and t["scope_kind"] == "list" and t["member_count"] == 28 and len(t["floors"]) == 2
            and t["old_decision"] and t["latest_done_run_id"] == self.tt["l1_run"],
            "HTTP %s" % s,
        )
        s, t = self.ad.goi("GET", "%s/%d/members?page_size=50" % (GOC_XET, l1))
        self.k("ket-qua-kiem-truoc-khi-lui-con-dung", s == 200 and t["passed_total"] == 20 and not t["input_outdated"], "HTTP %s" % s)
        s, t = self.chay(l1)
        self.k("chay-kiem-lai-ra-cung-so", s == 202 and self.dem(t) == self.tt["l1_dem"], "HTTP %s %s" % (s, self.dem(t)))
        s, t = self.ad.goi("POST", "%s/%d/members" % (GOC_XET, l2), {"profile_ids": self.d["pid"]["dat"][25:27], "version": self.phien_ban(l2)})
        self.k("them-em-vao-danh-sach-2", s == 200 and t["member_count"] == 7, "HTTP %s %s" % (s, ma_loi(t)))
        s, t = self.chay(y1)
        self.k("chay-kiem-toan-nam", s == 202 and self.dem(t) == self.tt["y1_dem"], "HTTP %s %s" % (s, self.dem(t)))

    def pha_moi_lai_khong_ds(self):
        self.ad = self.vao()
        s, t = self.ad.goi("GET", GOC_XET + "?page_size=50")
        self.k("danh-sach-lan-xet", s == 200 and t.get("supports_list_scope") is True, "HTTP %s" % s)
        self._doc_luot_toan_nam(3)
        s, t = self.chay(self.tt["y1"])
        self.k("chay-kiem-toan-nam", s == 202 and self.dem(t) == self.tt["y1_dem"], "HTTP %s %s" % (s, self.dem(t)))
        self.tt["cookie"] = self.ad.cookie

    # ── KPI ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    LAP = "/api/admin/kpi-planning"

    def _nam(self):
        """Năm đang chạy và năm sau, theo giờ Việt Nam như phần mềm. Năm sau thì mọi tháng còn mở nên giao / trả được đủ kiểu."""
        n = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=7)).year
        return n, n + 1

    def _200(self, khach, ma, duong):
        s, t = khach.goi("GET", duong)
        self.k(ma, s == 200, "HTTP %s %s" % (s, ma_loi(t)))
        return t if s == 200 else None

    def _ke_hoach(self, nam):
        """Mọi kế hoạch đang chạy của một năm, mỗi kế hoạch một dòng số để so giữa hai bản."""
        s, t = self.ad.goi("GET", "%s/plans?fiscal_year=%d&limit=100" % (self.LAP, nam))
        self.k("danh-sach-ke-hoach-%d" % nam, s == 200, "HTTP %s %s" % (s, ma_loi(t)))
        if s != 200:
            return None
        return sorted(
            [
                p["id"], p["officer_id"] or 0, p["annual_enrollment_target"], p["sla_target"],
                [[m["month"], m["enrollment_target"], m["weight"], m["working_days"], m["consultations_daily"], m["overridden_fields"]]
                 for m in sorted(p["months"], key=lambda m: m["month"])],
            ]
            for p in t["items"]
        )

    def _cua_can_bo(self, nam):
        """Chỉ tiêu từng cán bộ như chính họ thấy: ``[chỉ tiêu năm, 12 tháng]``. Tháng không giao: bản mới để trống, bản cũ ghi 0."""
        ra = {}
        for tk in ("dt_canbo", "dt_canbo2", "dt_canbo3"):
            s, t = self.ad.goi("GET", "/api/officer/my-kpi-plan?fiscal_year=%d&officer_id=%d" % (nam, self.d["nguoi"][tk]))
            self.k("chi-tieu-%s-%d" % (tk, nam), s == 200, "HTTP %s %s" % (s, ma_loi(t)))
            ra[tk] = [t["annual_target"], [m["enrollment_target"] or 0 for m in t["months"]]] if s == 200 and t else None
        return ra

    def _mo_cac_trang(self, khach_theo_vai):
        for vai, khach in khach_theo_vai.items():
            pham_vi = "?scope=unit" if vai == "dt_quanly" else ""
            for ma, duong in (
                ("menu", "/api/me/navigation"), ("trang-chu", "/api/officer/dashboard" + pham_vi), ("so-lieu", "/api/officer/stats"),
                ("xep-hang", "/api/officer/leaderboard" + pham_vi),
            ):
                self._200(khach, "%s.%s" % (vai, ma), duong)
        self._200(khach_theo_vai["dt_quanly"], "dt_quanly.doi-cua-toi", "/api/officer/team-stats?scope=unit")
        self._200(self.ad, "dt_admin.trang-chu", "/api/officer/dashboard?scope=organization")
        self._200(self.ad, "dt_admin.cong-bang", self.LAP + "/fairness")

    def pha_moi_kpi(self):
        self.ad = self.vao()
        nay, sau = self._nam()
        a, b, c = (self.d["nguoi"][x] for x in ("dt_canbo", "dt_canbo2", "dt_canbo3"))
        ngay_le = (
            ("01-01", "Tết Dương lịch"), ("02-05", "Tết Nguyên Đán 1"), ("02-06", "Tết Nguyên Đán 2"), ("02-08", "Tết Nguyên Đán 3"),
            ("04-16", "Giỗ Tổ Hùng Vương"), ("04-30", "Ngày Thống nhất"), ("05-01", "Quốc tế Lao động"), ("09-02", "Quốc khánh"),
            ("09-01", "Quốc khánh 2"),
        )
        ma = [
            self.ad.goi("POST", self.LAP + "/holidays", {"date": "%d-%s" % (nay, ng), "name": ten, "is_recurring": True})[0]
            for ng, ten in ngay_le
        ]
        self.k("nap-lich-nghi", ma == [201] * len(ngay_le), str(ma))
        kh = {}
        for nam, so in ((nay, 500), (sau, 1200)):
            s, t = self.ad.goi(
                "POST", self.LAP + "/plans", {"unit_id": self.d["don_vi"], "fiscal_year": nam, "annual_enrollment_target": so}
            )
            self.k("lap-ke-hoach-%d" % nam, s == 201, "HTTP %s %s" % (s, ma_loi(t)))
            if s != 201:
                raise SystemExit("không lập được kế hoạch")
            kh[nam] = t["id"]

        def giao(nam, muc, **them):
            than = {"reason": "Diễn tập giao chỉ tiêu", "items": [
                {"officer_id": o, "annual_target": n, "current_target": 0} for o, n in muc]}
            return self.ad.goi("POST", "%s/plans/%d/allocations" % (self.LAP, kh[nam]), dict(than, **them))

        s, t = giao(nay, [(a, 12)])
        self.k("giao-nam-nay", s == 200 and t["allocated"] == 12, "HTTP %s %s" % (s, ma_loi(t)))
        s, t = giao(sau, [(a, 100), (b, 60), (c, 80)], from_month=3)
        self.k("giao-nam-sau-tu-thang-3", s == 200 and t["allocated"] == 240, "HTTP %s %s" % (s, ma_loi(t)))

        t = self._200(self.ad, "bang-chi-tieu", "/api/admin/kpi-setup/coverage?fiscal_year=%d" % sau)
        hang = {o["officer_id"]: o for u in t["units"] for o in u["officers"]}
        for ma, o, thang in (("tra-het", b, 3), ("tra-nua-chung", c, 7)):
            tra = hang[o]["returnable"][str(thang)]
            s, t = self.ad.goi("POST", "%s/plans/%d/release" % (self.LAP, hang[o]["plan_id"]), {
                "from_month": thang, "current_target": hang[o]["annual_target"], "expected_return": tra, "reason": "Diễn tập trả về"})
            self.k(ma, s == 200 and t["returned"] == tra, "HTTP %s %s" % (s, ma_loi(t)))
            do("moi-kpi.%s" % ma, "trả %s, giữ %s" % (tra, (t or {}).get("kept")))
        self.tt["kh_a"] = hang[a]["plan_id"]

        s, t = self.ad.goi("GET", "%s/plans/%d" % (self.LAP, self.tt["kh_a"]))
        thang5 = next(m["id"] for m in t["months"] if m["month"] == 5)
        s, t = self.ad.goi("PUT", "%s/months/%d/override" % (self.LAP, thang5), {
            "overrides": {"consultations_daily": 9, "win_rate": 41.5}, "reason": "Diễn tập đặt tay"})
        self.k("dat-tay-mot-thang", s == 200, "HTTP %s %s" % (s, ma_loi(t)))
        s, t = self.ad.goi("PUT", "%s/plans/%d" % (self.LAP, kh[sau]), {"sla_target": 80, "reason": "Diễn tập đổi mục tiêu liên hệ"})
        self.k("sua-ke-hoach-don-vi", s == 200 and t["sla_target"] == 80, "HTTP %s %s" % (s, ma_loi(t)))
        s, t = self.ad.goi("POST", "/api/admin/kpi-config/configs", {
            "kpi_code": "consultations_daily", "target_value": 17, "unit_id": self.d["don_vi"]})
        self.k("dat-dinh-muc", s == 201, "HTTP %s %s" % (s, ma_loi(t)))

        self.tt["kpi"] = {str(n): [self._ke_hoach(n), self._cua_can_bo(n)] for n in (nay, sau)}
        so_a = self.tt["kpi"][str(sau)][1]["dt_canbo"]
        self.k("co-thang-khong-giao", so_a[0] == 100 and so_a[1][:2] == [0, 0] and sum(so_a[1]) == 100, str(so_a))
        self.tt["cookie_kpi"] = {}
        for tk in ("dt_canbo", "dt_canbo2", "dt_quanly"):
            self.tt["cookie_kpi"][tk] = self.vao(tk).cookie
        self._mo_cac_trang(self._nguoi_dang_mo())
        self.tt["cookie"] = self.ad.cookie

    def _nguoi_dang_mo(self):
        """Những người đăng nhập từ bản trước, không đăng nhập lại: máy chủ chỉ cho 5 lượt đăng nhập mỗi phút."""
        return {tk: Khach(self.a.ten_mien, self.a.ca, ck) for tk, ck in self.tt["cookie_kpi"].items()}

    def _so_ke_hoach(self, ban_cu=False):
        """Hai bản phải đọc ra cùng một bộ số. In đúng dòng lệch, không in cả bộ.

        Người chưa giao hoặc đã trả hết: bản mới để trống, bản cũ hiện nguyên chỉ tiêu của đơn vị (đã ghi ở tờ hướng dẫn)."""
        for nam in self._nam():
            cu_kh, cu_cb = self.tt["kpi"][str(nam)]
            nay_kh, nay_cb = self._ke_hoach(nam), self._cua_can_bo(nam)
            self.k("ke-hoach-dung-nguyen-%d" % nam, nay_kh == cu_kh, "lệch: %s" % [x[:3] for x in (nay_kh or []) if x not in cu_kh])
            don_vi = next(p[2] for p in cu_kh if not p[1])
            for tk, so in cu_cb.items():
                if ban_cu and so[0] is None:
                    self.k("%s-chua-giao-thi-thay-so-don-vi-%d" % (tk, nam), nay_cb[tk][0] == don_vi, "thấy %s, đơn vị %s" % (nay_cb[tk][0], don_vi))
                else:
                    self.k("%s-thay-dung-so-%d" % (tk, nam), nay_cb[tk] == so, "thấy %s, phải là %s" % (nay_cb[tk], so))

    def pha_cu_kpi(self):
        self._phien_cu()
        self.ad = self.vao()
        nay, sau = self._nam()
        s, _ = self.ad.goi("GET", "%s/plans/%d/history" % (self.LAP, self.tt["kh_a"]))
        self.k("dung-la-ban-cu", s == 404, "HTTP %s (lịch sử kế hoạch chỉ có ở bản mới)" % s)
        self._so_ke_hoach(ban_cu=True)
        t = self._200(self.ad, "bang-chi-tieu-%d" % sau, "/api/admin/kpi-setup/coverage?fiscal_year=%d" % sau)
        hang = {o["officer_id"]: o["annual_target"] for u in t["units"] for o in u["officers"]} if t else {}
        for tk in ("dt_canbo", "dt_canbo3"):
            can = self.tt["kpi"][str(sau)][1][tk][0]
            co = hang.get(self.d["nguoi"][tk])
            self.k("bang-chi-tieu-dung-%s" % tk, co == can, "thấy %s, phải là %s" % (co, can))
        do("cu-kpi.bang-chi-tieu-nguoi-da-tra-het", hang.get(self.d["nguoi"]["dt_canbo2"]))
        self._200(self.ad, "bang-chi-tieu-%d" % nay, "/api/admin/kpi-setup/coverage?fiscal_year=%d" % nay)
        for p in self.tt["kpi"][str(sau)][0]:
            self._200(self.ad, "mo-ke-hoach-%s" % ("don-vi" if not p[1] else "can-bo-%d" % p[0]), "%s/plans/%d" % (self.LAP, p[0]))
        t = self._200(self.ad, "dinh-muc", "/api/admin/kpi-config/configs")
        self.k("dinh-muc-dung-so", [x["target_value"] for x in t or []] == [17], str([x["target_value"] for x in t or []]))
        t = self._200(self.ad, "muc-tieu-nam", "/api/admin/kpi-config/targets")
        self.k("khong-co-muc-tieu-nam", t == [], "có %d hàng" % len(t or []))
        for loai in ("KpiPlan", "KpiConfig"):
            t = self._200(self.ad, "nhat-ky-" + loai, "/api/admin/audit-logs?page_size=200&entity_type=" + loai)
            self.k("nhat-ky-%s-co-dong" % loai, bool(t) and t.get("total", 0) > 0, "total=%s" % (t or {}).get("total"))
        self._mo_cac_trang(self._nguoi_dang_mo())

    def pha_moi_lai_kpi(self):
        self.ad = self.vao()
        self._so_ke_hoach()
        self._mo_cac_trang(self._nguoi_dang_mo())
        nay, sau = self._nam()
        don_vi = next(p[0] for p in self.tt["kpi"][str(sau)][0] if not p[1])
        t = self._200(self.ad, "lich-su", "%s/plans/%d/history" % (self.LAP, don_vi))
        self.k("lich-su-du", len(t or []) >= 7, "%d dòng" % len(t or []))
        s, t = self.ad.goi("POST", "%s/plans/%d/allocations" % (self.LAP, don_vi), {"reason": "Diễn tập giao tiếp", "from_month": 3, "items": [
            {"officer_id": self.d["nguoi"]["dt_canbo2"], "annual_target": 30, "current_target": 0}]})
        self.k("giao-tiep-cho-nguoi-da-tra-het", s == 200, "HTTP %s %s" % (s, ma_loi(t)))

    def pha_cu_kpi_tinh_lai(self):
        self.ad = self.vao()
        s, t = self.ad.goi("POST", "%s/plans/%d/regenerate" % (self.LAP, self.tt["kh_a"]))
        so = [m["enrollment_target"] for m in sorted(t["months"], key=lambda m: m["month"])] if s == 200 else []
        self.k("tinh-lai-chay-duoc", s == 200, "HTTP %s %s" % (s, ma_loi(t)))
        self.k("tinh-lai-o-ban-cu-lam-hong-thang-khong-giao", bool(so) and min(so[:2]) > 0, "tháng 1–2 ra %s" % so[:2])


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("pha")
    p.add_argument("--ten-mien", required=True)
    p.add_argument("--ca", required=True)
    p.add_argument("--du-lieu", required=True)
    p.add_argument("--trang-thai", required=True)
    p.add_argument("--so-lan-xet", type=int, default=1)
    a = p.parse_args()
    b = Buoi(a)
    getattr(b, "pha_" + a.pha.replace("-", "_"))()
    b.luu()
    print("TONG|%s|hong=%d" % (a.pha, SO_HONG))
    return 1 if SO_HONG else 0


if __name__ == "__main__":
    sys.exit(main())
