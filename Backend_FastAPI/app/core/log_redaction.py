# app/core/log_redaction.py
"""MỘT nguồn che dữ liệu cá nhân và token trong LOG — tầng CHỦ SỞ HỮU (V6).

Bất biến
========
Không dòng log nào rời tiến trình (web/gunicorn, celery worker, celery beat)
mang: số CCCD, token nằm trong đường dẫn, giá trị của khoá chứa ``token`` /
``password`` / ``secret``, hay giá trị của các khoá PII đã biết (``phone``,
``email``, ``full_name``, ``citizen_id``…).

Đây là thuộc tính của CỬA RA, không của từng lời gọi log: chỉ cửa ra nhìn thấy
mọi nguồn — khoá đặt tên tuỳ ý, câu lỗi ``"CCCD …"``, ``DETAIL`` của SQL,
traceback, dòng access log. Nên mẫu che chỉ khai MỘT lần ở đây, và mọi cửa ra
dùng chung nó:

1. structlog — processor :func:`redact_event_dict`, đặt SAU
   ``format_exc_info`` (traceback đã thành chuỗi khoá ``exception``).
2. ``logging`` thường — :class:`RedactingFilter` gắn vào handler GỐC (bắt mọi
   logger lan truyền lên root, gồm handler lỗi ``exception_handlers`` ghi
   ``f"{lớp}: {detail}"`` không qua structlog) và handler tệp ``LOG_FILE``.
3. access log — cũng :class:`RedactingFilter`, gắn ở MỨC LOGGER cho
   ``uvicorn.access`` / ``gunicorn.access`` (+ ``.error``) vì gunicorn dựng
   handler riêng với ``propagate=False`` — handler gốc không thấy chúng.
   ``gunicorn.conf.py::post_worker_init`` gọi lại :func:`install_log_redaction`.
4. celery worker + beat — ``app/celery_app.py`` nối tín hiệu ``setup_logging``
   ⇒ :func:`configure_logging` (worker/beat KHÔNG nạp ``app.main``).

Ngoài phạm vi (ghi rõ, không phải sót): ``print()`` và mọi thứ ghi thẳng
stdout/stderr không qua ``logging``; Sentry — cửa ra có chủ sở hữu RIÊNG
``app/core/sentry_init.py`` (chặt hơn log: không breadcrumb, log không thành sự kiện, chữ ngoại
lệ chỉ còn loại; dùng lại ``redact_text`` / ``loai_loi_an_toan`` của tệp này — E4, F223);
``error_log`` của nginx — chặn ở location phục vụ URL token (N17.10 B,
xem ``nginx/nginx.conf`` và ``nginx/templates/default.conf.template``), phần dư ghi ở đó.

Khoảng trống CÓ CHỦ Ý
---------------------
* KHÔNG che chuỗi số trơn 9–12 chữ số: sẽ che nhầm số tiền (≥ 100 triệu), mã
  lô, mã hồ sơ. CCCD chỉ bị che khi đứng sau NHÃN (``CCCD``, ``CMND``,
  ``citizen_id``, ``Citizen ID``) hoặc nằm trong ``Key (…citizen_id…)=(…)``.
* KHÔNG đoán email/SĐT trong câu tự do (không nhãn): chỉ che theo TÊN KHOÁ đã
  biết. Mã hồ sơ / ``profile_id``, mã lỗi / ``error_code``, số tiền được GIỮ
  nguyên để chẩn đoán.

Lỗi kiểm dữ liệu (NK-422, 09-12-2026)
-------------------------------------
``ValidationError`` của pydantic / lỗi kiểm dữ liệu của FastAPI chép GIÁ TRỊ gửi lên vào
thông điệp (``input_value=…``) mà không nhãn nào để regex bắt. Mọi cửa ra ở trên nhận
diện chúng THEO LỚP (cả chuỗi ``__cause__`` / ``__context__``, kể cả ``from None``) và chỉ
ghi mô tả an toàn (vị trí + mã lỗi) — xem khối "LỖI KIỂM DỮ LIỆU" bên dưới. Chi phí
che có TRẦN (K2a): ngữ cảnh lỗi kiểm dữ liệu dựng LƯỜI sau một cổng dựng sẵn, regex dựng
từ dữ liệu chỉ nhận mảnh ngắn và có số tối đa (:class:`_NguCanhThay`).

Mọi hàm ở đây KHÔNG được ném: một bộ che hỏng không được làm hỏng request.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import enum
import logging
import re
import uuid
from collections.abc import Mapping, MutableMapping
from typing import Any, Callable, NoReturn, Optional, Union

# ---------------------------------------------------------------------------
# MỘT NGUỒN MẪU
# ---------------------------------------------------------------------------

#: Chuỗi thay cho GIÁ TRỊ bị che bên trong một chuỗi (đường dẫn, câu lỗi…).
REDACTED = "<redacted>"
#: Chuỗi thay cho giá trị của một KHOÁ nhạy cảm (giữ như bản H3 cũ).
REDACTED_KEY = "[REDACTED]"

#: Tiền tố đường dẫn mang bí mật ngay sau nó (một đoạn đường dẫn). ``*`` = một
#: đoạn hành động (``/magic-link/<action>/<token>``). Ba tiền tố đầu là mã SMS
#: (PR-5, §11.3); hai tiền tố sau là token xác nhận nhập học / magic-link — phủ
#: cả API (``/api/admissions/confirm/…``, ``/api/v2/admissions/magic-link/…``)
#: lẫn trang FE (``/confirm/…``, ``/magic-link/…``) vì khớp ở BẤT KỲ vị trí nào.
#: ``nginx/nginx.conf`` chép tập này vào ``map`` (nginx không đọc được Python);
#: ``tests/unit/test_che_log_token_nginx.py`` khoá hai bên bằng nhau.
TOKEN_PATH_PREFIXES: tuple[str, ...] = (
    "/r/",
    "/lp/",
    "/api/public/sms/landing/",
    "/confirm/",
    "/magic-link/*/",
)
#: (NK-422, 09-12-2026: ``SMS_BEARER_PREFIXES`` / ``PII_BODY_ROUTE_PREFIXES`` — danh sách route mà log 422
#: bỏ ``input`` — đã gỡ: log 422 của MỌI route giờ chỉ còn ``type`` + ``loc`` đã lọc.)

#: Đoạn chuỗi trong TÊN khoá ⇒ khoá bí mật (so chuỗi con, như bản H3 cũ ở
#: ``main.py``). ``token`` phủ ``confirm_token``, ``access_token``, ``token_id``…
SECRET_KEY_SUBSTRINGS: frozenset[str] = frozenset({
    "password", "token", "secret", "payload", "authorization",
    "csrf", "access_token", "refresh_token", "mfa_token",
    "api_key", "credit_card", "ssn",
})
#: Tập con dùng cho dạng VĂN BẢN ``khoá=giá trị`` / ``"khoá": "…"``. Không gồm
#: ``payload``/``authorization``/``csrf``: ở dạng văn bản chúng hay là chữ mô tả,
#: che sẽ cắt cụt câu chẩn đoán mà không bảo vệ thêm gì.
SECRET_TEXT_KEY_SUBSTRINGS: tuple[str, ...] = ("token", "password", "secret")

#: Khoá PII — so TÊN ĐẦY ĐỦ (không phân biệt hoa thường), KHÔNG so chuỗi con:
#: ``phone_masked``, ``citizen_id_masked``, ``email_enabled``, ``send_email``,
#: ``skipped_no_phone`` không phải PII và phải giữ nguyên. Danh sách lấy từ các
#: khoá thật đang có trong mã (quét AST lời gọi log + kwarg, 11-10-2026).
PII_KEYS: frozenset[str] = frozenset({
    # CCCD / CMND
    "citizen_id", "new_citizen_id", "citizen_id_full", "cccd", "cmnd",
    "id_number",
    # Số điện thoại
    "phone", "phone_number", "phone_raw", "phone_normalized",
    "phone_international", "destination_phone",
    # Email
    "email", "to_email", "email_to", "user_email", "lead_email",
    "recipient_email", "officer_email", "admin_email", "sent_to_email",
    "destination_email",
    # Họ tên
    "full_name", "lead_full_name",
})

#: Đoạn TÊN CỘT trong ``Key (…)=(…)`` của PostgreSQL ⇒ che phần giá trị. Cột
#: khác (``profile_id``, ``lead_id``…) giữ nguyên để chẩn đoán khoá ngoại.
SQL_PII_COLUMN_STEMS: tuple[str, ...] = (
    "citizen", "cccd", "cmnd", "id_number", "phone", "email", "full_name",
) + SECRET_TEXT_KEY_SUBSTRINGS
_SQL_PII_COLUMN_RE = re.compile("|".join(SQL_PII_COLUMN_STEMS), re.IGNORECASE)

#: Dấu hiệu tham số query mang bí mật — TÊN tham số chứa ``token`` (nginx).
NGINX_QUERY_TOKEN_MARKER = r"[?&][a-z0-9_-]*token[a-z0-9_-]*="


def _slash(fragment: str) -> str:
    """Thoát regex rồi cho mỗi ``/`` khớp cả bản ujson ``\\/`` lẫn bản mã hoá
    URL ``%2F`` (vd ``?next=%2Fconfirm%2F<token>``)."""
    return re.escape(fragment).replace("/", r"(?:\\?/|%2[Ff])")


def _prefix_regex(prefix: str) -> str:
    return _slash(prefix).replace(r"\*", r"[A-Za-z_-]+")


def nginx_token_marker_alternation() -> str:
    """Tập DẤU HIỆU token viết theo cú pháp regex của ``map`` nginx (dùng với
    ``~*``): :data:`TOKEN_PATH_PREFIXES` (``/`` khớp cả ``%2f``) + tham số query
    có tên chứa ``token``. Hằng duy nhất ``nginx/nginx.conf`` phải chép nguyên
    văn; ``tests/unit/test_che_log_token_nginx.py`` so khớp."""
    duong = [
        p.replace("*", "[a-z_-]+").replace("/", "(?:/|%2f)") for p in TOKEN_PATH_PREFIXES
    ]
    return "|".join(duong + [NGINX_QUERY_TOKEN_MARKER])


#: N17.04 (01-11-2026): access log nginx KHÔNG ghi GIÁ TRỊ query — cắt từ dấu
#: ``?`` ĐẦU TIÊN, bất kể tên tham số. Phân loại log prod 01-11 thấy dãy dạng
#: SĐT là giá trị của ``q`` (Referer), ``search`` VÀ một tham số tên lạ ⇒ che
#: theo TÊN không đủ; owner chọn "bỏ giá trị query". Viết ``[?]`` (không ``\?``)
#: để nginx lẫn Python đọc như nhau, không phụ thuộc cách thoát ``\``. CHỈ áp
#: cho ``map`` nginx — lớp che log backend ở dưới KHÔNG đổi.
NGINX_QUERY_CUT_MARKER = "[?]"


def nginx_access_log_marker_alternation() -> str:
    """Tập dấu hiệu CẮT của hai ``map`` log nginx (``$qlts_request_log`` /
    ``$qlts_referer_log``) = dấu hiệu token (:func:`nginx_token_marker_alternation`)
    + :data:`NGINX_QUERY_CUT_MARKER`. Map cắt từ dấu hiệu ĐẦU TIÊN ⇒ phần còn giữ
    không chứa query nào, cũng không chứa token sau tiền tố đường dẫn. Hằng duy
    nhất ``nginx/nginx.conf`` phải chép nguyên văn; test khoá."""
    return nginx_token_marker_alternation() + "|" + NGINX_QUERY_CUT_MARKER


# (1) token trong đường dẫn — khớp ở bất kỳ vị trí nào, cả dạng ``\/``. Đoạn
# token dừng ở ``/ ? # & " ' \`` khoảng trắng và ``<`` (nên ``<redacted>`` không
# bị che lại — idempotent, vì bản ghi có thể đi qua hai lớp che).
_TOKEN_PATH_RE = re.compile(
    "(" + "|".join(_prefix_regex(p) for p in TOKEN_PATH_PREFIXES) + ")"
    + r"[^\s/?#&\"'\\<>]+"
)

#: Z1 (05-12-2026): host của Zalo Bot API — chìa bot nằm NGAY trong đường dẫn
#: (``https://<host>/bot<CHÌA>/<method>``, ``app/gateways/zalo_bot.py``). Bản chép của
#: ``ZALO_BOT_API_BASE`` (tầng core không import cổng ngoài); test Z1 khoá hai bên bằng nhau.
ZALO_BOT_API_HOST = "bot-api.zaloplatforms.com"
# (1b) chìa Zalo Bot trong URL (``/`` thường, ``\/`` ujson, ``%2F``) — CHỈ khi đứng sau
# đúng host Zalo Bot (``/bot`` trơn là quá rộng). Tầng CHỦ SỞ HỮU của bất biến "chìa
# Zalo Bot không vào log" là MỨC LOGGER ``httpx`` / ``httpcore`` (:data:`_MUC_LOGGER`):
# dòng ``HTTP Request: <URL>`` không bao giờ được ghi. Quy tắc che này là lớp PHÒNG
# THỦ CHIỀU SÂU cho mọi nơi khác in URL ấy (``HTTPStatusError``, log DEBUG, repr…).
# Dừng ở cùng tập ký tự như (1) ⇒ ``<redacted>`` không bị che lại (idempotent).
_ZALO_BOT_URL_RE = re.compile(
    "(" + _slash(ZALO_BOT_API_HOST + "/bot") + ")" + r"[^\s/?#&\"'\\<>]+"
)

#: Hết DÒNG: xuống dòng THẬT hoặc hết chuỗi. Mọi giá trị "không xác định được
#: điểm kết thúc an toàn" bị che TỚI ĐÂY (che THỪA hơn che THIẾU — V6 vòng 3:
#: dừng ở dấu nháy đầu tiên đã để lộ đuôi giá trị có nháy). V6 vòng 4: KHÔNG
#: còn dừng ở ``\\n`` đã thoát — repr của chuỗi (asyncpg ``'GIA\\n0…'``) mang
#: ``\\n`` NGAY TRONG giá trị nên dừng ở đó để lộ phần sau. Đánh đổi: ở dòng
#: JSON đã render mà processor chưa che (hiếm — processor che giá trị thô
#: trước), lần che ở handler gốc nuốt tới cuối dòng JSON.
_HET_DONG = r"(?=\r|\n|$)"
#: Sau nháy ĐÓNG hợp lệ phải là dấu phân cách — nếu không, nháy ấy nằm TRONG giá trị.
_SAU_NHAY = r"(?=[\s,;&)}\]]|\\[nr\"]|$)"
_DA_CHE_RE = r"(?:<redacted>|\[REDACTED\])"

_TEXT_KEY_ALT = (
    "|".join(re.escape(k) for k in sorted(PII_KEYS, key=len, reverse=True))
    + "|"
    + "|".join(r"[A-Za-z0-9_]*%s[A-Za-z0-9_]*" % s for s in SECRET_TEXT_KEY_SUBSTRINGS)
)
_VALUE = (
    r"(?P<v>"
    # đã che ⇒ giữ nguyên (idempotent — bản ghi có thể qua hai lớp che; sau nó có thể
    # là nháy đóng của chuỗi JSON bao ngoài)
    r"\\?[\"']?" + _DA_CHE_RE + r"\\?[\"']?(?![^\s,;&)}\]\"'\\])"
    # nháy kép / đơn hợp lệ: hiểu ký tự thoát (``\\"``), nháy đóng phải theo sau là phân cách
    r"|\"(?:[^\"\\\r\n]|\\.)*\"" + _SAU_NHAY
    + r"|'(?:[^'\\\r\n]|\\.)*'" + _SAU_NHAY
    # nháy hỏng/lồng (``"Gia "Lap" Ten"``) hoặc đã thoát thêm một lớp (``\\"…``) ⇒ che THỪA tới hết dòng
    + r"|\\?[\"'][^\r\n]*?" + _HET_DONG
    # không nháy
    + r"|[^\s\"'&,;)}\]]+"
    r")"
)
# (2a) dạng ``khoá=giá trị`` (query string, câu log tự do).
_KV_EQ_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?P<k>%s)(?P<sep>\s*=\s*)%s" % (_TEXT_KEY_ALT, _VALUE)
)
# (2b) dạng khoá CÓ NGOẶC rồi ``:`` (JSON / repr của dict).
_KV_QUOTED_RE = re.compile(
    r"(?i)(?P<q>\\?[\"'])(?P<k>%s)(?P=q)(?P<sep>\s*:\s*)%s" % (_TEXT_KEY_ALT, _VALUE)
)
# (3) CCCD sau nhãn: "CCCD 0…", "Citizen ID 0…", "citizen_id=0…", "cccd": "0…".
_CCCD_LABEL_RE = re.compile(
    r"(?i)(?P<lbl>(?:cccd|cmnd|citizen[ _-]?id)\W{0,5}?)(?P<num>\d{9,})(?!\d)"
)
# (4) DETAIL của PostgreSQL: ``Key (citizen_id, academic_year)=(0…, 2026)`` —
# unique (``already exists``), khoá ngoại (``is not present`` / ``is still
# referenced``), tạo index (``is duplicated``) và exclusion constraint, nơi
# nhóm THỨ HAI viết thường: ``… conflicts with existing key (…)=(…)``.
#  Giá trị có thể chứa ngoặc / nháy / dấu phẩy (``(Gia (Lap) Ten, 0…)``) ⇒ nhóm giá
#  trị kết thúc ở ``)`` ngay trước một ĐUÔI PostgreSQL đã biết, hoặc ``)``/``).``
#  cuối dòng. Không thấy đuôi nào (dòng cụt) mà cột là PII ⇒ ``_SQL_KEY_CUT_RE`` che
#  tới hết dòng.
_KEY_DUOI = r" (?:already exists|is not present|is still referenced|is duplicated|conflicts with)"
_SQL_KEY_RE = re.compile(
    r"(?<![A-Za-z_])(?P<head>[Kk]ey \((?P<cols>[^=]*?)\)=\()(?P<vals>.*?)"
    r"(?P<tail>\)(?=" + _KEY_DUOI + r"|\.?(?:\\r|\\n|\r|\n|$|(?<!\\)\")))"
)
#  Chỉ khớp khi TÊN CỘT là PII — khớp cả khoá không-PII thì nó nuốt tới hết dòng
#  và che mất một ``Key (phone)=(…`` cụt đứng sau trên cùng dòng.
_SQL_KEY_CUT_RE = re.compile(
    r"(?<![A-Za-z_])(?P<head>[Kk]ey \((?P<cols>[^=)]*?(?:%s)[^=]*?)\)=\()"
    r"(?!<redacted>\))(?P<vals>[^\r\n]*?)" % "|".join(SQL_PII_COLUMN_STEMS)
    + _HET_DONG,
    re.IGNORECASE,
)
# (5) tham số bind trong câu lỗi SQLAlchemy: ``[parameters: ('Nguyen…', '0…')]``.
_SQL_PARAMS_RE = re.compile(
    r"\[parameters: .*?\](?=\\r|\\n|\r|\n|$|\s*\(Background)"
)
# (6) mật khẩu trong URL: ``redis://:pw@host``, ``postgresql://u:pw@host``.
_URL_CRED_RE = re.compile(
    r"(?P<pre>\b[A-Za-z][A-Za-z0-9+.-]*:\\?/\\?/[^:/\s@\"']*:)[^@\s]+?@"
)

# (7) Thông báo PostgreSQL 16 / asyncpg NHÚNG GIÁ TRỊ ĐẦU VÀO (bảng quyết định
# che / không che + lý do: báo cáo V6 vòng 2). Dấu nháy kép có thể ở dạng thoát
# JSON ``\"`` khi dòng đã qua renderer ⇒ ``(?P<q>\\?")`` + ``(?P=q)``.
#
# (7a) ``DETAIL: Failing row contains (…)`` — vi phạm CHECK / NOT NULL / ràng
# buộc phân vùng: PG in NGUYÊN hàng (mọi cột: CCCD, họ tên, email, SĐT…), không
# kèm tên cột ⇒ không giữ chọn lọc được ⇒ che TOÀN BỘ nhóm. Ưu tiên cắt tới
# mốc cấu trúc kế tiếp (``[SQL:`` / ``HINT:`` / ``CONTEXT:`` / ``(Background``)
# để phủ cả giá trị có xuống dòng; không có mốc thì che tới HẾT DÒNG — kể cả khi
# dòng bị cắt cụt không còn ngoặc đóng. KHÔNG dừng ở dấu nháy (V6 vòng 3: giá trị
# JSON/chuỗi có nháy từng làm lộ đuôi hàng). Đánh đổi: phần chữ sau hàng lỗi trên
# CÙNG dòng (vd " khi lưu hồ sơ") cũng bị che.
_PG_FAILING_ROW_RE = re.compile(
    r"Failing row contains \((?:"
    r"(?P<da><redacted>\)\.?)"
    r"|(?P<moc>.{0,8000}?\)\.?(?=(?:\\r|\\n|\r|\n)+(?:\[SQL:|HINT:|CONTEXT:|\(Background)))"
    # V6 vòng 4: không có mốc ⇒ che tới HẾT CHUỖI (giá trị có xuống dòng THẬT,
    # vd "Failing row contains (4242, GIA\n0…, …)." từng lộ dòng thứ hai).
    r"|(?P<dong>.*)"
    + r")",
    re.S,
)
# (7b) ``<nhãn>: "<giá trị>"`` — kiểu dữ liệu sai (``invalid input syntax for
# type integer: "…"``), enum sai, ngày giờ ngoài miền, hex sai.
_PG_NHAN_GIA_TRI_RE = re.compile(
    r"(?P<head>(?:invalid input syntax for(?: type)? [^:\r\n\"]{1,80}"
    r"|invalid input value for enum [^:\r\n\"]{1,80}"
    r"|date/time field value out of range"
    r"|invalid hexadecimal digit): )(?P<q>\\?\")(?!<redacted>(?P=q))(?P<v>[^\r\n]*?)"
    + _HET_DONG
)
# (7c) ``<từ> "<giá trị>" <đuôi>`` — ``value "…" is out of range for type …``,
# ``invalid value "…" for "…"``, ``time zone "…" not recognized``.
_PG_GIA_TRI_GIUA_RE = re.compile(
    r"(?P<head>(?:\bvalue|\binvalid value|\btime zone) )(?P<q>\\?\")(?P<v>.*?)(?P=q)"
    r"(?P<tail> (?:is out of range|for |not recognized))"
)
# (7d) asyncpg (phía client): ``invalid input for query argument $2: '…' (…)``
# — giá trị là repr của tham số bind ⇒ che TỚI HẾT DÒNG (mất cả lý do — chấp nhận;
# V6 vòng 3: repr có ``\\'`` đã thoát thêm một lớp làm lộ đuôi nếu dừng ở nháy).
_ASYNCPG_THAM_SO_RE = re.compile(
    r"(?P<head>invalid input for query argument \$\d+: )(?!<redacted>)(?P<v>[^\r\n]*?)"
    + _HET_DONG
)
# (7e) JSON đầu vào: ``DETAIL: Token "…" is invalid.`` + ``CONTEXT: JSON data,
# line N: <nội dung>`` (nội dung JSON người dùng gửi).
_PG_JSON_TOKEN_RE = re.compile(r"(?P<head>\bToken )(?P<q>\\?\")(?P<v>.*?)(?P=q)(?P<tail> is invalid)")
_PG_JSON_DONG_RE = re.compile(
    r"(?P<head>JSON data, line \d+: )(?!<redacted>)(?P<v>[^\r\n]*?)" + _HET_DONG
)
# (7f) giá trị tham số bind trong CONTEXT/DETAIL: ``unnamed portal parameter
# $1 = '…'`` (log_parameter_max_length_on_error) và ``parameters: $1 = '…'``.
_PG_THAM_SO_BIND_RE = re.compile(r"(?P<head>\$\d+ = )(?P<v>'(?:[^']|'')*')")
# (7g) ``CONTEXT: COPY bảng, line N, column c: "…"`` (hoặc cả dòng COPY).
_PG_COPY_RE = re.compile(
    r"(?P<head>COPY [^,\r\n]{1,128}, line \d+(?:, column [^:\r\n]{1,128})?: )"
    r"(?P<q>\\?\")(?!<redacted>(?P=q))(?P<v>[^\r\n]*?)" + _HET_DONG
)

_DA_CHE = (REDACTED, REDACTED_KEY)


def _thay_nhan_nhay(m: "re.Match[str]") -> str:
    """Giữ nhãn + dấu nháy (+ đuôi nếu có), thay thân giá trị."""
    tail = m.groupdict().get("tail") or ""
    return m.group("head") + m.group("q") + REDACTED + m.group("q") + tail


def _redact_postgres(s: str) -> str:
    s = _PG_FAILING_ROW_RE.sub("Failing row contains (" + REDACTED + ").", s)
    s = _PG_NHAN_GIA_TRI_RE.sub(_thay_nhan_nhay, s)
    s = _PG_GIA_TRI_GIUA_RE.sub(_thay_nhan_nhay, s)
    s = _ASYNCPG_THAM_SO_RE.sub(lambda m: m.group("head") + REDACTED, s)
    s = _PG_JSON_TOKEN_RE.sub(_thay_nhan_nhay, s)
    s = _PG_JSON_DONG_RE.sub(lambda m: m.group("head") + REDACTED, s)
    s = _PG_THAM_SO_BIND_RE.sub(lambda m: m.group("head") + "'" + REDACTED + "'", s)
    s = _PG_COPY_RE.sub(_thay_nhan_nhay, s)
    return s


def _thay_kv(m: "re.Match[str]") -> str:
    """Giữ khoá + phân cách; thay CẢ giá trị (kể cả phần bị che thừa tới hết dòng)
    bằng ``<redacted>`` trong đúng kiểu nháy mở đầu."""
    v = m.group("v")
    if v.strip("\\\"'") in _DA_CHE:
        return m.group(0)
    nhay = "\\\"" if v.startswith("\\\"") else (v[0] if v[0] in "\"'" else "")
    return m.group(0)[: m.start("v") - m.start(0)] + nhay + REDACTED + nhay


def _thay_sql_key(m: "re.Match[str]") -> str:
    if not _SQL_PII_COLUMN_RE.search(m.group("cols")):
        return m.group(0)
    return m.group("head") + REDACTED + m.group("tail")


def _thay_sql_key_cut(m: "re.Match[str]") -> str:
    """``Key (cột PII)=(`` không tìm được đuôi ⇒ che tới hết dòng."""
    if not _SQL_PII_COLUMN_RE.search(m.group("cols")):
        return m.group(0)
    return m.group("head") + REDACTED + ")"


def redact_text(text: str) -> str:
    """Áp MỌI mẫu che lên một chuỗi. Idempotent; không bao giờ ném."""
    if not isinstance(text, str) or not text:
        return text
    try:
        s = _SQL_PARAMS_RE.sub("[parameters: " + REDACTED + "]", text)
        s = _SQL_KEY_RE.sub(_thay_sql_key, s)
        s = _SQL_KEY_CUT_RE.sub(_thay_sql_key_cut, s)
        s = _redact_postgres(s)
        s = _TOKEN_PATH_RE.sub(lambda m: m.group(1) + REDACTED, s)
        s = _ZALO_BOT_URL_RE.sub(lambda m: m.group(1) + REDACTED, s)
        s = _URL_CRED_RE.sub(lambda m: m.group("pre") + REDACTED + "@", s)
        s = _KV_QUOTED_RE.sub(_thay_kv, s)
        s = _KV_EQ_RE.sub(_thay_kv, s)
        s = _CCCD_LABEL_RE.sub(lambda m: m.group("lbl") + REDACTED, s)
        return s
    except Exception:  # noqa: BLE001 — bộ che không được làm hỏng log
        return REDACTED


def is_sensitive_key(key: Any) -> bool:
    """Khoá có phải nhạy cảm theo TÊN không (PII đầy đủ hoặc chứa đoạn bí mật)."""
    if not isinstance(key, str):
        return False
    k = key.lower()
    return k in PII_KEYS or any(s in k for s in SECRET_KEY_SUBSTRINGS)


_SCALAR_AN_TOAN = (
    bool, int, float, type(None), decimal.Decimal, uuid.UUID,
    _dt.date, _dt.datetime, _dt.time, _dt.timedelta,
)
_SAU_TOI_DA = 8


def redact_value(value: Any, _sau: int = 0, _nc: Any = None) -> Any:
    """Che một giá trị bất kỳ (đệ quy dict/list/tuple/set).

    Đối tượng lạ (ngoại lệ, model…) thành chuỗi rồi che — renderer JSON vốn
    cũng ``repr()`` chúng, và chuỗi ấy có thể mang ``DETAIL`` SQL.
    ``_nc``: ngữ cảnh lỗi CSDL của lời gọi log (:class:`_NguCanhLoiCsdl`) — mọi
    CHUỖI (kể cả lồng trong dict/list) lấy từ lỗi CSDL ⇒ CẢ chuỗi thành tóm tắt
    (V6 vòng 5, owner: "cả giá trị ⇒ tóm tắt").
    """
    if isinstance(value, str):
        if _nc is not None:
            tom = _nc.gia_tri(value)
            if tom is not None:
                return tom
        return redact_text(value)
    if isinstance(value, enum.Enum) or isinstance(value, _SCALAR_AN_TOAN):
        return value
    if isinstance(value, BaseException):
        return mo_ta_loi(value)
    if _sau >= _SAU_TOI_DA:
        return redact_value(repr(value), _sau, _nc)
    if isinstance(value, Mapping):
        return {
            k: (REDACTED_KEY if is_sensitive_key(k) else redact_value(v, _sau + 1, _nc))
            for k, v in value.items()
        }
    if isinstance(value, (list, set, frozenset)):
        return [redact_value(v, _sau + 1, _nc) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_value(v, _sau + 1, _nc) for v in value)
    return redact_value(repr(value), _sau, _nc)


# ---------------------------------------------------------------------------
# LỖI CSDL — NGỪNG GHI NỘI DUNG (V6 vòng 4, owner chốt 12-10-2026)
# ---------------------------------------------------------------------------
# Lỗi PostgreSQL / asyncpg / SQLAlchemy mang GIÁ TRỊ trong thông điệp (DETAIL
# hàng lỗi, khoá trùng, tham số bind, repr đầu vào, ``[parameters: …]``) dưới
# vô số dạng — regex không đuổi kịp (F30 lộ lại ở cả ba vòng trước). Nên với lỗi
# CSDL, MỌI cửa ra chỉ ghi TÓM TẮT dựng từ THUỘC TÍNH của ngoại lệ: loại lỗi,
# SQLSTATE, tên ràng buộc, schema/bảng/cột — KHÔNG thông điệp, KHÔNG DETAIL,
# KHÔNG câu SQL, KHÔNG tham số. Các regex ở trên GIỮ làm LỚP PHỤ cho chuỗi đã
# nội suy sẵn mà ta không biết là lỗi CSDL.
#
# Đánh đổi chẩn đoán: MẤT giá trị gây lỗi (hàng / khoá / tham số), câu SQL và
# chữ của thông báo PostgreSQL. CÒN: loại lỗi theo cả chuỗi (vd
# ``IntegrityError<-CheckViolationError``), SQLSTATE, tên ràng buộc, bảng/cột,
# khung traceback (tệp/dòng/hàm), và mọi trường ngữ cảnh của lời gọi log
# (``profile_id``, mã lỗi…).
#
# V6 vòng 5 (owner 13-10): chuỗi ĐÃ nội suy từ lỗi CSDL được nhận ra bằng MỌI
# mảnh chữ của lỗi đã nhận diện — KHÔNG ngưỡng độ dài (vòng 4 bỏ qua chuỗi < 8 /
# dòng < 12 ký tự ⇒ ``DataError("Gia An")`` + ``error=str(e)`` lọt). GIÁ TRỊ lấy
# từ lỗi (``error=str(e)``, đối số ``%s``, chuỗi lồng) ⇒ CẢ giá trị thành tóm tắt;
# CÂU log (``event``, ``msg`` đã nội suy, ``str`` của ngoại lệ BỌC) ⇒ chỉ phần lấy
# từ lỗi thành tóm tắt, chữ khác giữ nguyên.

#: (nhãn trong tóm tắt, các tên thuộc tính có thể mang nó — asyncpg / adapter SA)
_THUOC_TINH_CSDL: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sqlstate", ("sqlstate", "pgcode")),
    ("constraint", ("constraint_name",)),
    ("schema", ("schema_name",)),
    ("table", ("table_name",)),
    ("column", ("column_name",)),
)
_DINH_DANH_AN_TOAN = re.compile(r"[^A-Za-z0-9_.$-]")
_CHUOI_TOI_DA = 16


def _la_loi_csdl_don(e: BaseException) -> bool:
    """MỘT ngoại lệ (không xét chuỗi) có phải lỗi CSDL: ``sqlalchemy.exc.
    StatementError`` (gồm ``DBAPIError`` và lớp con), mọi ngoại lệ của
    ``asyncpg`` (``PostgresError`` + lỗi phía client như ``DataError``), và lỗi
    của adapter DBAPI trong ``sqlalchemy.dialects.*``."""
    try:
        from sqlalchemy.exc import StatementError

        if isinstance(e, StatementError):
            return True
    except Exception:  # noqa: BLE001 — thiếu SQLAlchemy thì xét theo module
        pass
    mod = type(e).__module__ or ""
    return mod == "asyncpg" or mod.startswith(("asyncpg.", "sqlalchemy.dialects."))


def _chuoi_ngoai_le(exc: BaseException) -> list:
    """Mọi ngoại lệ liên quan: chính nó, ``__cause__``, ``__context__`` (KỂ CẢ khi
    ``raise … from None`` — Python vẫn gắn ``__context__``, chỉ đặt cờ không in),
    ``.orig`` của SQLAlchemy và các ngoại lệ con của ``ExceptionGroup`` (NK-422:
    anyio / TaskGroup gói lỗi của request vào nhóm) — đệ quy, không lặp, có trần."""
    kq: list = []
    da_xet: set = set()
    hang = [exc]
    while hang and len(kq) < _CHUOI_TOI_DA:
        e = hang.pop(0)
        if not isinstance(e, BaseException) or id(e) in da_xet:
            continue
        da_xet.add(id(e))
        kq.append(e)
        con = tuple(e.exceptions) if isinstance(e, BaseExceptionGroup) else ()
        ngu_canh = None if e.__suppress_context__ else e.__context__  # BẢN PHÁ NK-7b2 v2
        for tiep in (getattr(e, "orig", None), e.__cause__, ngu_canh, *con):
            if isinstance(tiep, BaseException):
                hang.append(tiep)
    return kq


def loi_csdl_trong_chuoi(exc: Any) -> list:
    """Các lỗi CSDL nằm trong chuỗi của ``exc`` (rỗng nếu không có)."""
    if not isinstance(exc, BaseException):
        return []
    return [e for e in _chuoi_ngoai_le(exc) if _la_loi_csdl_don(e)]


def la_loi_csdl(exc: Any) -> bool:
    """``exc`` là lỗi CSDL, hoặc BỌC một lỗi CSDL ở bất kỳ đâu trong chuỗi."""
    return bool(loi_csdl_trong_chuoi(exc))


def tom_tat_loi_csdl(exc: BaseException) -> str:
    """Tóm tắt CHỈ từ THUỘC TÍNH, ví dụ
    ``DBError[IntegrityError<-CheckViolationError sqlstate=23514 constraint=ck_x table=t]``.
    Không bao giờ đọc ``str()``/``args`` của ngoại lệ."""
    dbs = loi_csdl_trong_chuoi(exc) or [exc]
    ten: list = []
    for e in dbs:
        n = type(e).__name__
        if n not in ten:
            ten.append(n)
    phan = ["<-".join(ten)]
    for nhan, cac_thuoc_tinh in _THUOC_TINH_CSDL:
        gia_tri = None
        for e in dbs:
            for a in cac_thuoc_tinh:
                v = getattr(e, a, None)
                if v:
                    gia_tri = v
                    break
            if gia_tri:
                break
        if gia_tri:
            phan.append("%s=%s" % (nhan, _DINH_DANH_AN_TOAN.sub("_", str(gia_tri))[:63]))
    return "DBError[" + " ".join(phan) + "]"


def _bien_the(s: str) -> set:
    """Chuỗi thô + dạng thoát JSON (có/không ``ensure_ascii``, có/không thoát ``/``)."""
    import json

    out = {s}
    for ascii_ in (True, False):
        try:
            j = json.dumps(s, ensure_ascii=ascii_)[1:-1]
        except Exception:  # noqa: BLE001
            continue
        out.add(j)
        out.add(j.replace("/", "\\/"))
    return out


#: Thuộc tính CHỮ của lỗi CSDL có thể bị nội suy RIÊNG vào câu log. asyncpg 0.30 (đã đo):
#: ``message``/``detail``/``hint`` (hai cái sau có trong ``str``), ``context`` (CONTEXT —
#: KHÔNG có trong ``str``), ``internal_query``; ``where`` là tên của trình điều khiển khác.
_THUOC_TINH_CHU_CSDL = ("message", "detail", "hint", "context", "where", "internal_query")
#: Nhãn đầu dòng của thông báo PostgreSQL / SQLAlchemy: ``DETAIL:  …``, ``[SQL: …]``.
_NHAN_DONG_RE = re.compile(
    r"^\s*(?:\[[A-Za-z ]+:\s*(?P<a>.*?)\]?|[A-Z][A-Z ]*:\s+(?P<b>.*?))\s*$", re.S
)
#: Đuôi mà bộ cắt chuỗi hay thêm (celery ``safe_repr``, ``…``) — bỏ trước khi so phần đầu.
_DUOI_CAT = ("...", "\u2026")


def _chu_an(obj: Any, ham: Any) -> str:
    """``str``/``repr`` không bao giờ ném (ngoại lệ có ``__str__`` hỏng)."""
    try:
        kq = ham(obj)
    except Exception:  # noqa: BLE001
        return ""
    return kq if isinstance(kq, str) else ""


def _co_chu_so(x: str) -> bool:
    return any(c.isalnum() for c in x)


def _manh_cua(e: BaseException) -> set:
    """MỌI mảnh chữ của MỘT lỗi CSDL — KHÔNG ngưỡng độ dài: ``str``/``repr``;
    mọi chuỗi trong ``args``; thuộc tính chữ (``message``, ``detail``, ``hint``,
    ``context``, ``where``, ``internal_query``); câu SQL và ``repr`` bộ tham số của
    ``StatementError``; rồi TỪNG DÒNG của các mảnh ấy và phần sau nhãn đầu dòng
    (``DETAIL:  …`` ⇒ ``…``). Bỏ mảnh không có chữ/số nào (``)``, ``...``) —
    không mang giá trị, mà thay chúng thì phá mọi câu log. KHÔNG tách TỪNG tham
    số bind: tham số ngắn (``"M"``, ``"1"``) sẽ khớp khắp nơi; ``repr`` cả bộ
    tham số vẫn là một mảnh."""
    goc = [_chu_an(e, str), _chu_an(e, repr)]
    goc += [a for a in (getattr(e, "args", None) or ()) if isinstance(a, str)]
    for ten in _THUOC_TINH_CHU_CSDL:
        v = getattr(e, ten, None)
        if isinstance(v, str):
            goc.append(v)
    cau_sql = getattr(e, "statement", None)
    if isinstance(cau_sql, str):
        goc.append(cau_sql)
    tham_so = getattr(e, "params", None)
    if tham_so:
        goc.append(_chu_an(tham_so, repr))
    manh: set = set()
    for chuoi in goc:
        for dong in [chuoi] + chuoi.splitlines():
            for x in (dong, dong.strip()):
                if x and _co_chu_so(x):
                    manh.add(x)
            m = _NHAN_DONG_RE.match(dong)
            if m:
                phan_sau = (m.group("a") or m.group("b") or "").strip()
                if phan_sau and _co_chu_so(phan_sau):
                    manh.add(phan_sau)
    return manh


def _mau_thay(bang: dict) -> "Optional[re.Pattern[str]]":
    """Một regex khớp MỌI mảnh — dài trước, nên ở cùng vị trí mảnh dài nhất thắng;
    thay MỘT lượt (mảnh không khớp lại bên trong tóm tắt vừa chèn)."""
    if not bang:
        return None
    return re.compile("|".join(re.escape(k) for k in sorted(bang, key=len, reverse=True)))


# K2a (09-12-2026, Codex rà mã NK-422 — CHẶN "chi phí che nhật ký không trần"): mảnh chữ lấy từ ngoại lệ có thể
# mang NGUYÊN thân request (lỗi ``missing`` của FastAPI chép cả thân vào ``input``; nginx cho tới 10 MB). Biên dịch
# regex từ mảnh như thế chặn vòng sự kiện nhiều giây–phút, ngốn bộ nhớ, và mẫu bị giữ trong bộ nhớ đệm của ``re``
# (512 mẫu). Nên regex dựng từ dữ liệu CÓ TRẦN:
#   * chỉ mảnh dài ≤ :data:`_TRAN_MANH` ký tự, tối đa :data:`_SO_MANH_REGEX_TOI_DA` mảnh (trước biến thể JSON) vào
#     regex ⇒ mẫu ≤ ~64 × 256 ký tự (× 3 biến thể) dù thân lớn bao nhiêu;
#   * mảnh dài hơn / vượt số ⇒ SO CHUỖI CON (``in`` / ``split`` — tuyến tính, không biên dịch, không vào bộ nhớ đệm
#     ``re``), cùng kết quả thay; RIÊNG lỗi kiểm dữ liệu, dòng mang DẤU GIÁ TRỊ dài / dư bị BỎ khỏi bảng vì luật dấu
#     dựng sẵn (:data:`_DAU_GIA_TRI_RE`) thay CẢ dòng / CẢ giá trị chứa dấu (xem :class:`_NguCanhLoiKiemDuLieu`).
#: Mảnh dài hơn ⇒ KHÔNG vào regex. 256: thông điệp lỗi CSDL / pydantic thường (một-hai lỗi) và từng dòng của chúng
#: nằm dưới mức này nên đường cũ (regex một lượt) giữ nguyên cho ca thường; mảnh dài hơn chỉ đổi cách tìm.
_TRAN_MANH = 256
#: Số mảnh tối đa trong MỘT regex (trước biến thể JSON).
_SO_MANH_REGEX_TOI_DA = 64


def _thay_chuoi_con(t: str, ds: list) -> list:
    """Thay MỌI lần xuất hiện của từng mảnh trong ``ds`` (``[(mảnh, mô tả)]``, dài trước) bằng so chuỗi con — KHÔNG
    regex. Trả danh sách đoạn: chuỗi CHƯA thay, hoặc bộ một phần tử ``(mô tả,)`` cho phần đã thay (lượt sau không
    khớp lại bên trong mô tả vừa chèn — như regex một lượt)."""
    phan: list = [t]
    for m, tom in ds:
        moi: list = []
        for p in phan:
            if isinstance(p, str) and len(m) <= len(p) and m in p:
                for i, q in enumerate(p.split(m)):
                    if i:
                        moi.append((tom,))
                    if q:
                        moi.append(q)
            else:
                moi.append(p)
        phan = moi
    return phan


class _NguCanhThay:
    """Bảng "mảnh chữ lấy từ một ngoại lệ ⇒ mô tả an toàn" cho MỘT lời gọi log — MỘT cơ
    chế thay chữ đã chèn sẵn, dùng chung cho lỗi CSDL (V6) và lỗi kiểm dữ liệu (NK-422).
    ``bang``: mảnh ⇒ mô tả (luôn được thay: regex nếu ngắn và còn chỗ, không thì so chuỗi con);
    ``bang_bo_duoc``: mảnh được phép BỎ khi dài / vượt số (đã có luật khác phủ — dòng mang dấu giá
    trị của lỗi kiểm dữ liệu); ``dau``: (``str``/``repr`` ĐẦY ĐỦ, mô tả) — để bắt bản bị CẮT.
    ``bien_the_dai``: mảnh dài có so cả dạng thoát JSON không — ``bool`` hoặc hàm ``mảnh ⇒ bool`` (lỗi kiểm
    dữ liệu: chỉ mảnh KHÔNG mang dấu giá trị — dấu còn nguyên trong dạng JSON nên luật dấu phủ; tránh
    ``json.dumps`` nhiều MB)."""

    __slots__ = ("tom", "_bang", "_mau", "_bang_json", "_mau_json", "_dai", "_dau")

    def __init__(
        self, tom: str, bang: dict, dau: list,
        bang_bo_duoc: Optional[dict] = None, bien_the_dai: Any = True,
    ) -> None:
        self.tom = tom
        ngan: dict = {}
        dai: dict = {}
        for nguon, bo_duoc in ((bang, False), (bang_bo_duoc or {}, True)):
            for m, t in nguon.items():
                if m in ngan or m in dai:
                    continue
                if len(m) <= _TRAN_MANH and len(ngan) < _SO_MANH_REGEX_TOI_DA:
                    ngan[m] = t
                elif not bo_duoc:
                    dai[m] = t
        bang_json: dict = {}
        for m, t in ngan.items():
            for b in _bien_the(m):
                bang_json.setdefault(b, t)
        dai_bt: dict = {}
        for m, t in dai.items():
            co_bien_the = bien_the_dai(m) if callable(bien_the_dai) else bien_the_dai
            for b in (_bien_the(m) if co_bien_the else (m,)):
                dai_bt.setdefault(b, t)
        self._bang, self._mau = ngan, _mau_thay(ngan)
        self._bang_json, self._mau_json = bang_json, _mau_thay(bang_json)
        self._dai = sorted(dai_bt.items(), key=lambda kv: len(kv[0]), reverse=True)
        self._dau = dau

    def _ban_cat(self, v: str) -> Optional[str]:
        """``v`` (bỏ đuôi ``...``) là PHẦN ĐẦU của ``str``/``repr`` một lỗi trong bảng —
        bản bị cắt (``str(e)[:500]``, ``safe_repr`` của celery) ⇒ tóm tắt."""
        c = v.strip()
        for duoi in _DUOI_CAT:
            if c.endswith(duoi):
                c = c[: -len(duoi)].rstrip()
        if not c or not _co_chu_so(c):
            return None
        for day_du, tom in self._dau:
            if day_du.startswith(c):
                return tom
        return None

    def gia_tri(self, v: str) -> Optional[str]:
        """GIÁ TRỊ lấy từ lỗi (chứa một mảnh, hoặc là bản cắt) ⇒ tóm tắt cho CẢ giá
        trị; ``None`` nếu không lấy từ lỗi nào trong bảng."""
        if self._mau is not None:
            m = self._mau.search(v)
            if m is not None:
                return self._bang[m.group(0)]
        for manh, tom in self._dai:
            if len(manh) <= len(v) and manh in v:
                return tom
        return self._ban_cat(v)

    def cau(self, t: str) -> str:
        """CÂU log: chỉ phần lấy từ lỗi (mọi mảnh, cả dạng thoát JSON) thành tóm
        tắt, chữ khác giữ nguyên; cả câu là bản cắt của lỗi ⇒ tóm tắt. Mảnh dài
        (so chuỗi con) thay TRƯỚC, regex của mảnh ngắn chạy trên phần còn lại."""
        tom = self._ban_cat(t)
        if tom is not None:
            return tom
        phan = _thay_chuoi_con(t, self._dai) if self._dai else [t]
        if self._mau_json is not None:
            bang = self._bang_json
            mau = self._mau_json
            phan = [mau.sub(lambda m: bang[m.group(0)], p) if isinstance(p, str) else p for p in phan]
        return "".join(p if isinstance(p, str) else p[0] for p in phan)


class _NguCanhCheHet:
    """Dựng ngữ cảnh lỗi CSDL HỎNG ⇒ che hết chữ có thể lấy từ lỗi (fail-closed)."""

    tom = REDACTED

    @staticmethod
    def gia_tri(v: str) -> str:
        return REDACTED

    @staticmethod
    def cau(t: str) -> str:
        return REDACTED


class _NguCanhLoiCsdl(_NguCanhThay):
    """Mọi lỗi CSDL liên quan tới MỘT lời gọi log (ngoại lệ gắn kèm + ngoại lệ ĐANG
    xử lý): tóm tắt của từng nguồn và MỌI mảnh chữ của chúng."""

    __slots__ = ()

    def __init__(self, nguon: list) -> None:
        tom_dau = tom_tat_loi_csdl(nguon[0])
        bang: dict = {}
        dau: list = []  # (str/repr ĐẦY ĐỦ của một lỗi CSDL, tóm tắt) — để bắt bản bị CẮT
        for exc in nguon:
            tom = tom_tat_loi_csdl(exc)
            for e in loi_csdl_trong_chuoi(exc):
                for day_du in (_chu_an(e, str), _chu_an(e, repr)):
                    if day_du:
                        dau.append((day_du, tom))
                for m in _manh_cua(e):
                    bang.setdefault(m, tom)
        super().__init__(tom_dau, bang, dau)


# ---------------------------------------------------------------------------
# LỖI KIỂM DỮ LIỆU — KHÔNG GHI GIÁ TRỊ (NK-422, owner 09-12-2026: Q-NK-1 = gộp, Q-NK-2 = không cờ gỡ lỗi)
# ---------------------------------------------------------------------------
# ``ValidationError`` của pydantic chèn ``input_value=<giá trị gửi lên>`` vào thông điệp; lỗi kiểm dữ liệu
# của FastAPI (lớp cha ``ValidationException``: lỗi request, websocket, PHẢN HỒI) in nguyên từng lỗi kèm
# ``input``. Không có nhãn nào để regex bắt. Nên — như lỗi CSDL — MỌI cửa ra nhận diện THEO LỚP, đi CẢ chuỗi
# ``__cause__`` / ``__context__`` (kể cả ``raise … from None``) và:
#   * mắt xích kiểm dữ liệu ⇒ ``app.utils.redact.mo_ta_loi_an_toan`` (chủ sở hữu mô tả lỗi kiểm dữ liệu:
#     vị trí đã lọc + mã lỗi; lớp không nhận cờ loại trừ — lớp của FastAPI — ⇒ CHỈ tên lớp);
#   * mắt xích KHÁC trong cùng chuỗi ⇒ CHỈ tên lớp (chữ của nó có thể đã nội suy giá trị — ``BadRequest(f"…{e}")``);
#     lỗi CSDL trong chuỗi vẫn ra tóm tắt thuộc tính (đã an toàn);
#   * chữ ĐÃ chèn sẵn (``error=str(e)``, ``f"…{e}"``, ``%(exc)s`` của Celery) ⇒ thay theo ngoại lệ gắn kèm /
#     ĐANG xử lý — cùng cơ chế :class:`_NguCanhThay` với lỗi CSDL.
# Đánh đổi (owner chấp nhận 09-12, câu 8): nhật ký mất giá trị gây lỗi và chữ của câu lỗi bọc (kể cả câu cố ý
# an toàn như ``council_candidate_service`` "Dòng N: … trường X"); PHẢN HỒI cho người gửi KHÔNG đổi. ``loc`` lọc
# bằng ``_vi_tri_an_toan`` giữ mọi chuỗi dạng tên biến ⇒ khoá dict lấy từ dữ liệu (vd "SV2026001") vẫn in —
# yếu hơn bộ lọc theo tên khai của handler 422; chấp nhận cho lỗi ném trong mã.

#: Câu thay cho chữ của mắt xích KHÔNG phải lỗi kiểm dữ liệu trong một chuỗi có lỗi kiểm dữ liệu.
CHU_LOI_DA_BO = "<chữ lỗi đã bỏ: chuỗi ngoại lệ có lỗi kiểm dữ liệu>"
#: DẤU GIÁ TRỊ — dựng sẵn MỘT lần ở mức mô-đun (K2a: không bao giờ dựng regex từ giá trị). Chữ của lỗi kiểm dữ liệu
#: mang giá trị đều nằm trên dòng có một trong các dấu này: dòng lỗi pydantic (``… [type=…, input_value=…]``), dòng
#: lỗi của FastAPI (``{'type': …, 'loc': …, 'msg': …, 'input': …, 'ctx': …}`` — ``msg`` / ``ctx`` của validator tự
#: viết có thể chép giá trị). Dạng đã thoát (JSON ``\"input\":``, ``repr`` ``\'input\':``) vẫn khớp: nháy MỞ khớp ở
#: ngay sau ``\``, ``\\*`` giữa tên khoá và nháy ĐÓNG nhận ``\``.
#: Dùng ở ba chỗ: chọn dòng làm mảnh; CỔNG lười; và luật thay CẢ giá trị / CẢ dòng chứa dấu (lệch về phía che thừa).
#: Codex vòng 2 (SỬA 1): mọi chỗ dùng CHỈ hỏi "có khớp không" (``search`` trong điều kiện — không dùng vị trí / nhóm)
#: và chạy TRƯỚC trần độ dài trên chữ KHÔNG trần ⇒ mẫu KHÔNG được mở đầu bằng lượng từ. Bỏ ``\\*`` đầu nhánh nháy
#: (khớp được rỗng ⇒ tập chuỗi "có khớp" giữ nguyên) — bản cũ thử lại ở mọi vị trí của một dải ``\`` và lùi từng ký
#: tự ⇒ bình phương độ dài dải (canh: ``tests/security/test_nk422_chi_phi_che_nhat_ky.py`` CP-5).
_DAU_GIA_TRI_RE = re.compile(r"input_value=|\[type=|['\"](?:input|msg|ctx|type)\\*['\"]\s*:")
#: Dòng tiêu đề thông điệp lỗi kiểm dữ liệu (``1 validation error for M``, ``2 validation errors:``) — bản CẮT phần
#: đầu (trước dấu giá trị đầu tiên) vẫn có thể mang ``msg`` của validator ⇒ cổng lười phải mở khi thấy nó.
#: ``\d`` (MỘT chữ số), không ``\d+``: chỉ hỏi "có khớp" — ``N validation`` khớp thì chữ số CUỐI của N đứng ngay trước
#: `` validation`` ⇒ tập chuỗi "có khớp" giữ nguyên; ``\d+`` mở đầu ⇒ bình phương trên dải chữ số (canh: CP-6).
_TIEU_DE_KDL_RE = re.compile(r"\d validation errors?\b")
#: Câu / giá trị dài hơn (khi đã qua cổng của lỗi kiểm dữ liệu) ⇒ thay CẢ bằng mô tả an toàn, không quét từng mảnh —
#: chặn trên chi phí quét (``số mảnh × độ dài``) cho chữ nhiều MB. 64 KiB: gấp hàng trăm lần một dòng log thường.
_TRAN_CAU_KDL = 65536
#: Số mảnh "phải giữ" (``str`` / ``repr`` / đối số chuỗi của mắt xích) dài hơn :data:`_TRAN_MANH` tối đa; vượt ⇒
#: mọi chữ qua cổng thành mô tả an toàn (fail-closed).
_SO_MANH_DAI_TOI_DA = 64
#: Số đối số chuỗi tối đa lấy làm mảnh từ MỘT mắt xích.
_SO_DOI_SO_TOI_DA = 8


def _lop_loi_kiem_du_lieu() -> tuple:
    """Các lớp lỗi kiểm dữ liệu: ``pydantic_core.ValidationError`` (= ``pydantic.ValidationError``) và lớp cha
    ``fastapi.exceptions.ValidationException``. CHỈ đọc module ĐÃ nạp (``sys.modules``): module chưa nạp thì không
    thể có đối tượng của lớp ấy — và tệp này (cũng được tiến trình dòng lệnh nạp) không kéo pydantic / FastAPI vào.

    K3 (09-12-2026, Codex rà mã NK-422): GỠ ba lớp con dự phòng (``RequestValidationError`` /
    ``WebSocketRequestValidationError`` / ``ResponseValidationError`` khi thiếu lớp cha). Ở ``fastapi`` đang ghim
    nhánh ấy không bao giờ chạy (mã chết không ca nào đo — bản phá NK-7c không phân biệt được nhánh nào bị gỡ);
    ``tests/unit/test_nk_cua_ra_loi_kiem_du_lieu.py::test_nk7c2_lop_cha_fastapi_ton_tai_va_phu_ba_lop_con`` khẳng
    định lớp cha CÓ và là cha của cả ba ⇒ nâng FastAPI mà mất lớp cha thì ca ấy ĐỎ (cùng NK-7c) thay vì lặng lẽ chạy
    một nhánh chưa từng đo."""
    import sys

    lop: list = []
    v = getattr(sys.modules.get("pydantic_core"), "ValidationError", None)
    if isinstance(v, type):
        lop.append(v)
    fe = sys.modules.get("fastapi.exceptions")
    cha = getattr(fe, "ValidationException", None)
    if isinstance(cha, type):
        lop.append(cha)
    return tuple(lop)


def _la_loi_kiem_du_lieu_don(e: Any, lop: Optional[tuple] = None) -> bool:
    """MỘT ngoại lệ (không xét chuỗi) có phải lỗi kiểm dữ liệu."""
    lop = _lop_loi_kiem_du_lieu() if lop is None else lop
    return bool(lop) and isinstance(e, lop)


def loi_kiem_du_lieu_trong_chuoi(exc: Any) -> list:
    """Các lỗi kiểm dữ liệu nằm trong chuỗi của ``exc`` (chính nó, ``__cause__``, ``__context__`` kể cả khi
    ``from None``, ``.orig``, ngoại lệ con của nhóm); rỗng nếu không có."""
    if not isinstance(exc, BaseException):
        return []
    lop = _lop_loi_kiem_du_lieu()
    if not lop:
        return []
    return [e for e in _chuoi_ngoai_le(exc) if isinstance(e, lop)]


def la_loi_kiem_du_lieu(exc: Any) -> bool:
    """``exc`` là lỗi kiểm dữ liệu, hoặc BỌC một lỗi kiểm dữ liệu ở bất kỳ đâu trong chuỗi."""
    return bool(loi_kiem_du_lieu_trong_chuoi(exc))


def la_loi_can_khung_an_toan(exc: Any) -> bool:
    """MỘT vị từ cho mọi nơi chọn giữa traceback THÔ và :func:`dinh_dang_traceback_an_toan`: chuỗi của ``exc``
    có lỗi CSDL (V6) hoặc lỗi kiểm dữ liệu (NK-422) ⇒ traceback thô sẽ in lại giá trị ⇒ phải dùng khung an toàn."""
    return la_loi_csdl(exc) or la_loi_kiem_du_lieu(exc)


def _mo_ta_mat_xich_kiem_du_lieu(e: BaseException) -> str:
    """Mô tả MỘT lỗi kiểm dữ liệu — bộ mô tả có sẵn ``app.utils.redact.mo_ta_loi_an_toan`` (nhập trong thân
    hàm: ``redact.py`` không phụ thuộc gì, không có tác dụng phụ khi nạp)."""
    from app.utils.redact import mo_ta_loi_an_toan

    return mo_ta_loi_an_toan(e)


def mo_ta_loi_kiem_du_lieu(exc: BaseException) -> str:
    """Mô tả cho LOG của ``exc`` khi chuỗi của nó có lỗi kiểm dữ liệu — KHÔNG chữ lỗi nào: chính nó là lỗi kiểm
    dữ liệu ⇒ :func:`_mo_ta_mat_xich_kiem_du_lieu`; khác ⇒ tên lớp + mô tả các lỗi kiểm dữ liệu nó bọc."""
    try:
        kdl = loi_kiem_du_lieu_trong_chuoi(exc)
        if any(e is exc for e in kdl):
            return _mo_ta_mat_xich_kiem_du_lieu(exc)
        return "%s %s; bọc: %s" % (
            type(exc).__name__,
            CHU_LOI_DA_BO,
            " | ".join(_mo_ta_mat_xich_kiem_du_lieu(e) for e in kdl),
        )
    except Exception:  # noqa: BLE001 — bộ mô tả hỏng ⇒ chỉ tên lớp (fail-closed)
        return "%s %s" % (type(exc).__name__, CHU_LOI_DA_BO)


def _manh_loi_kiem_du_lieu(e: BaseException, la_kdl: bool) -> tuple:
    """Mảnh chữ của MỘT mắt xích trong chuỗi có lỗi kiểm dữ liệu: ``(phải giữ, dòng mang dấu)``. Phải giữ:
    ``str`` / ``repr`` / chuỗi trong ``args``. Với chính lỗi kiểm dữ liệu thêm TỪNG DÒNG mang dấu giá trị
    (:data:`_DAU_GIA_TRI_RE`) — bắt cả chữ chép một dòng của thông điệp; nhóm này được BỎ khi dài / vượt số vì
    luật dấu thay cả dòng chứa dấu."""
    goc = [_chu_an(e, str), _chu_an(e, repr)]
    goc += [a for a in (getattr(e, "args", None) or ()) if isinstance(a, str)][:_SO_DOI_SO_TOI_DA]
    manh: set = set()
    dong_dau: set = set()
    for chuoi in goc:
        if chuoi and _co_chu_so(chuoi):
            manh.add(chuoi)
        if la_kdl and _DAU_GIA_TRI_RE.search(chuoi):
            for dong in chuoi.splitlines():
                if _DAU_GIA_TRI_RE.search(dong):
                    for x in (dong, dong.strip()):
                        if x and _co_chu_so(x):
                            dong_dau.add(x)
    return manh, dong_dau - manh


def _khong_mang_dau(m: str) -> bool:
    """Mảnh dài KHÔNG chứa dấu giá trị ⇒ cần so cả dạng thoát JSON (luật dấu không phủ nó)."""
    return not _DAU_GIA_TRI_RE.search(m)


def _thay_dong_mang_dau(t: str, tom: str) -> str:
    """Luật dấu (dựng sẵn, không regex từ giá trị): mỗi DÒNG của ``t`` còn chứa dấu giá trị ⇒ cả dòng thành ``tom``
    (giữ ký tự xuống dòng). Lệch về phía che thừa: chữ khác cùng dòng cũng mất."""
    if not _DAU_GIA_TRI_RE.search(t):
        return t
    ra: list = []
    for dong in t.splitlines(True):
        if _DAU_GIA_TRI_RE.search(dong):
            than = dong.rstrip("\r\n")
            ra.append(tom + dong[len(than):])
        else:
            ra.append(dong)
    return "".join(ra)


def _mat_xich_khac(nguon: list) -> list:
    """Mọi mắt xích (không lặp) trong chuỗi của các ngoại lệ nguồn — trừ lỗi CSDL (:class:`_NguCanhLoiCsdl` lo)."""
    kq: list = []
    for exc in nguon:
        for x in _chuoi_ngoai_le(exc):
            if not _la_loi_csdl_don(x) and all(x is not y for y in kq):
                kq.append(x)
    return kq


def _dung_bang_ngoai(nguon: list) -> _NguCanhThay:
    """Bảng RẺ cho CỔNG lười: mảnh của mắt xích mà CHÍNH NÓ không phải lỗi kiểm dữ liệu (lỗi BỌC — kể cả
    ``BadRequest(f"…{giá trị}")`` ném trong ``except`` — và ngữ cảnh: chữ do mã đặt, thường ngắn; ``str`` của ngoại
    lệ thường trả nguyên đối số, không định dạng lại). Chỉ dùng để biết "chữ có lấy từ lỗi không"; mô tả thay thật
    lấy từ bảng đầy đủ."""
    lop = _lop_loi_kiem_du_lieu()
    bang: dict = {}
    dau: list = []
    for x in _mat_xich_khac(nguon):
        if _la_loi_kiem_du_lieu_don(x, lop):
            continue
        tom = "%s %s" % (type(x).__name__, CHU_LOI_DA_BO)
        for day_du in (_chu_an(x, str), _chu_an(x, repr)):
            if day_du:
                dau.append((day_du, tom))
        for m in _manh_loi_kiem_du_lieu(x, False)[0]:
            bang.setdefault(m, tom)
    return _NguCanhThay(CHU_LOI_DA_BO, bang, dau, bien_the_dai=_khong_mang_dau)


def _dung_bang_day_du(nguon: list, tom_dau: str) -> tuple:
    """Bảng ĐẦY ĐỦ (chỉ dựng khi chữ đã qua cổng): mảnh của MỌI mắt xích ⇒ mô tả an toàn của mắt xích ấy.
    Trả ``(bảng, vượt)`` — ``vượt``: số mảnh "phải giữ" dài vượt :data:`_SO_MANH_DAI_TOI_DA` (fail-closed ở lớp gọi)."""
    lop = _lop_loi_kiem_du_lieu()
    bang: dict = {}
    bang_dong: dict = {}
    dau: list = []
    for x in _mat_xich_khac(nguon):
        if la_loi_kiem_du_lieu(x):
            tom = mo_ta_loi_kiem_du_lieu(x)
        else:
            tom = "%s %s" % (type(x).__name__, CHU_LOI_DA_BO)
        for day_du in (_chu_an(x, str), _chu_an(x, repr)):
            if day_du:
                dau.append((day_du, tom))
        manh, dong_dau = _manh_loi_kiem_du_lieu(x, _la_loi_kiem_du_lieu_don(x, lop))
        for m in manh:
            bang.setdefault(m, tom)
        for m in dong_dau:
            bang_dong.setdefault(m, tom)
    vuot = sum(1 for m in bang if len(m) > _TRAN_MANH) > _SO_MANH_DAI_TOI_DA
    return _NguCanhThay(tom_dau, bang, dau, bang_bo_duoc=bang_dong, bien_the_dai=_khong_mang_dau), vuot


class _NguCanhLoiKiemDuLieu:
    """Mọi ngoại lệ có lỗi kiểm dữ liệu trong chuỗi, liên quan tới MỘT lời gọi log: mảnh chữ của MỌI mắt xích
    (trừ lỗi CSDL — :class:`_NguCanhLoiCsdl` lo) ⇒ mô tả an toàn của mắt xích ấy.

    K2a (09-12-2026) — LƯỜI + CÓ TRẦN. Handler 422 ghi log TRONG ``except`` của Starlette, nên MỌI request 422 có
    ngữ cảnh này; ``str`` của lỗi FastAPI chép nguyên thân request. Vì vậy KHÔNG dựng gì lúc tạo:
      * CỔNG (:meth:`_qua_cong`): chữ chỉ có thể chứa mảnh của lỗi kiểm dữ liệu khi có dấu giá trị
        (:data:`_DAU_GIA_TRI_RE`) hoặc tiêu đề (:data:`_TIEU_DE_KDL_RE`) — mọi dạng ``str`` / ``repr`` / dòng / bản
        cắt mang giá trị của pydantic và FastAPI đều có một trong hai, cả khi đã thoát JSON — hoặc chứa mảnh của
        mắt xích KHÁC (lỗi bọc: bảng rẻ :func:`_dung_bang_ngoai`). Không qua cổng ⇒ giữ nguyên, không dựng bảng
        (câu ``Request validation error: N errors`` của handler 422 không qua cổng);
      * qua cổng: chữ dài > :data:`_TRAN_CAU_KDL` ⇒ CẢ chữ thành mô tả; không thì bảng đầy đủ
        (:func:`_dung_bang_day_du`, có trần của :class:`_NguCanhThay`) rồi luật dấu (:func:`_thay_dong_mang_dau` /
        giá trị chứa dấu ⇒ cả giá trị).
    Dựng hỏng ⇒ che hết (fail-closed, như :class:`_NguCanhCheHet`)."""

    __slots__ = ("_nguon", "_tom", "_ngoai", "_day_du", "_vuot")

    def __init__(self, nguon: list) -> None:
        self._nguon = nguon
        self._tom: Optional[str] = None
        self._ngoai: Any = None
        self._day_du: Any = None
        self._vuot = False

    @property
    def tom(self) -> str:
        if self._tom is None:
            self._tom = mo_ta_loi_kiem_du_lieu(self._nguon[0])
        return self._tom

    def _bang_ngoai(self) -> Any:
        if self._ngoai is None:
            try:
                self._ngoai = _dung_bang_ngoai(self._nguon)
            except Exception:  # noqa: BLE001 — dựng hỏng ⇒ che hết
                self._ngoai = _NguCanhCheHet()
        return self._ngoai

    def _bang_day_du(self) -> Any:
        if self._day_du is None:
            try:
                self._day_du, self._vuot = _dung_bang_day_du(self._nguon, self.tom)
            except Exception:  # noqa: BLE001 — dựng hỏng ⇒ che hết
                self._day_du = _NguCanhCheHet()
        return self._day_du

    def _qua_cong(self, s: str) -> bool:
        if _DAU_GIA_TRI_RE.search(s) or _TIEU_DE_KDL_RE.search(s):
            return True
        return self._bang_ngoai().gia_tri(s) is not None

    def gia_tri(self, v: str) -> Optional[str]:
        """GIÁ TRỊ lấy từ lỗi ⇒ mô tả cho CẢ giá trị; giá trị qua cổng mà dài, hoặc còn dấu giá trị ⇒ mô tả."""
        if not self._qua_cong(v):
            return None
        if len(v) > _TRAN_CAU_KDL or _DAU_GIA_TRI_RE.search(v):
            return self.tom
        bang = self._bang_day_du()
        if self._vuot:
            return self.tom
        return bang.gia_tri(v)

    def cau(self, t: str) -> str:
        """CÂU log: phần lấy từ lỗi thành mô tả (bảng đầy đủ), rồi dòng còn dấu giá trị thành mô tả."""
        if not self._qua_cong(t):
            return t
        if len(t) > _TRAN_CAU_KDL:
            return self.tom
        bang = self._bang_day_du()
        if self._vuot:
            return self.tom
        return _thay_dong_mang_dau(bang.cau(t), self.tom)


class _NguCanhGop:
    """Ghép nhiều ngữ cảnh thay chữ (lỗi kiểm dữ liệu TRƯỚC — chặt hơn — rồi lỗi CSDL)."""

    __slots__ = ("_cac",)

    def __init__(self, cac: tuple) -> None:
        self._cac = cac

    @property
    def tom(self) -> str:
        return self._cac[0].tom

    def gia_tri(self, v: str) -> Optional[str]:
        for nc in self._cac:
            tom = nc.gia_tri(v)
            if tom is not None:
                return tom
        return None

    def cau(self, t: str) -> str:
        for nc in self._cac:
            t = nc.cau(t)
        return t


def _ngu_canh_loi_kiem_du_lieu(*cac_loi: Any) -> Any:
    """Ngữ cảnh lỗi kiểm dữ liệu cho một lời gọi log; ``None`` khi không ngoại lệ nào là / bọc lỗi kiểm dữ
    liệu. Dựng hỏng ⇒ che hết (fail-closed)."""
    nguon: list = []
    for e in cac_loi:
        if isinstance(e, BaseException) and la_loi_kiem_du_lieu(e) and all(e is not x for x in nguon):
            nguon.append(e)
    if not nguon:
        return None
    try:
        return _NguCanhLoiKiemDuLieu(nguon)
    except Exception:  # noqa: BLE001
        return _NguCanhCheHet()


def _ngu_canh_log(*cac_loi: Any) -> Any:
    """Ngữ cảnh thay chữ cho MỘT lời gọi log từ các ngoại lệ liên quan (gắn kèm + ĐANG xử lý): lỗi kiểm dữ liệu
    (NK-422) và lỗi CSDL (V6); ``None`` khi không có gì phải thay."""
    kdl = _ngu_canh_loi_kiem_du_lieu(*cac_loi)
    csdl = _ngu_canh_loi_csdl(*cac_loi)
    if kdl is None:
        return csdl
    if csdl is None:
        return kdl
    return _NguCanhGop((kdl, csdl))


def _ngu_canh_loi_csdl(*cac_loi: Any) -> Any:
    """Ngữ cảnh lỗi CSDL cho một lời gọi log; ``None`` khi không ngoại lệ nào là /
    bọc lỗi CSDL."""
    nguon: list = []
    for e in cac_loi:
        if isinstance(e, BaseException) and la_loi_csdl(e) and all(e is not x for x in nguon):
            nguon.append(e)
    if not nguon:
        return None
    try:
        return _NguCanhLoiCsdl(nguon)
    except Exception:  # noqa: BLE001
        return _NguCanhCheHet()


def thay_loi_csdl_trong_chuoi(text: Any, exc: Any) -> Any:
    """CÂU đã nội suy từ lỗi CSDL trong chuỗi của ``exc``: chỉ phần lấy từ lỗi
    (mọi mảnh, KHÔNG ngưỡng độ dài) thành tóm tắt, rồi áp regex lớp phụ."""
    if not isinstance(text, str) or not text:
        return text
    nc = _ngu_canh_loi_csdl(exc)
    if nc is not None:
        text = nc.cau(text)
    return redact_text(text)


def mo_ta_loi(exc: Any) -> str:
    """Dùng THAY ``str(exc)`` khi ghi log: chuỗi có lỗi kiểm dữ liệu ⇒
    :func:`mo_ta_loi_kiem_du_lieu` (NK-422, không chữ lỗi); lỗi CSDL ⇒ tóm tắt;
    ngoại lệ BỌC lỗi CSDL ⇒ chữ của nó với phần lấy từ lỗi CSDL đã thay; khác ⇒
    che regex."""
    if not isinstance(exc, BaseException):
        return redact_text(str(exc))
    if la_loi_kiem_du_lieu(exc):
        return mo_ta_loi_kiem_du_lieu(exc)
    if _la_loi_csdl_don(exc):
        return tom_tat_loi_csdl(exc)
    return thay_loi_csdl_trong_chuoi(_chu_an(exc, str), exc)


#: Thuộc tính MÃ SỐ của ngoại lệ (chỉ nhận ``int``) — không bao giờ là chữ tự do.
_THUOC_TINH_MA_SO = ("smtp_code", "errno", "status_code", "code")


def loai_loi_an_toan(exc: Any) -> str:
    """CHỈ loại ngoại lệ + MÃ SỐ — KHÔNG BAO GIỜ đọc chữ (``str``, ``args``,
    ``smtp_error``, ``recipients`` keys). Dành cho cột / thông báo mà chữ lỗi có
    thể mang địa chỉ email (SMTP: ``SMTPRecipientsRefused`` in nguyên địa chỉ
    người nhận). ``SMTPRecipientsRefused`` ⇒ các mã SMTP của người nhận (không
    địa chỉ); lỗi CSDL ⇒ tóm tắt thuộc tính. Ví dụ
    ``SMTPRecipientsRefused[smtp_code=550]``, ``ConnectionRefusedError[errno=111]``."""
    if not isinstance(exc, BaseException):
        return type(exc).__name__
    if la_loi_csdl(exc):
        return tom_tat_loi_csdl(exc)
    ma: list = []
    for ten in _THUOC_TINH_MA_SO:
        v = getattr(exc, ten, None)
        if isinstance(v, int) and not isinstance(v, bool):
            ma.append("%s=%d" % (ten, v))
    nguoi_nhan = getattr(exc, "recipients", None)
    if isinstance(nguoi_nhan, Mapping):
        cac_ma = sorted({
            v[0] for v in nguoi_nhan.values()
            if isinstance(v, tuple) and v and isinstance(v[0], int) and not isinstance(v[0], bool)
        })
        if cac_ma:
            ma.append("smtp_code=" + ",".join(str(x) for x in cac_ma))
    return type(exc).__name__ + ("[" + " ".join(ma) + "]" if ma else "")


def chu_loi_an_toan(exc: Any) -> str:
    """Chữ của ngoại lệ để đưa RA NGOÀI log (thông báo cho người dùng, cột CSDL):
    lỗi CSDL ⇒ tóm tắt thuộc tính; ngoại lệ BỌC lỗi CSDL ⇒ phần lấy từ lỗi thành
    tóm tắt; ngoại lệ khác ⇒ GIỮ NGUYÊN (không regex — thông điệp nghiệp vụ cho
    người dùng không bị che nhầm)."""
    if not isinstance(exc, BaseException):
        return str(exc)
    if _la_loi_csdl_don(exc):
        return tom_tat_loi_csdl(exc)
    chu = _chu_an(exc, str)
    nc = _ngu_canh_loi_csdl(exc)
    return nc.cau(chu) if nc is not None else chu


def dinh_dang_traceback_an_toan(exc: BaseException) -> str:
    """Traceback như ``traceback.format_exception`` — giữ khung (tệp/dòng/hàm) và
    nối chuỗi cause/context — nhưng dòng thông điệp của lỗi CSDL thay bằng tóm
    tắt, của ngoại lệ khác thì đã thay phần nội suy từ lỗi CSDL + regex.

    NK-422: chuỗi (ĐẦY ĐỦ — kể cả ngữ cảnh bị ``from None`` giấu) có lỗi kiểm dữ
    liệu ⇒ mắt xích kiểm dữ liệu in :func:`_mo_ta_mat_xich_kiem_du_lieu`, mắt
    xích khác (trừ lỗi CSDL — tóm tắt) CHỈ in tên lớp + :data:`CHU_LOI_DA_BO`."""
    import traceback

    co_kdl = la_loi_kiem_du_lieu(exc)
    lop_kdl = _lop_loi_kiem_du_lieu() if co_kdl else ()
    chuoi: list = []  # (ngoại lệ, câu nối với ngoại lệ ĐỨNG SAU nó trong bản in)
    da_xet: set = set()
    e, noi = exc, None
    while isinstance(e, BaseException) and id(e) not in da_xet and len(chuoi) < _CHUOI_TOI_DA:
        da_xet.add(id(e))
        chuoi.append((e, noi))
        if e.__cause__ is not None:
            e, noi = e.__cause__, (
                "\nThe above exception was the direct cause of the following exception:\n\n")
        elif e.__context__ is not None and not e.__suppress_context__:
            e, noi = e.__context__, (
                "\nDuring handling of the above exception, another exception occurred:\n\n")
        else:
            e = None
    phan: list = []
    for i in range(len(chuoi) - 1, -1, -1):
        e, noi = chuoi[i]
        if e.__traceback__ is not None:
            phan.append("Traceback (most recent call last):\n")
            phan.extend(traceback.format_list(traceback.extract_tb(e.__traceback__)))
        lop = type(e)
        ten = lop.__qualname__ if lop.__module__ in ("builtins", "__main__") else (
            "%s.%s" % (lop.__module__, lop.__qualname__))
        if co_kdl and _la_loi_kiem_du_lieu_don(e, lop_kdl):
            mo_ta = _mo_ta_mat_xich_kiem_du_lieu(e)
            tien_to = lop.__name__ + ": "
            if mo_ta.startswith(tien_to):
                mo_ta = mo_ta[len(tien_to):]
            phan.append("%s: %s\n" % (ten, mo_ta))
        elif _la_loi_csdl_don(e):
            phan.append("%s: %s\n" % (ten, tom_tat_loi_csdl(e)))
        elif co_kdl:
            phan.append("%s: %s\n" % (ten, CHU_LOI_DA_BO))
        else:
            phan.append("%s: %s\n" % (ten, thay_loi_csdl_trong_chuoi(_chu_an(e, str), exc)))
        if noi:
            phan.append(noi)
    return "".join(phan).rstrip("\n")


def _lay_ngoai_le(ei: Any) -> Optional[BaseException]:
    """Ngoại lệ từ ``exc_info`` dạng ``True`` / ngoại lệ / bộ ba."""
    import sys

    if ei is True:
        return sys.exc_info()[1]
    if isinstance(ei, BaseException):
        return ei
    if isinstance(ei, tuple) and len(ei) == 3 and isinstance(ei[1], BaseException):
        return ei[1]
    return None


def _ngoai_le_dang_xu_ly() -> Optional[BaseException]:
    """Ngoại lệ ĐANG được xử lý (lời gọi log nằm trong ``except``) — để thay
    ``error=str(e)`` / ``f"…{e}"`` mà không cần sửa từng lời gọi. Ngữ cảnh thay
    chữ (:func:`_ngu_canh_log`) tự lọc: chỉ ngoại lệ là / bọc lỗi CSDL hoặc lỗi
    kiểm dữ liệu mới sinh bảng thay. K2a: handler 422 ghi log TRONG ``except``
    của Starlette ⇒ mọi request 422 có ngữ cảnh lỗi kiểm dữ liệu — ngữ cảnh ấy
    LƯỜI (:class:`_NguCanhLoiKiemDuLieu`): không dựng bảng khi chữ của bản ghi
    không qua cổng."""
    import sys

    return sys.exc_info()[1]


# ---------------------------------------------------------------------------
# CỬA RA 1 — structlog
# ---------------------------------------------------------------------------


#: Khoá RIÊNG mang ngoại lệ (lỗi CSDL / lỗi kiểm dữ liệu — :func:`la_loi_can_khung_an_toan`)
#: từ :func:`tom_tat_loi_csdl_event` sang :func:`redact_event_dict` (bị bỏ ở đó, không bao
#: giờ tới renderer). Tên khoá giữ như V6.
_KHOA_LOI_CSDL = "_qlts_loi_csdl"


class _GiuLoiCsdl:
    """Vỏ giữ ngoại lệ (lỗi CSDL / lỗi kiểm dữ liệu) trong event_dict — ``repr`` an
    toàn nếu vì lý do nào đó khoá riêng lọt tới renderer."""

    __slots__ = ("loi",)

    def __init__(self, loi: BaseException) -> None:
        self.loi = loi

    def __repr__(self) -> str:
        return "<loi-csdl>"


def tom_tat_loi_csdl_event(logger: Any, method_name: str, event_dict: dict) -> dict:
    """Processor structlog — PHẢI đứng TRƯỚC ``PositionalArgumentsFormatter`` và
    ``format_exc_info``:
    * ``exc_info`` là / bọc lỗi CSDL hoặc lỗi kiểm dữ liệu (NK-422 — luật PHẢI ở
      đây, TRƯỚC ``format_exc_info``: processor ấy dựng traceback thô thành chuỗi
      trước mọi handler) ⇒ tự dựng ``exception`` bằng
      :func:`dinh_dang_traceback_an_toan`, bỏ ``exc_info`` (``format_exc_info``
      không in traceback thô) và CẤT ngoại lệ cho :func:`redact_event_dict` (để
      ``error=str(e)`` đi kèm ``exc_info=e`` NGOÀI ``except`` cũng được thay);
    * đối số vị trí (``log.error("… %s", e)``) là ngoại lệ ⇒ :func:`mo_ta_loi`
      trước khi được nội suy vào câu."""
    try:
        exc = _lay_ngoai_le(event_dict.get("exc_info"))
        if exc is not None and la_loi_can_khung_an_toan(exc):
            event_dict.pop("exc_info", None)
            event_dict["exception"] = dinh_dang_traceback_an_toan(exc)
            event_dict[_KHOA_LOI_CSDL] = _GiuLoiCsdl(exc)
        doi_so = event_dict.get("positional_args")
        if isinstance(doi_so, tuple):
            event_dict["positional_args"] = tuple(
                mo_ta_loi(a) if isinstance(a, BaseException) else a for a in doi_so
            )
    except Exception:  # noqa: BLE001
        event_dict.pop("exc_info", None)
        event_dict.pop("positional_args", None)
        event_dict["exception"] = REDACTED
    return event_dict


#: Khoá do chính các processor thêm — không bao giờ mang chữ lấy từ lỗi CSDL.
_KHOA_CAU_TRUC = frozenset({"timestamp", "level", "logger"})
#: Khoá là CÂU (thông điệp, traceback, stack) — chỉ thay phần lấy từ lỗi CSDL.
_KHOA_CAU = frozenset({"event", "exception", "stack"})


def redact_event_dict(logger: Any, method_name: str, event_dict: dict) -> dict:
    """Processor structlog: khoá nhạy cảm ⇒ ``[REDACTED]``; mọi giá trị khác
    (gồm ``event``, ``error``, ``exception`` do ``format_exc_info`` sinh) ⇒
    :func:`redact_value`. PHẢI đứng SAU ``format_exc_info``. Có lỗi CSDL hoặc lỗi
    kiểm dữ liệu (NK-422) liên quan (đang xử lý trong ``except``, hoặc ``exc_info``
    đã được cất) thì: GIÁ TRỊ lấy từ lỗi (``error=str(e)``, ``ctx={"loi": [f"{e}"]}``)
    ⇒ CẢ giá trị thành mô tả an toàn; CÂU (``event``, ``exception``, ``stack``) ⇒
    chỉ phần lấy từ lỗi."""
    giu = event_dict.pop(_KHOA_LOI_CSDL, None)
    nc = _ngu_canh_log(getattr(giu, "loi", None), _ngoai_le_dang_xu_ly())
    for key in list(event_dict.keys()):
        try:
            v = event_dict[key]
            if is_sensitive_key(key):
                event_dict[key] = REDACTED_KEY
            elif nc is None or key in _KHOA_CAU_TRUC:
                event_dict[key] = redact_value(v)
            elif key in _KHOA_CAU and isinstance(v, str):
                event_dict[key] = redact_text(nc.cau(v))
            else:
                event_dict[key] = redact_value(v, _nc=nc)
        except Exception:  # noqa: BLE001
            event_dict[key] = REDACTED_KEY
    return event_dict


# ---------------------------------------------------------------------------
# CỬA RA 2 + 3 — logging thường + access log
# ---------------------------------------------------------------------------

_FORMATTER_MAC_DINH = logging.Formatter()


class RedactingFilter(logging.Filter):
    """``logging.Filter`` che bản ghi TRƯỚC khi handler định dạng nó.

    * Có ``args``: che từng ``args`` chuỗi của tuple (giữ nguyên dạng tuple để
      ``uvicorn.logging.AccessFormatter`` — vốn tách 5 phần tử — còn chạy), rồi
      dựng câu hoàn chỉnh và che câu ấy: ``args`` không phải chuỗi (ngoại lệ,
      đối tượng, dict-atom của gunicorn) mang PII qua ``str()``; nếu câu còn gì
      để che thì thay ``msg`` bằng câu đã che và bỏ ``args``. KHÔNG che riêng
      chuỗi định dạng ``msg`` khi có ``args`` — che lệch ``%s`` sẽ làm định dạng
      hỏng và ``logging`` in NGUYÊN ``args`` ra stderr khi báo lỗi.
    * Không ``args``: che ``msg`` (dòng structlog đã render đi lối này).
    * traceback: filter chạy TRƯỚC ``Formatter.format`` nên ``exc_text`` còn
      rỗng — dựng sẵn nó rồi che (formatter thấy ``exc_text`` có sẵn thì dùng).

    Không bao giờ chặn bản ghi (luôn trả ``True``) và không bao giờ ném.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            self._che(record)
        except Exception:  # noqa: BLE001 — log filter không được phép ném
            # Che HỎNG ⇒ không để bản ghi thô đi tiếp (fail-closed), vẫn giữ dòng.
            record.msg = "[log bị che toàn bộ: lỗi khi che — %s]" % type(record.msg).__name__
            record.args = None
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return True

    @staticmethod
    def _che(record: logging.LogRecord) -> None:
        # Lỗi CSDL / lỗi kiểm dữ liệu (NK-422) liên quan tới bản ghi: ngoại lệ gắn
        # kèm (exc_info) và ngoại lệ ĐANG xử lý (lời gọi log nằm trong ``except``) —
        # để thay phần chữ đã nội suy từ chúng (``f"…{e}"``, ``str(e)``, câu
        # ``%(exc)s`` của celery).
        nc = _ngu_canh_log(_lay_ngoai_le(record.exc_info), _ngoai_le_dang_xu_ly())

        def gia_tri(a: Any) -> Any:
            # ĐỐI SỐ lấy từ lỗi ⇒ CẢ đối số thành mô tả an toàn (V6 vòng 5, NK-422).
            if isinstance(a, str):
                if nc is not None:
                    tom = nc.gia_tri(a)
                    if tom is not None:
                        return tom
                return redact_text(a)
            if isinstance(a, BaseException):
                return mo_ta_loi(a)
            return a

        def che(t: Any) -> Any:
            # CÂU: chỉ phần lấy từ lỗi thành mô tả an toàn, chữ khác giữ nguyên.
            if nc is not None and isinstance(t, str):
                t = nc.cau(t)
            return redact_text(t)

        args = record.args
        if args:
            if isinstance(args, tuple):
                record.args = tuple(gia_tri(a) for a in args)
            elif isinstance(args, MutableMapping):
                for k in list(args.keys()):
                    args[k] = gia_tri(args[k])
            try:
                da_dung = record.getMessage()
            except Exception:  # noqa: BLE001 — định dạng hỏng: đừng để logging in args thô
                record.msg = che("%s %r" % (record.msg, record.args))
                record.args = None
            else:
                da_che = che(da_dung)
                if da_che != da_dung:
                    record.msg = da_che
                    record.args = None
        elif isinstance(record.msg, str):
            record.msg = che(record.msg)
        elif isinstance(record.msg, BaseException):
            record.msg = mo_ta_loi(record.msg)
        elif record.msg is not None:
            tho = str(record.msg)
            da_che = che(tho)
            if da_che != tho:
                record.msg = da_che
        if record.exc_info:
            exc = _lay_ngoai_le(record.exc_info)
            if exc is not None and la_loi_can_khung_an_toan(exc):
                # Lỗi CSDL / lỗi kiểm dữ liệu (NK-422 — gồm dòng "Exception in ASGI
                # application" của ``uvicorn.error``): traceback giữ khung, thông điệp
                # thay bằng mô tả an toàn. Dựng LẠI kể cả khi ``exc_text`` đã có (một
                # handler trước đó, không bộ che, có thể đã định dạng bản thô).
                record.exc_text = dinh_dang_traceback_an_toan(exc)
            elif not record.exc_text:
                record.exc_text = _FORMATTER_MAC_DINH.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_text(record.stack_info)


#: Logger mà gunicorn/uvicorn có thể gắn handler RIÊNG (``propagate=False``).
ACCESS_LOGGERS: tuple[str, ...] = (
    "uvicorn.access", "uvicorn.error", "gunicorn.access", "gunicorn.error",
)


def install_log_redaction() -> None:
    """Gắn :class:`RedactingFilter` ở MỨC LOGGER cho các access/error logger
    của app-server (idempotent). Gọi từ :func:`configure_logging` và từ
    ``gunicorn.conf.py::post_worker_init`` (SAU khi gunicorn dựng handler)."""
    for name in ACCESS_LOGGERS:
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in lg.filters):
            lg.addFilter(RedactingFilter())


def _gan_filter(handler: logging.Handler) -> logging.Handler:
    if not any(isinstance(f, RedactingFilter) for f in handler.filters):
        handler.addFilter(RedactingFilter())
    return handler


# ---------------------------------------------------------------------------
# CỬA RA 4 — tiến trình DÒNG LỆNH (Alembic CLI, script chạy một lần lúc deploy)
# ---------------------------------------------------------------------------
# V6 vòng 6 (F41): ``alembic upgrade head`` (one-off của deploy.sh và
# docker-entrypoint.sh) KHÔNG đi qua :func:`configure_logging` — ``alembic/env.py``
# cấu hình log bằng ``fileConfig(alembic.ini)`` (handler console ra stderr, KHÔNG
# bộ che), và ngoại lệ không bắt được Python in THÔ ra stderr (``DETAIL``,
# ``[SQL: …]``, ``[parameters: …]``, hàng lỗi) ⇒ log deploy ⇒ log Actions (kho
# PUBLIC) và ``docker logs``. Hai hàm dưới đây là cửa ra của các tiến trình ấy —
# dùng lại đúng bộ che của các cửa ra 1–3, KHÔNG phải bộ che thứ hai.


def gan_bo_che_moi_handler() -> int:
    """Gắn :class:`RedactingFilter` vào MỌI handler đang có — của logger gốc và
    của mọi logger có tên (``alembic``, ``sqlalchemy.*``…). Dành cho tiến trình
    TỰ cấu hình log mà không qua :func:`configure_logging` (Alembic:
    ``fileConfig(alembic.ini)``). Gọi SAU bước cấu hình ấy. Idempotent; trả số
    handler đã phủ."""
    cac_logger = [logging.getLogger()] + [
        lg for lg in list(logging.Logger.manager.loggerDict.values())
        if isinstance(lg, logging.Logger)
    ]
    so = 0
    for lg in cac_logger:
        for h in lg.handlers:
            _gan_filter(h)
            so += 1
    install_log_redaction()
    return so


def thoat_cli_an_toan(
    exc: BaseException,
    ten: str = "cli",
    tep: Any = None,
    bo_mo_ta: Optional[Callable[[BaseException], str]] = None,
) -> NoReturn:
    """Cửa ra của ngoại lệ KHÔNG BẮT ở một tiến trình dòng lệnh: thay traceback
    THÔ của Python bằng :func:`dinh_dang_traceback_an_toan` (giữ khung tệp/dòng/
    hàm và chuỗi cause/context; lỗi CSDL chỉ còn ``DBError[loại · SQLSTATE ·
    ràng buộc · bảng]``; ngoại lệ khác qua regex), ghi ra stderr, rồi THOÁT VỚI
    MÃ KHÁC 0 (``SystemExit(1)``; Ctrl-C ⇒ 130) — báo hỏng phải ra mã thoát.
    ``SystemExit`` mang mã số hoặc ``None`` được ném lại NGUYÊN VẸN.

    ``bo_mo_ta`` — RANH GIỚI chủ sở hữu (V6 vòng 7): hàm này giữ CƠ CHẾ của cửa
    ra (ghi stderr, mã thoát). NỘI DUNG mặc định là của bộ che này — đúng cho lỗi
    CSDL, KHÔNG đủ cho lỗi CẤU HÌNH: ``ValidationError`` của pydantic chèn
    ``input_value=<giá trị đặt sai>`` theo một khuôn không khoá nào trong regex
    nhận ra. Giai đoạn NẠP CẤU HÌNH của tiến trình dòng lệnh truyền
    ``bo_mo_ta=app.utils.redact.mo_ta_loi_an_toan`` — chủ sở hữu lỗi cấu hình
    (cũng là bộ mô tả của preflight Step 4b): chỉ vị trí + mã lỗi, không chữ lỗi.
    Khi có ``bo_mo_ta``: in KHUNG (tệp/dòng/hàm — mã nguồn, không giá trị) của
    ngoại lệ NGOÀI CÙNG rồi đúng MỘT dòng ``bo_mo_ta(exc)``; KHÔNG đi chuỗi
    cause/context (chữ của chúng không qua chủ sở hữu ấy)."""
    import sys

    if isinstance(exc, SystemExit) and (exc.code is None or isinstance(exc.code, int)):
        raise exc
    ra = tep if tep is not None else sys.stderr
    if bo_mo_ta is None:
        dau = "mô tả an toàn, lỗi CSDL chỉ còn tóm tắt thuộc tính"
    else:
        dau = "mô tả an toàn theo chủ sở hữu miền lỗi, không chữ lỗi"
    try:
        if bo_mo_ta is None:
            mo_ta = dinh_dang_traceback_an_toan(exc)
        else:
            import traceback

            khung = ""
            if exc.__traceback__ is not None:
                khung = "Traceback (most recent call last):\n" + "".join(
                    traceback.format_list(traceback.extract_tb(exc.__traceback__)))
            mo_ta = khung + str(bo_mo_ta(exc))
    except Exception:  # noqa: BLE001 — cửa ra cuối không được tự ném
        mo_ta = "%s (không dựng được mô tả an toàn)" % type(exc).__name__
    try:
        ra.write("%s: THẤT BẠI — ngoại lệ không bắt (%s):\n%s\n" % (ten, dau, mo_ta))
        ra.flush()
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(130 if isinstance(exc, KeyboardInterrupt) else 1)


# ---------------------------------------------------------------------------
# CẤU HÌNH CHUNG cho web + celery worker + celery beat
# ---------------------------------------------------------------------------

#: Logger ồn ào — hạ mức (chuyển nguyên từ ``main.py``).
_MUC_LOGGER: tuple[tuple[str, int], ...] = (
    ("sqlalchemy.engine", logging.WARNING),
    ("sqlalchemy.pool", logging.WARNING),
    ("uvicorn.access", logging.INFO),
    ("uvicorn.error", logging.INFO),
    ("socketio", logging.WARNING),
    ("engineio", logging.WARNING),
    ("user_agents", logging.INFO),
    ("passlib", logging.WARNING),
    ("bcrypt", logging.WARNING),
    ("multipart", logging.WARNING),
    ("python_multipart", logging.WARNING),
    ("casbin", logging.WARNING),
    # Z1 (05-12-2026) — TẦNG CHỦ SỞ HỮU của bất biến "URL mang bí mật không vào log":
    # httpx ghi ``HTTP Request: <PHƯƠNG THỨC> <URL đầy đủ> …`` ở INFO cho MỌI request
    # (đo production 05-12: backend có dòng này). URL của Zalo Bot mang chìa trong
    # đường dẫn ⇒ hạ mức. Quy tắc che ``_ZALO_BOT_URL_RE`` chỉ là lớp phòng thủ chiều sâu.
    # httpcore: log DEBUG theo từng pha kết nối. urllib3 (Sentry SDK dùng): DEBUG in
    # đường dẫn request — cùng khuôn, hạ luôn.
    ("httpx", logging.WARNING),
    ("httpcore", logging.WARNING),
    ("urllib3", logging.WARNING),
)


def structlog_processors(renderer: Any) -> list:
    """Chuỗi processor structlog dùng chung — bộ che đứng SAU ``format_exc_info``."""
    import structlog

    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        # V6 vòng 4–5: lỗi CSDL ⇒ traceback tóm tắt + cất ngoại lệ; đối số vị trí là
        # ngoại lệ ⇒ mô tả an toàn. TRƯỚC PositionalArgumentsFormatter và format_exc_info.
        tom_tat_loi_csdl_event,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_event_dict,  # V6: che SAU khi traceback đã thành chuỗi
        renderer,
    ]


def configure_logging(
    process: str,
    loglevel: Optional[Union[int, str]] = None,
    fmt: Optional[str] = None,
) -> logging.Handler:
    """Cấu hình log cho MỘT tiến trình: structlog + handler gốc + access log.

    ``process`` chỉ để ghi nhận (``"web"``, ``"celery"``). ``fmt`` (tuỳ chọn)
    là khuôn ``logging.Formatter`` của handler gốc — celery truyền khuôn của nó
    để dòng log Celery còn giờ/mức; web để ``None`` như trước.
    Trả về handler gốc (để test chỉ được luồng ra mà không đụng gì khác).
    """
    import structlog
    import ujson

    from app.config import settings

    renderer = (
        structlog.dev.ConsoleRenderer()
        if settings.APP_ENV == "development"
        else structlog.processors.JSONRenderer(serializer=ujson.dumps)
    )
    structlog.configure(
        processors=structlog_processors(renderer),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    muc = loglevel if loglevel is not None else settings.LOG_LEVEL.upper()
    handler = logging.StreamHandler()
    if fmt:
        handler.setFormatter(logging.Formatter(fmt))
    _gan_filter(handler)
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(muc)

    # L2: ghi tệp có xoay vòng khi đặt LOG_FILE — cũng phải qua bộ che.
    if settings.LOG_FILE:
        from logging.handlers import RotatingFileHandler

        file_handler = RotatingFileHandler(
            settings.LOG_FILE,
            maxBytes=settings.LOG_FILE_MAX_BYTES,
            backupCount=settings.LOG_FILE_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setLevel(muc)
        if fmt:
            file_handler.setFormatter(logging.Formatter(fmt))
        root.addHandler(_gan_filter(file_handler))
        print(
            f"INFO [log_redaction.py]: ✅ File logging enabled ({process}): "
            f"{settings.LOG_FILE} (max={settings.LOG_FILE_MAX_BYTES // 1024 // 1024}MB, "
            f"backups={settings.LOG_FILE_BACKUP_COUNT})"
        )

    for ten, muc_rieng in _MUC_LOGGER:
        logging.getLogger(ten).setLevel(muc_rieng)

    # uvicorn dựng handler riêng cho hai logger này — trỏ chúng về handler gốc.
    for ten in ("uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(ten)
        lg.handlers.clear()
        lg.addHandler(handler)

    install_log_redaction()
    return handler
