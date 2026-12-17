# E2E: đóng gói và ÁP cấu hình Nginx

Cổng **tự động** của việc này là `Backend_FastAPI/tests/unit/test_nginx_template_packaging.py`
(chạy trong CI, lát Tier 5). Thư mục này là phần **E2E chạy tay** — nó dựng nginx thật từ
`docker-compose.yml` production và chứng minh bằng request thật.

## Vì sao tồn tại

**Vòng một (12-08-2026)**: một clean checkout chỉ có `nginx/conf.d/default.conf.template`,
trong khi `nginx/nginx.conf` chỉ `include /etc/nginx/conf.d/*.conf` và entrypoint chính thức
của nginx **chỉ** render template ở `/etc/nginx/templates/`. Template không bao giờ được
render ⇒ nginx chạy **không có server block nào**. Production sống sót nhờ một
`default.conf` đã render nằm ngoài git (`.gitignore` loại nó).

**Vòng hai**: bản vá đầu chuyển template sang `nginx/templates/` rồi bind-mount thư mục đó
bằng **cú pháp ngắn**. Bind-mount một thư mục **không tồn tại** theo cú pháp ấy (vốn hàm ý
`create_host_path: true`) thì thư mục bị **tạo rỗng** và `up` vẫn exit 0. Nay cấu hình được
**COPY vào image** (`nginx/Dockerfile`).

> ⚠️ **Đính chính 21-09-2026.** Bản trước viết `create_host_path: false` "chỉ ngăn Compose
> tạo chứ không ngăn daemon". SAI trên đường dẫn Linux đã đo: rc≠0 và Docker trả lỗi
> `bind source path does not exist`. Bảng đo + hai giới hạn: `CLAUDE.md` → "Nginx & Deploy".

Triệu chứng đánh lừa của cả hai vòng: `nginx -t` báo *syntax is ok*, container `Up`, Docker
publish 80/443 — nhưng từ ngoài là `ECONNREFUSED`.

## Chuẩn bị fixture (không commit — sinh tại chỗ)

```bash
cd <repo>
D=nginx-test.local
D_DIR=tests-e2e/nginx-packaging
mkdir -p $D_DIR/nginx-test-certs/live/$D
docker run --rm -v "$PWD/$D_DIR/nginx-test-certs/live/$D:/c" alpine/openssl \
  req -x509 -nodes -newkey rsa:2048 -days 30 \
  -keyout /c/privkey.pem -out /c/fullchain.pem \
  -subj "/CN=$D" -addext "subjectAltName=DNS:$D,DNS:www.$D"
cp $D_DIR/nginx-test-certs/live/$D/fullchain.pem $D_DIR/nginx-test-certs/live/$D/chain.pem

cat > $D_DIR/nginx-test.env <<EOF
QLTS_ENV_FILE=$D_DIR/nginx-test.env
POSTGRES_USER=ngxtest
POSTGRES_PASSWORD=$(openssl rand -hex 16)
POSTGRES_DB=ngxtest
DOMAIN=$D
NGINX_ADMISSION_FROZEN=false
ADMISSION_FROZEN=false
SOCKET_PROXY_KEY=$(openssl rand -hex 32)
NEXT_PUBLIC_API_URL=http://localhost:8000
SECRET_KEY=ngxtest-khong-phai-secret-0000000000
JWT_SECRET_KEY=ngxtest-khong-phai-secret-1111111111
MAIL_USERNAME=ngx
MAIL_PASSWORD=ngx
MAIL_FROM=ngx@example.invalid
MAIL_SERVER=localhost
TEST_BACKEND_IMAGE=<image backend đã build>
TEST_FRONTEND_IMAGE=<image frontend đã build>
EOF

# Ca 4 dựng từ CHÍNH template production, để nó không trôi lệch khỏi bản thật:
mkdir -p $D_DIR/khong-co-https
awk '/# --- HTTPS: Main server ---/{exit} {print}' \
  nginx/templates/default.conf.template > $D_DIR/khong-co-https/default.conf.template
```

> 🔒 **KHÔNG chép fixture đè `.env.production`.** Dòng `QLTS_ENV_FILE=` ở đầu tệp env là thứ
> làm việc đó không còn cần thiết: `docker-compose.yml` khai
> `env_file: - ${QLTS_ENV_FILE:-.env.production}`, nên đổi tệp env là đủ.
> Bản README trước hướng dẫn `cp nginx-test.env .env.production` — `.env.production` bị
> `.gitignore` loại, chứa `POSTGRES_PASSWORD` / `SECRET_KEY` / `JWT_SECRET_KEY`, và **không có
> bước sao lưu hay khôi phục nào**. Chạy nhầm trên `/opt/qlts` là mất sạch, và `deploy.sh`
> sau đó từ chối chạy vì tệp toàn giá trị giả.

## Chạy

```bash
export QLTS_ENV_FILE=tests-e2e/nginx-packaging/nginx-test.env
DC="docker compose -f docker-compose.yml \
  -f tests-e2e/nginx-packaging/docker-compose.nginx-test.yml \
  --profile production --env-file tests-e2e/nginx-packaging/nginx-test.env -p qltsngx"

$DC build nginx
$DC up -d postgres redis && $DC up -d backend frontend && $DC up -d nginx
docker inspect -f '{{.State.Health.Status}}' qltsngx-nginx-1   # phải healthy
```

Kiểm rằng `certbot` **không** hề nằm trong stack (bẫy gộp `profiles`):

```bash
$DC config --services | grep -c certbot     # phải là 0
```

### Tám phép kiểm (sáu chức năng + đầu dò token + đầu dò query N17.04)

Chạy bằng đúng script mà deploy dùng — không có phiên bản chép tay thứ hai:

```bash
NGINX_PROBE_STRICT_TLS=0 bash scripts/nginx-verify.sh qltsngx-nginx-1 nginx-test.local
```

Nó đo từ một container khác trên cùng mạng, bằng `curl --resolve` (SNI thật):

| # | Đo gì | Mong đợi |
|---|---|---|
| 1 | `GET /health` qua TLS | 200 — TLS + SNI + khối HTTPS + **proxy tới backend** |
| 2 | `GET /login` | 200 — **proxy tới frontend** |
| 3 | `GET /api/payments/1` | 401 — proxy backend, backend còn cưỡng chế xác thực |
| 4 | SNI lạ | không có phản hồi HTTP (`000`) — catch-all từ chối bắt tay |
| 5 | `GET /` cổng 80 | 301 |
| 6 | `/.well-known/acme-challenge/…` | 404 (từ webroot) — **không** phải 301 |
| 7 | đầu dò token (V6): BA request ĐỘC LẬP mang token GIẢ — ở đường dẫn, ở query, ở Referer — rồi đọc `docker logs` của chính container | `docker logs` thoát 0 (nguồn lỗi ⇒ ĐỎ dù có đầu ra); MỖI đầu dò có dòng access log riêng, mang `<redacted>`, KHÔNG chứa token giả của nó — bắt cả `access_log off` (mất dòng) lẫn khuôn log ghi `$request` thô (lộ) |
| 8 | đầu dò query thường (N17.04): MỘT request `GET /api/leads?search=<giả S>`, Referer `https://$DOMAIN/leads?q=<giả T>` — tên tham số KHÔNG chứa `token`, đường dẫn KHÔNG thuộc tiền tố token | có dòng access log; KHÔNG chứa giá trị giả nào; request mang `/api/leads?<redacted> HTTP/`, Referer mang `://$DOMAIN/leads?<redacted>` — bắt cấu hình CHỈ che token (trước N17.04), vốn qua cả ba đầu dò token |

> `NGINX_PROBE_STRICT_TLS=0` chỉ vì chứng thư ở đây tự ký. Trên prod để mặc định (`1`) thì
> có thêm một phép kiểm chuỗi chứng thư khớp `$DOMAIN`.

> ⚠️ Vì sao **không** dùng `curl --header "Host: …" https://127.0.0.1/…`: đặt Host mà nối tới
> `127.0.0.1` thì **SNI vẫn là `127.0.0.1`**, server block 443 có tên sẽ không được chọn, và
> catch-all `ssl_reject_handshake` trả lời. Đó đúng là phép đo sai đã làm cả kíp trực tin
> site còn sống hôm 12-08-2026.

## Bốn ca hồi quy

Cả bốn đều chạy trên **`nginx-candidate`** — container mà `scripts/nginx-apply.sh` dựng để
thử trước khi thay bản đang phục vụ. Nên mỗi ca vừa chứng minh guard bắt được, vừa chứng minh
container đang phục vụ **không hề bị đụng tới**.

Mỗi ca chạy qua **chính `scripts/nginx-apply.sh`** — đúng đoạn mã mà deploy chạy. Không có
vòng lặp `up -d` chép tay ở đây: một bản chép chỉ chứng minh giả định của người viết tài
liệu, mà đó đúng là lớp sai cả PR này ra đời để đóng. (`nginx-apply.sh` đã mang sẵn
`--no-deps` cho lệnh dựng candidate; thiếu nó thì tập `up` là {postgres, redis, backend,
frontend, nginx-candidate} và `--force-recreate` đụng tất — `backend` chạy lại
`alembic upgrade head` + nạp Casbin, và nếu nó không kịp `service_healthy` thì lệnh `up`
**bỏ dở trước khi chạm tới candidate**: container của ca TRƯỚC còn đứng nguyên, và người
chạy đọc trạng thái của nó rồi đánh dấu ca này PASS dù nó chưa hề chạy.)

```bash
for CA in kn1-thu-muc-template-rong kn2-bo-domain kn3-config-rong kn4-mat-khoi-https; do
  echo "=== $CA ==="
  TRUOC=$(docker inspect -f '{{.Id}}' qltsngx-nginx-1)

  QLTS_COMPOSE_ENV_FILE=tests-e2e/nginx-packaging/nginx-test.env \
  QLTS_COMPOSE_EXTRA="-f tests-e2e/nginx-packaging/docker-compose.nginx-test.yml \
                      -f tests-e2e/nginx-packaging/$CA.yml -p qltsngx" \
  NGINX_PROBE_STRICT_TLS=0 \
    bash scripts/nginx-apply.sh nginx-test.local > /tmp/$CA.log 2>&1
  echo "  cổng deploy: rc=$?  (phải KHÁC 0)"
  grep -m1 -E 'đã DỪNG|unhealthy' /tmp/$CA.log
  grep -m1 'TỪ CHỐI KHỞI ĐỘNG' /tmp/$CA.log || true

  SAU=$(docker inspect -f '{{.Id}}' qltsngx-nginx-1)
  [ "$TRUOC" = "$SAU" ] && echo "  ✓ container đang phục vụ: id KHÔNG đổi" \
                        || echo "  ✗ container đang phục vụ BỊ THAY"
  NGINX_PROBE_STRICT_TLS=0 bash scripts/nginx-verify.sh qltsngx-nginx-1 nginx-test.local \
    >/dev/null 2>&1 && echo "  ✓ last-good vẫn phục vụ" || echo "  ✗ last-good đã chết"
done
```

Kỳ vọng — **hai nhóm khác nhau, và sự khác nhau ấy là điều phải kiểm**:

| Ca | Trạng thái candidate | Vì sao |
|---|---|---|
| kn1 thư mục template rỗng | `exited (1)` + `TỪ CHỐI KHỞI ĐỘNG: thiếu …` | guard chặn TRƯỚC khi nginx chạy |
| kn2 DOMAIN rỗng | `exited (1)` + `TỪ CHỐI KHỞI ĐỘNG: biến DOMAIN rỗng` | như trên |
| kn3 config rỗng | `running` + `unhealthy` | cú pháp hợp lệ, nginx lên được, nhưng không phục vụ |
| kn4 mất khối HTTPS | `running` + `unhealthy` | chỉ healthcheck **trên HTTPS với SNI thật** mới thấy |

Mọi ca: container đang phục vụ **còn nguyên** và **vẫn phục vụ**.

> Đọc `docker inspect … | grep unhealthy` cho cả bốn ca là chưa đủ để tin: một ca không hề
> chạy vẫn có thể báo lại trạng thái `unhealthy` của ca trước. Vì thế mỗi ca đối chiếu
> **container ID** và **dòng log riêng** của nó.

## Cần gạt đóng băng tuyển sinh (RUNBOOK §6.1b)

Diễn tập được ở đây mà không đụng prod. Cặp 200 ↔ 503 mới là bằng chứng; `nginx -t` xanh và
`nginx -s reload` exit 0 thì **không**.

```bash
E=tests-e2e/nginx-packaging/nginx-test.env
IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' qltsngx-nginx-1)
goi() { docker run --rm --network qltsngx_default --entrypoint sh "$(sed -n 's/^FROM //p' nginx/Dockerfile)" -c \
  "curl -sk -o /dev/null -w '%{http_code}' -X $1 --resolve 'nginx-test.local:443:$IP' \
   'https://nginx-test.local$2'"; }

# --- đối chứng: ba lệnh mà runbook CŨ bảo dùng ---
# `CO-Y-LENH-CHET` là van thoát của guard
# `test_tai_lieu_van_hanh_khong_con_lenh_da_chet`: ở đây ta CỐ TÌNH chạy lệnh đã
# chết để chứng minh nó không làm gì. Mọi chỗ khác mà gõ lại chúng là CI đỏ.
sed -i 's/^NGINX_ADMISSION_FROZEN=.*/NGINX_ADMISSION_FROZEN=true/' $E
docker exec qltsngx-nginx-1 nginx -t                        # exit 0 — "syntax is ok"
docker exec qltsngx-nginx-1 nginx -s reload   # CO-Y-LENH-CHET  exit 0
$DC restart nginx                             # CO-Y-LENH-CHET  exit 0
goi POST /api/admissions/                    # vẫn 200 ⇒ CẦN GẠT CÂM

# --- quy trình đúng: HAI tầng, cả hai đều phải được DỰNG LẠI ---
# Tầng backend: `env_file` chỉ được đọc lúc container được TẠO, nên `restart`
# giữ nguyên ADMISSION_FROZEN cũ. Đã đo hai chiều trên stack này.
# ⚠️ Fixture do chính README này sinh ra KHÔNG có dòng `ADMISSION_FROZEN=` — nó
# chỉ có `NGINX_ADMISSION_FROZEN=`. Biểu thức neo `^ADMISSION_FROZEN=` vì thế
# khớp 0 HÀNG, `sed` trả rc=0 và KHÔNG báo gì. Backend khởi động lại với biến
# KHÔNG đặt ⇒ `settings.ADMISSION_FROZEN` giữ default=False ⇒ middleware không
# chặn gì. Mà phép kiểm 503 bên dưới VẪN XANH, vì tầng **nginx** đã trả 503.
# Tài liệu tuyên bố 'HAI tầng' trong khi chỉ chứng minh được MỘT.
sed -i 's/^ADMISSION_FROZEN=.*/ADMISSION_FROZEN=true/' $E
# HẬU KIỂM NGAY TẠI CHỖ — `sed` khớp 0 hàng vẫn rc=0 (CLAUDE.md §8):
grep -c '^ADMISSION_FROZEN=true$' $E        # phải = 1
grep -c '^NGINX_ADMISSION_FROZEN=true$' $E  # phải = 1
$DC up -d --no-deps --wait backend

# Tầng nginx:
QLTS_COMPOSE_ENV_FILE=$E \
QLTS_COMPOSE_EXTRA="-f tests-e2e/nginx-packaging/docker-compose.nginx-test.yml -p qltsngx" \
NGINX_PROBE_STRICT_TLS=0 bash scripts/nginx-apply.sh nginx-test.local

goi POST /api/admissions/        # 503
goi GET  /api/admissions/        # KHÁC 503 — đọc vẫn mở
goi POST /api/payments/1         # KHÁC 503 — ngoài phạm vi
goi POST /api/admissionsfoo      # KHÁC 503 — lookalike không bị dính
```

Mở băng: đặt lại `false`, chạy lại `nginx-apply.sh`, và `POST /api/admissions/` phải **thôi**
trả 503.

## Bootstrap SSL (`scripts/setup-ssl.sh`)

```bash
# Cổng 80 đang bị nginx giữ ⇒ bootstrap PHẢI hỏng. Đây là tiền đề mà bản trước
# không ghi ở đâu cả, và người vận hành gặp "port is already allocated" giữa
# lúc đang cấp chứng thư.
$DC --profile bootstrap up -d --no-deps nginx-bootstrap
#   rc=1 — "Bind for 127.0.0.1:18080 failed: port is already allocated"

# Step 1 của setup-ssl.sh làm đúng việc này, CÓ CHỦ ĐÍCH:
$DC stop nginx

# ⚠️ `--force-recreate` KHÔNG phải tuỳ chọn trang trí. Lần `up` hỏng ở trên ĐÃ TẠO
# container `qltsngx-nginx-bootstrap-1`; nó chết ở bước gắn cổng nên **không được
# gắn vào mạng nào**. `up` lần hai KHÔNG tạo mới mà chỉ KHỞI ĐỘNG LẠI đúng cái xác
# ấy: rc=0, `State.Status=running`, `HostConfig.PortBindings` vẫn CÓ khai 18080 —
# mà `NetworkSettings.Networks` RỖNG, `docker port` không in gì, và ACME trả `000`.
# Đúng một ca "lệnh trả 0 mà việc không xảy ra": đọc rc=0 + `running` rồi kết luận
# bootstrap đã lên là SAI. Đo 24-09-2026 trên stack E2E `qltsngx` — Docker Desktop /
# Windows, KHÔNG phải VPS. Thứ đo được là hành vi của Compose khi container đã tồn tại
# sẵn từ lần `up` hỏng; đó là lớp CLI/daemon nên nhiều khả năng giống nhau trên VPS
# Linux, NHƯNG chưa xác minh ở đó. Vì vậy ba phép hậu kiểm dưới đây vẫn bắt buộc khi
# chạy thật trên VPS — đừng bỏ vì "ở máy đã đo rồi".
$DC --profile bootstrap up -d --no-deps --force-recreate --wait nginx-bootstrap   # rc=0

# BA phép hậu kiểm — chạy HẾT rồi mới được kết luận PASS, vì rc=0 không chứng minh gì:
B=qltsngx-nginx-bootstrap-1

# 1) Gắn mạng — thứ mà xác container thiếu, và là thứ `running` không nói ra:
docker inspect -f '{{range $n,$c := .NetworkSettings.Networks}}{{$n}}(ip={{$c.IPAddress}}){{end}}' $B
#   → qltsngx_default(ip=<khác rỗng>)    ·   in ra RỖNG = xác của lần hỏng, làm lại
#     Hợp đồng chỉ gồm HAI vế: tên mạng đúng `qltsngx_default`, và ip KHÁC rỗng.
#     Docker cấp IP lại theo từng lần dựng mạng — đừng ghim con số, đừng "sửa cho khớp".

# 2) Cổng đã publish THẬT — hỏi daemon, không hỏi `PortBindings` (nó khai cả khi chưa gắn):
docker port $B
#   → 80/tcp -> 127.0.0.1:18080          ·   không in gì = chưa publish, làm lại

# 3) Phản hồi ACME — đường mà Let's Encrypt thật sẽ đi:
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/.well-known/acme-challenge/x
#   → 404 (từ webroot)                   ·   `000` = không ai nghe ⇒ cấp chứng thư sẽ trượt
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/
#   → 503 của CHÍNH bootstrap            ·   502 = đang chạm cấu hình có `upstream`, nhầm container
```

Bootstrap phải lên được **khi backend/frontend chưa hề chạy** — đó là cảnh một VPS mới. Thử
lại sau `$DC stop backend frontend postgres redis`: nó vẫn `healthy`, vì nó dùng
`nginx-bootstrap.conf` không khai `upstream` nào.

## V6 — access log che token nhưng VẪN ghi dòng (`kiem-log-che-token.sh`)

Không cần ảnh backend/frontend: script dựng image từ `nginx/Dockerfile`, chạy template thật
với chứng thư tự ký, trỏ `backend`/`frontend` về server stub trong cùng container, gửi request
thật qua TLS + SNI thật, rồi đọc `docker logs`.

```bash
bash tests-e2e/nginx-packaging/kiem-log-che-token.sh          # KET-LUAN=DAT, rc=0
NGINX_DIR=<bản sao nginx/ đã đột biến> bash …/kiem-log-che-token.sh   # chạy đột biến
```

| Mã | Đo gì |
|---|---|
| T1 | 0 dòng access log chứa token giả |
| T2 | MỖI đầu dò (mã riêng trong User-Agent) vẫn để lại dòng có `<redacted>` — trang + API confirm/magic-link, Referer, `?token=`, cổng 80, và các ca NHIỀU token trong một giá trị (F31: `/confirm/A?token=B`, `?token=A&refresh_token=B`, ở cả request lẫn Referer), `%2Fconfirm%2F`, `Access-Token=` — bắt đột biến `access_log off` |
| T3 | dòng đối chứng `/login` có mặt |
| T4 | dòng 301 của cổng 80 có mặt |
| R1/R2 | trang + API token trả `Referrer-Policy: no-referrer` |
| R3 | trang thường vẫn `strict-origin-when-cross-origin` |
| R4 | `/reset-password?token=…` trả `no-referrer` |
| V1 | chính `scripts/nginx-verify.sh` (cổng deploy) ĐẠT, kể cả đầu dò token và đầu dò query N17.04 |
| E0 | mỗi request lỗi giả (9 URL token + 2 đối chứng) truyền tải xong (curl rc 0) VÀ nhận đúng HTTP 502 — khẳng định cả `/lp/` `/r/` SMS landing, nơi `access_log off` không để lại dòng nào; `docker logs` phải rc 0 (nguồn hỏng ⇒ HẠ TẦNG, không kết luận "0 dòng") |
| E1 | N17.10 B: 0 dòng `error_log` chứa token giả — stub trả `444` cho request có `GIAN17LOI` ⇒ 502 THẬT ở 9 dạng URL token (trang confirm/magic-link/reset-password, `/lp/`, `/r/`, SMS landing, API confirm/magic-link, `/Confirm/` hoa) + `limit_req` từ chối ở trang token |
| E2 | đối chứng: 502 ở location thường (`/dashboard/`, `/api/`) VẪN ghi `error_log` — bắt đột biến tắt toàn cục, và bắt ca stub không gây lỗi (E1 xanh vô nghĩa) |
| E3 | access log VẪN ghi 502 (đã che) cho URL token lỗi — trừ `/lp/` `/r/` SMS landing vốn `access_log off` |
| E4 | `limit_req` THẬT SỰ từ chối: 503 ở trang token + dòng `limiting requests` ở location thường |

> ⚠️ N17.10 B chặn `error_log` ở MỌI location phục vụ URL token (`error_log /dev/null;`) — kể cả
> location tuyển sinh (dùng chung với hai API token; tách ra thì phải chép cổng đóng băng). Còn mở:
> tham số query chứa `token` gửi tới location KHÁC (không route nào phát URL như vậy — rà 24-10),
> lỗi xảy ra TRƯỚC khi chọn location, `%252F`. Mức `crit` (đột biến M8) không phân biệt được ở E2E vì
> 502/`limit_req` là mức `error` — guard tĩnh `test_che_log_token_nginx.py` khoá dạng `/dev/null`.

## Dọn

```bash
$DC --profile candidate --profile bootstrap down -v --remove-orphans
rm -rf tests-e2e/nginx-packaging/{nginx-test-certs,khong-co-https,nginx-test.env}
```

## Đo địa chỉ kết nối tức thời (P-X)

**Mục đích.** Bộ giới hạn kết nối Socket.IO (`check_rate_limit` trong
`Backend_FastAPI/app/socket_manager.py`) đếm theo `REMOTE_ADDR`. Phép đo này trả lời
đúng một câu: khoá đếm `socket_rate_limit:<địa chỉ>` mang địa chỉ **cố định**
`127.0.0.1`, hay địa chỉ **client tự chọn** qua header `X-Forwarded-For`. Đo trên
ngăn thử cô lập (`qltsngx-<run id>`) của runner GitHub, từ mã đã ghim — không chạm
production, không chạy Docker trên máy dev.

**Kích chạy.** Chỉ bằng cách đẩy một nhánh khớp `ci/do-dia-chi-socket-*` (workflow
`.github/workflows/do-dia-chi-socket.yml`; không có `workflow_dispatch`). Nhánh phải
là `PIN_BACKEND` trong workflow cộng commit KHÔNG chạm tệp nào ngoài ba tệp đo
(workflow, script đo, README này) — chạm một, hai hay cả ba đều được (P-X1 chạm cả ba;
P-X2…P-X5 chỉ chạm workflow); thừa tệp nào ngoài ba tệp ấy thì bước đầu báo đỏ. Cổng
chỉ buộc "không thừa", không buộc "đủ ba":

```bash
git push origin ci/do-dia-chi-socket-px1
```

**Chọn ca (gói S-SD + S-IP).** Ca chọn bằng ĐÚNG BA dòng trong khối `env:` đầu
workflow: `PX_CASE`, `PIN_BACKEND`, `PIN_NGINX` (SHA đủ 40 ký tự). "Mới" = đầu nhánh
mã gói; "cũ" = `e7111d77…` (trước gói). Bước đầu đo dấu mã mới / cũ của từng SHA ghim
và đòi khớp ca — ghim sai ca thì đỏ ngay, không ra một kết quả vô nghĩa.

| `PX_CASE` | `PIN_BACKEND` | `PIN_NGINX` | Đo gì | Đạt |
|---|---|---|---|---|
| `px1` | cũ | cũ (bằng `PIN_BACKEND`) | bộ đếm của mã trước gói | `ket_luan=co_dinh` hoặc `client_chon` |
| `px2` | mới | mới (bằng `PIN_BACKEND`) | ba lượt từ runner + MỘT lượt từ container trong mạng ngăn: hai khoá theo địa chỉ nginx đo (đếm `1,3`), không khoá cố định / giả / chung | `ket_luan=dat` |
| `px3` | mới | cũ | nginx cũ không gửi khoá ⇒ mọi lượt vào bộ đếm chung `untrusted-proxy` (đếm 3) | `ket_luan=dat` |
| `px4` | mới | mới (bằng `PIN_BACKEND`) | backend khoá K1, nginx khoá K2 ≠ K1; client tự gửi K1 + `X-Real-IP` giả ⇒ bộ đếm chung, không khoá `203.0.113.77` | `ket_luan=dat` |
| `px5` | mới | mới (bằng `PIN_BACKEND`) | nginx dựng lại với khoá rỗng rồi khoá ngắn ⇒ thoát 1, log nêu tên biến, giá trị khoá xuất hiện 0 lần trong log | `ket_luan=dat` |

Khoá nginx–máy chủ THỬ do script đo sinh tại chỗ (chế độ `env-key`, ngay sau bước
ghi tệp env) — không commit, không in, kể cả độ dài. Ở `px4` script tạo thêm tệp env
riêng cho backend (`nginx-test-be.env`, chỉ khác đúng dòng khoá) và workflow trỏ
`QLTS_ENV_FILE` vào đó; tệp `--env-file` (nội suy compose ⇒ khoá của nginx) giữ K2.

**Đọc kết quả.** Mở log bước "Đo theo ca" (hoặc tóm tắt của run) và đọc đúng MỘT dòng
`ket_luan=` (bảng dưới là của `px1`; các ca khác đạt khi `ket_luan=dat`):

| Dòng trong log | Ý nghĩa | Mã thoát |
|---|---|---|
| `ket_luan=co_dinh` | hợp lệ: mọi client chung khoá `127.0.0.1` (đếm 3, khoá `198.51.100.7` và `203.0.113.77` vắng) | 0 |
| `ket_luan=client_chon` | hợp lệ: khoá `198.51.100.7` xuất hiện — client tự chọn được khoá đếm | 0 |
| `ket_luan=khong_khop` | số đo hợp lệ nhưng không khớp cột nào của bảng kỳ vọng — đọc các dòng số, đừng đoán | 4 |
| `ly_do=…` (không có `ket_luan`) | phép đo KHÔNG HỢP LỆ (`khong_co_khoa_gioi_han` rc 3; `bat_tay_hong`, `ngan_khong_dat_nginx_verify`, `redis_loi`… rc 2) | 2 hoặc 3 |

Trong cùng job (trừ `px5`), bước "Đối chứng âm" dựng lại backend với
`APP_ENV=development` (bộ giới hạn bị bỏ qua) và đòi phép đo bị từ chối với
`ly_do=khong_co_khoa_gioi_han`; nếu nó lại ra rc 0 thì job ĐỎ — phép kiểm hợp lệ không
canh được gì.

**Giới hạn.** Kho PUBLIC: log chỉ có số, 0/1, mã lý do, ID ảnh và trạng thái
container. Script không in tệp env, không đổ log container, không in địa chỉ mạng
Docker; địa chỉ giả chỉ lấy từ dải RFC 5737. Script có hai lớp chặn (cờ
`CHO_PHEP_DO_DIA_CHI_SOCKET=1` và project Compose `qltsngx*`) vì nó xoá khoá
`socket_rate_limit:*` trong Redis của ngăn đích.
