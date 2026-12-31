# Production Deploy Guide — QLTS

**Last updated**: 2026-04-05
**VPS**: `qlts.tnpc.edu.vn` (root@)
**Repo on server**: `/opt/qlts`
**Branch**: `main`

---

## Prerequisites

- SSH key: `~/.ssh/id_ed25519_qlts`
- GitHub repo: `favouritekid/QLTS`
- Production env: `.env.production` (on server, NOT in repo)

---

## Checklist (copy-paste for each deploy)

```
[ ] 1. Local: code reviewed, tests pass, branch merged to main
[ ] 2. SSH vào VPS
[ ] 3. Backup DB
[ ] 4. Prune Docker cache (nếu disk > 70%)
[ ] 5. Pull code
[ ] 6. Build + Deploy  (có tạo lại celery-worker ⇒ đọc mục 6b TRƯỚC khi dừng nó)
[ ] 7. Verify healthy
[ ] 8. Verify migration/sync
[ ] 9. Seed (nếu có template mới) — dry-run trước
[ ] 10. Smoke test
```

---

## Step-by-step

### 1. Local: Merge to main

```bash
# Push feature branch
git push -u origin feature/your-branch

# Create PR + Merge (via GitHub UI hoặc CLI)
gh pr create --base main --head feature/your-branch --title "..."
gh pr merge <PR_NUMBER> --merge
```

### 2. SSH vào VPS

```bash
ssh -i ~/.ssh/id_ed25519_qlts root@qlts.tnpc.edu.vn
cd /opt/qlts
```

### 3. Backup DB (BẮT BUỘC trước mọi deploy)

```bash
docker exec qlts-postgres-1 pg_dump -U qlts qlts_production | gzip > /root/backup_$(date +%Y%m%d_%H%M%S).sql.gz

# Verify
ls -lh /root/backup_*.sql.gz | tail -1
```

### 4. Prune Docker cache

```bash
# Kiểm tra disk
df -h /

# Nếu > 60%, prune:
docker builder prune -f
docker image prune -a -f --filter "until=72h"

# Verify
df -h /
```

### 5. Pull code

```bash
git fetch --all
git checkout main
git pull origin main

# Verify HEAD đúng
git log --oneline -3
```

### 6. Build + Deploy

⭐ **Mọi lần ĐỔI ẢNH đi qua `scripts/deploy.sh`** (lượt L1b, owner Q1 06-12) — đường workflow
`deploy.yml` LẪN đường deploy TAY toàn bộ trên VPS (`bash scripts/deploy.sh`). Chỉ script ấy chạy
đủ: G2 (hợp đồng menu trên backend đang chạy, TRƯỚC build), ghim ảnh lùi Step 3b, đóng cửa ghi,
G3 (hợp đồng menu trên backend MỚI + `/api/me/navigation` qua SNI thật), marker Step 8c. Khối
build + `up` dưới đây là những gì script làm ở Step 4 / 7 / 8 — để ĐỌC HIỂU và đối chiếu, KHÔNG
phải đường thay thế: dán nó là đi vòng G2 / G3 và Step 3b. Từ lượt L2 (giao diện đòi hợp đồng
menu 2) KHÔNG còn ngoại lệ nào: đường tay "chỉ deploy backend" cũng đã bị gỡ (xem dưới).

**QUAN TRỌNG**: Phải dùng `--env-file .env.production`. KHÔNG dùng `docker compose up` mà thiếu flag này.

```bash
# Build — cả NĂM. Bốn service ứng dụng có ảnh RIÊNG, không dùng chung ảnh nào
docker compose -f docker-compose.yml --env-file .env.production --profile production \
    build backend celery-worker celery-beat frontend nginx

# Deploy — liệt kê service TƯỜNG MINH, KHÔNG `up -d` trần
#
# ⚠️ Lệnh dưới TẠO LẠI celery-worker: hạn dừng mặc định 10 s và KHÔNG ngừng nhận việc trước —
#    việc ACK sớm đang chạy lúc đó MẤT. Đọc mục 6b. Làm bước 1–2 của 6b (ngừng nhận việc +
#    xác nhận) NGAY TRƯỚC lệnh này, sau build. Lệnh này chính là việc "tạo lại" (ảnh đổi) —
#    đừng chạy bước 3 của 6b riêng trước nó. Xong thì kiểm `active_queues` (6b, "Sau khi tạo lại").
# Dòng chặn ngay dưới: `up` này KHÔNG `--no-build`, KHÔNG so TAG — chỉ hợp lệ khi CHƯA có container ứng dụng nào (bật cả hệ
# lần đầu). Đã có hệ chạy thì đổi ảnh qua scripts/deploy.sh (G2 / G3, Step 3b) — dán lệnh này là dựng lại từ tag latest.
[ -z "$(docker ps -aq --filter name=qlts-backend)" ] || { echo "Đã có hệ chạy — đổi ảnh qua scripts/deploy.sh"; exit 1; }
docker compose -f docker-compose.yml --env-file .env.production --profile production \
    up -d --wait postgres redis backend celery-worker celery-beat frontend

# nginx đi qua CỔNG CANDIDATE, không bao giờ bị thay thẳng
set -a && source .env.production && set +a
bash scripts/nginx-apply.sh "$DOMAIN"
```

⚠️ **`up -d` trần sẽ thay thẳng container nginx đang phục vụ.** Cấu hình mới
chưa được đo lần nào mà container tốt đã bị stop+remove; template hỏng, chứng
thư thiếu hay `DOMAIN` rỗng đều thành :80/:443 chết không đường lùi. Đó chính là
sự cố 12-08. `scripts/nginx-apply.sh` dựng candidate, đo TLS/SNI thật với một
route backend và một route frontend, **chỉ khi đạt** mới thay bản đang chạy.
Đường chuẩn `scripts/deploy.sh` đã làm đúng thế — hướng dẫn tay phải theo.

⚠️ **`celery-worker` và `celery-beat` bắt buộc nằm trong lệnh build.** Đo model
Compose sau khi gộp: `backend`, `celery-worker`, `celery-beat`, `frontend` đều
khai `build:` riêng và **không** service nào khai `image:` chung — Compose đặt
tên ảnh dựng được theo `<project>-<service>`, nên mỗi service có ảnh của riêng
nó. Build mỗi `backend` rồi `up` cả ba là chạy **worker phiên bản CŨ** trên mã
backend mới; ở nhánh rollback thì ngược lại — worker giữ **bản MỚI** trên lược
đồ CSDL vừa lùi. Cả hai đều là lệch âm thầm, không log, không healthcheck nào
bắt được.

⚠️ **`nginx` bắt buộc nằm trong lệnh build.** Từ khi cấu hình nginx đi theo image
(`nginx/Dockerfile`, tag cố định `qlts-nginx:local`), một máy đã có sẵn tag đó sẽ
được `up -d` **dùng lại ảnh CŨ** — mọi thay đổi template hay script entrypoint
lặng lẽ không được deploy, và không có dấu hiệu nào báo. Đường deploy chuẩn
(`scripts/deploy.sh`) build `--parallel` toàn bộ nên không dính; chỉ đường tay
này mới hở.

**Nếu chỉ deploy backend** (không đổi frontend): KHÔNG có đường tay — chạy `scripts/deploy.sh`
(lượt L2). Từ lượt L2 giao diện đòi hợp đồng menu (`frontend/nav-contract.json` = 2). Build +
`up` riêng backend / celery đi vòng G2 / G3: backend đưa lên có thể mang `NAV_CONTRACT_VERSION`
THẤP hơn số giao diện đang chạy đòi ⇒ menu sai với mọi người, không log nào báo. Script build đủ
bốn ảnh từ CÙNG một cây, chạy G2 (backend đang chạy, trước build) và G3 (backend MỚI, sau build).
Khoá tĩnh: `test_b27_xv_up_ung_dung_go_tay_phai_no_build_va_so_tag`
(`Backend_FastAPI/tests/unit/test_rollback_asset_contract.py`, owner Q2 / Q3 07-12) — MỌI `up`
gõ tay chạm backend / celery-worker / celery-beat / frontend trong tài liệu vận hành phải có
`--no-build` VÀ, cùng khối, ĐỨNG SAU phép so chặn image ID của TAG `qlts-<dịch vụ>:latest` với ảnh
container đang chạy (hoặc marker) cho đúng dịch vụ ấy — thiếu ⇒ ĐỎ. Bước `nav_contract_gate.py g4`
KHÔNG còn thay được phép so (g4 so hợp đồng, không so ảnh). Ngoại lệ là danh sách ĐÓNG có tên
(`_NGOAI_LE_UP_UNG_DUNG`: lệnh `up` bật cả hệ của khối build đủ năm ảnh ở trên; 6b đường B — chỉ
vế so tag, đang CẤM R152).

**Nếu chỉ deploy frontend**: KHÔNG có đường tay — chạy `scripts/deploy.sh` (lượt L1b).
Dựng riêng frontend (`build frontend` + `up -d frontend`) đi vòng cổng G2: giao diện
sắp lên có thể đòi hợp đồng menu (`frontend/nav-contract.json`) mà backend đang chạy
chưa đáp ứng ⇒ menu sai với mọi người, không log nào báo. RUNBOOK §8.2 cấm đường này.

**Nếu có đụng `nginx/`** (template, `nginx.conf`, `docker-entrypoint.d/`) — dùng
đường chuẩn thay vì hai lệnh trên, vì nó dựng candidate và đo bằng request thật
trước khi thay container đang phục vụ:
```bash
set -a && source .env.production && set +a
docker compose -f docker-compose.yml --env-file .env.production --profile production build nginx
bash scripts/nginx-apply.sh "$DOMAIN"
```

### 6b. Tạo lại `celery-worker` — việc đang chạy có thể MẤT (đọc trước khi `up -d` / `docker stop` worker)

Tạo lại container worker (đổi ảnh, đổi trần bộ nhớ, đổi env) **không giống** "thay
tiến trình con". Hai việc khác hẳn nhau, đừng gộp:

| | Thay tiến trình CON | Dừng / tạo lại cả CONTAINER |
|---|---|---|
| Do cái gì | `worker_max_tasks_per_child=50` (sau 50 việc) và `worker_max_memory_per_child=256_000` KiB (`Backend_FastAPI/app/celery_app.py`) | `up -d` khi ảnh / cấu hình đổi (bước 6, Rollback, MFA pha B, Step 8 của `scripts/deploy.sh`), `docker stop`, bước 4c của `scripts/deploy.sh` |
| Việc đang chạy | **An toàn**: con chỉ thoát SAU khi việc xong và kết quả đã gửi (billiard `pool.py::workloop` kiểm bộ nhớ sau `put((READY, …))`) [ĐỌC MÃ] | **Không chắc**: SIGTERM = tắt "ấm" (ngừng nhận việc mới, chờ việc đang chạy xong); quá hạn `-t` thì SIGKILL cả container, việc dở dang dừng giữa chừng [ĐỌC MÃ `celery/apps/worker.py`] |
| Mất việc? | Không | Có thể — xem "ACK" ngay dưới |

**ACK — việc nào mất khi bị SIGKILL** (liệt kê bằng AST + grep độc lập, 34 task):

- `celery_app.py` KHÔNG đặt `task_acks_late` ⇒ mặc định Celery = **ACK SỚM**: tin nhắn bị
  xoá khỏi Redis ngay khi con bắt đầu chạy việc (`celery/worker/request.py::on_accepted`).
- Chỉ **MỘT** task ACK muộn: `execute_notification_delivery` (`app/tasks/delivery_tasks.py`,
  `acks_late=True`). **33 task còn lại ACK sớm** — gồm cả 5 task email
  (`app/tasks/email_tasks.py`: đặt lại mật khẩu, cảnh báo đăng nhập, xác nhận đổi mật khẩu,
  magic link, xác nhận nhập học). Việc ACK sớm đang chạy mà bị SIGKILL thì **MẤT**, không tự
  chạy lại; `autoretry_for` không cứu được vì tiến trình đã chết. (Câu "không tự chạy lại" chỉ
  đúng với việc ACK sớm — task ACK muộn có đường khác, xem gạch cuối của mục này.)
- `task_reject_on_worker_lost=True` (`celery_app.py`) CHỈ có tác dụng với task ACK muộn
  (`request.py`, nhánh `if self.task.acks_late`). Nó **không** cứu 33 task kia. Cũng đừng
  đổi vội các task sang ACK muộn: việc chạy HAI lần (gửi trùng email, ghi trùng) có thể tệ
  hơn việc mất — phải xét an toàn chạy lặp từng task trước.
- Task ACK muộn + SIGKILL cả container: tin nhắn nằm lại "chưa ACK" trong Redis, chỉ được trả
  về hàng đợi sau `visibility_timeout` (mặc định kombu 3600 s; repo không đặt) [ĐỌC MÃ kombu].
  Còn tắt "ấm" kịp hạn thì kombu trả NGAY các tin chưa ACK khi đóng kênh
  (`kombu/transport/virtual/base.py::Channel.close`).

**Hạn chờ — ngắn hơn việc dài nhất.** `scripts/deploy.sh` bước 4c dừng worker bằng
`docker stop -t 60` (60 giây). `docker-compose.yml` không đặt `stop_grace_period`, nên mọi
đường dừng worker bằng `up -d` (đường tay ở bước 6, Rollback, MFA pha B; Step 8 của
`deploy.sh` khi cold cutover, nơi không có 4c) rơi về mặc định Compose **10 giây** [theo tài
liệu Compose, chưa đo trên VPS]. Giới hạn thời gian của task là 580 / 600 giây (riêng
`lead_unassigned_watchdog_task` 900 giây), nên một việc hợp lệ có thể chạy lâu hơn hạn dừng
nhiều lần. Ví dụ trong mã: `_send_email` mở `smtplib.SMTP(…)` KHÔNG có `timeout=` ⇒ SMTP
kẹt có thể treo tới giới hạn thời gian của task [SUY — chưa đo]. `scripts/deploy.sh`
**không** ngừng nhận việc trước khi dừng container — nên người làm phải ngừng nhận việc
TRƯỚC, bằng các bước dưới.

**Chọn đường — 6b ghép với `scripts/deploy.sh` thế nào** (đọc TRƯỚC khi làm bất kỳ bước nào;
bước 1–4 là số của MỤC NÀY, không phải "Step 4c" của `deploy.sh`):

| Bạn đang ở | Bước 1–2 (ngừng nhận việc + xác nhận) | Bước 3 riêng | Ai tạo lại worker |
|---|---|---|---|
| **A. `scripts/deploy.sh`** (kể cả khi `.github/workflows/deploy.yml` gọi nó qua SSH) | CÓ — ngay TRƯỚC khi chạy script (với `deploy.yml`: ngay trước khi duyệt run) | **KHÔNG** | script: Step 4c dừng, Step 8 `up -d` |
| **A′. Đường tay ở bước 6 / Rollback** — đổi ảnh, không qua script | CÓ — sau `build`, ngay trước lệnh `up -d` của chính mục ấy | **KHÔNG** | lệnh `up -d` của mục ấy (hạn 10 s) |
| **B. Chỉ đổi cấu hình / env của worker, mã trùng mã đang chạy** (vd. nâng trần bộ nhớ, MFA pha B) | CÓ | CÓ — hoặc chính lệnh `up -d` của mục ấy (MFA pha B), không cả hai | bước 3 — KHÔNG build (xem bước 0) |

> ⛔ **ĐƯỜNG B CHƯA ĐƯỢC PHÉP SỬ DỤNG** (owner R152, 04-12-2026: "GO R135 theo đường A; đường B chưa được phép sử dụng"). Codex lượt 4 còn 4 SỬA mở cho đường B (kiểm / ghim ảnh đích trước khi tạo lại; ca guard nhận `$DC up` / `docker-compose up` / tên service có nháy; phép so chặn xác nhận cấu trúc điều kiện; ca hồi quy bằng tài liệu tổng hợp sai) — `ra-soat-no/KET-QUA-CODEX-MA-WORKER-LUOT-4-2026-12-04.md`. Cần đổi cấu hình worker ⇒ đi **đường A** (`scripts/deploy.sh`). Chỉ gỡ dòng cấm này sau khi 4 SỬA đã sửa và Codex rà đạt.

**Đường A — thứ tự thật của `scripts/deploy.sh`** (đọc từ script, chưa chạy thử):

- Step 4 `build --parallel` toàn bộ ảnh → Step 4b preflight cấu hình trên ảnh vừa build.
- **Step 4c** (bỏ qua khi `COLD_CUTOVER=true`): dừng LẦN LƯỢT `celery-beat` (`-t 10`), `backend`
  (`-t 35`), `celery-worker` (`-t 60`), rồi đo cửa ghi đã đóng. Không ngừng nhận việc trước.
- Step 5 `pg_dump` → Step 6 migration (container một lần) → Step 7 kiểm trước → **Step 8**
  `up -d backend celery-worker celery-beat`: tạo container MỚI từ ảnh MỚI. Tiến trình worker mới
  chạy lại `-Q default,celery` nên TỰ nghe lại cả hai hàng đợi — không cần `add_consumer`.
- Cold cutover: không có 4c; container worker cũ chạy tới Step 8 và bị thay ở đó với hạn mặc
  định 10 s.

Vì sao đường A CHỈ làm bước 1–2, KHÔNG làm bước 3 — ba lý do, đều đọc từ mã:

1. Bước 3 sinh ra một worker MỚI đang nghe cả hai hàng đợi; 4c sau đó dừng chính nó sau 60 s
   mà không ngừng nhận việc ⇒ làm trọn 6b rồi mới chạy script là mất đúng lớp bảo vệ của bước 1.
2. Bước 3 với ảnh mới = worker mã MỚI chạy trước backend + migration (Step 6) — ngược trật tự
   script giữ, và là kiểu lệch phiên bản worker / backend mà bước 6 ở trên cảnh báo.
3. Step 3b của lần `deploy.sh` KẾ TIẾP so image ID mọi service đang chạy với marker lần deploy
   trước; worker bị tạo lại tay bằng ảnh khác ⇒ lệch ⇒ script DỪNG trước build. (Chính lý do này
   là vì sao đường B KHÔNG build: dựng lại cùng mã vẫn có thể ra image ID MỚI — xem bước 0.)

Đường A′ cũng bỏ bước 3 riêng: lệnh `up -d` của mục ấy ĐÃ là việc tạo lại, và chạy bước 3 trước
nó tách worker mã mới khỏi backend (lý do 2).

**Khe của đường A (có thật, chưa đo).** Script là MỘT lệnh liền, không chèn được bước tay giữa
Step 4 và 4c. Khe từ lúc làm bước 2 tới lúc 4c dừng worker = phần còn lại của Step 1–4b (kéo
mã, build, preflight — vài phút, lâu hơn nếu build lạnh [SUY]). Trong khe đó worker không nhận
việc mới (việc nằm lại Redis) nhưng việc hẹn giờ đã có trong worker vẫn tự chạy (xem bước 2);
4c rồi cho chúng tối đa 60 s. Khe dài hơn ~15 phút thì `celery-heartbeat-monitor.sh` báo —
báo trước cho người trực. Muốn rút khe thì làm bước 1–2 SÁT lúc bắt đầu, đừng làm sớm.

**Cách lùi khi bỏ dở** — làm bước 1 rồi KHÔNG tạo lại (đổi ý; hoặc `deploy.sh` / `deploy.yml`
dừng TRƯỚC 4c: cổng SHA từ chối, build đỏ, preflight đỏ, không ai duyệt): worker cũ vẫn chạy
nhưng ĐANG ĐIẾC, việc cứ chất trong Redis. Nghe lại bằng chính hàm `ctl` / `loc_hangdoi` ở mục
"Công cụ" dưới:

```bash
ctl control add_consumer default -t 10
ctl control add_consumer celery -t 10
ctl inspect active_queues -t 10 -j | loc_hangdoi     # phải in ['celery', 'default']
```

Nếu `deploy.sh` dừng SAU 4c: container worker cũ đã bị dừng; nếu script mở lại container cũ
(nhánh lùi của nó) thì tiến trình mới tự nghe lại cả hai hàng đợi — nhưng VẪN chạy lệnh
`inspect active_queues` ở trên để thấy tận mắt.

> ⛔ **ĐƯỜNG B CHƯA ĐƯỢC PHÉP SỬ DỤNG** (R152) — xem dòng cấm ở bảng "Chọn đường" phía trên. Phần dưới chỉ để sửa / rà, KHÔNG để làm trên production.

**Điều kiện để dùng đường B ("mã trùng mã đang chạy")** — đo, đừng tin trí nhớ. Ảnh worker dựng
từ `Backend_FastAPI/` (Dockerfile + `requirements*.txt` nằm trong đúng thư mục ấy — `context:`
của `celery-worker` ở `docker-compose.yml`); so thư mục ấy giữa SHA đang chạy (dòng
`# deployed-sha` trong marker mà `deploy.sh` ghi sau mỗi lần deploy (và `rollback-up.sh apply`
ghi lại sau khi lùi — RUNBOOK §8.1) — đường mặc định
`/opt/qlts-ops/rollback/last-deploy.marker`, đổi được bằng `QLTS_ROLLBACK_OPS_DIR`;
[PHẢI-ĐO trên VPS]) với CÂY LÀM VIỆC đang có. Hai chỗ KHÔNG được bỏ:

- So với cây làm việc, **không** so với `HEAD`: phép so `<sha> HEAD` chỉ thấy commit, nên một tệp
  đã sửa tay trên VPS mà chưa commit lọt qua — trong khi cây làm việc mới là thứ `build` dựng
  từ đó [Codex 04-12].
- Hỏi thêm tệp CHƯA được theo dõi: `git diff` không bao giờ thấy chúng. Lệnh CÓ
  `--exclude-standard` (bỏ tệp bị `.gitignore` che): thiếu cờ này thì bộ nhớ đệm Python
  (`__pycache__/`, `*.pyc` — `.gitignore` gốc kho chặn cả hai) có mặt trên VPS là cổng LUÔN dừng.
  Bỏ chúng là đúng ở đây vì đường B KHÔNG build (bước 3 dùng `--no-build`): không tệp nào trên
  đĩa đi vào ảnh ở đường này, câu cổng hỏi chỉ là "có MÃ mới chưa commit không". Giới hạn: tệp mã
  thật mà tên lại trùng mẫu `.gitignore` (gốc kho: `build/`, `dist/`, `Backend_FastAPI/lib/`,
  `*.so`, `*.sql`, `*.env`…) — và mẫu trong `.git/info/exclude` / `core.excludesFile` của chính
  VPS [PHẢI-ĐO trên VPS] — lọt khỏi cổng này. Có nghi ⇒ coi là ĐỔI, đi đường A.

```bash
SHA_CHAY=$(awk -F'\t' '$1=="# deployed-sha"{print $2}' /opt/qlts-ops/rollback/last-deploy.marker)
[ "${#SHA_CHAY}" -eq 40 ] || { echo "DUNG LAI: không đọc được SHA đang chạy từ marker."; exit 1; }
LECH=$(git diff --name-only "$SHA_CHAY" -- Backend_FastAPI/) \
    || { echo "DUNG LAI: git diff lỗi — không so được."; exit 1; }
[ -z "$LECH" ] || { echo "DUNG LAI: mã ảnh worker ĐÃ ĐỔI so với bản đang chạy — đi đường A, không dùng bước 3."; exit 1; }
MOI=$(git ls-files --others --exclude-standard -- Backend_FastAPI/) \
    || { echo "DUNG LAI: git ls-files lỗi — không hỏi được tệp chưa theo dõi."; exit 1; }
[ -z "$MOI" ] || { printf '%s\n' "$MOI" | head -20; echo "DUNG LAI: có tệp CHƯA theo dõi dưới thư mục dựng ảnh worker — đi đường A, không dùng bước 3."; exit 1; }
```

Ra "DUNG LAI" thì KHÔNG dùng đường B. (Đổi riêng `docker-compose.yml` — trần bộ nhớ, env — không
làm đổi thư mục ấy, nên vẫn qua cổng này.)

**Công cụ dùng chung — chạy NGOÀI cgroup của worker.** Mọi lệnh `celery control` / `inspect`
của 6b chạy trong một container MỘT LẦN (`run --rm`), KHÔNG `exec` vào worker. Lý do: `exec`
chạy thêm một tiến trình Python (nạp ứng dụng Celery) TRONG cgroup của worker; lần GO đầu,
bước 1–2 chạy trên container cũ — trần 512M, đỉnh đo 488,6 MiB, biên ~23 MiB (số đo
03-12-2026) — nên một tiến trình thêm có thể đẩy cgroup vượt trần, kernel giết một tiến
trình trong cgroup, có thể là con đang chạy việc ACK sớm [SUY — chưa đo; Codex 04-12]. Quy tắc
giữ cả khi trần đã lên 768M: lệnh điều khiển không được ăn bộ nhớ của thứ nó đang bảo vệ.

Service dùng cho container một lần: **`celery-beat`**. Lý do (đọc `docker-compose.yml`): cùng
`Dockerfile` và cùng `env_file` + `CELERY_BROKER_URL` (`redis://redis:6379/2`) với worker ⇒ tới
đúng broker, cùng ứng dụng `app.celery_app`; hai cờ `RUN_MIGRATIONS_ON_STARTUP` /
`RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP` đóng cứng `"false"` (khác `backend`, mặc định `true` —
chọn `backend` mà quên `--entrypoint` là chạy migration); trần 256M là cgroup RIÊNG, nếu nó bị
giết thì chỉ chính nó chết. `--entrypoint celery` bỏ qua `docker-entrypoint.sh`; `--no-deps`
bỏ `depends_on: backend`. Nếu one-off bị giết (rc 137) [SUY — chưa đo bộ nhớ lệnh điều khiển]
thì đổi `celery-beat` thành `celery-worker` trong hàm dưới (cùng ảnh / env, trần theo
`docker-compose.yml` trên đĩa) rồi chạy lại.

```bash
ctl() {
    docker compose -f docker-compose.yml --env-file .env.production --profile production \
        run --rm -T --no-deps --entrypoint celery celery-beat -A app.celery_app "$@"
}
# Bộ lọc: CHỈ in TÊN task + id (+ giờ hẹn `eta` nếu có). JSON của `inspect … -j` đi qua ống vào
# python3, KHÔNG ra màn hình — mỗi việc mang cả tham số (vd. `reset_url` của email đặt lại mật
# khẩu). Đừng thay bằng `grep` trên JSON: tham số có thể chứa đúng chuỗi `"name"`.
loc_task() {
    python3 -c 'import sys,json; r=[t for v in json.load(sys.stdin).values() for t in v]; [print(t.get("eta",""), (t.get("request") or t)["name"], (t.get("request") or t)["id"]) for t in r]; print("TONG", len(r))'
}
# Tên hàng đợi worker đang nghe (cấu hình hàng đợi, không có dữ liệu cá nhân).
loc_hangdoi() {
    python3 -c 'import sys,json; print(sorted(q["name"] for v in json.load(sys.stdin).values() for q in v))'
}
```

Định nghĩa MỘT lần trong phiên shell, rồi dùng ở mọi bước dưới. Cần `python3` trên máy chủ
(`command -v python3`); thiếu ⇒ dừng, đừng đổi sang cách in thẳng. Ống lỗi (không node nào
trả lời, JSON hỏng) ra `Traceback` / mã ≠ 0 — đó là "chưa biết", xem bước 4. `--rm` xoá luôn
container và log của nó; trước khi chạy `deploy.sh` kiểm không còn one-off nào sót:
`docker ps -a --filter label=com.docker.compose.oneoff=True --format '{{.Names}} {{.Status}}'`
phải rỗng.

Hai điều cấm kèm theo [Codex 04-12, đọc mã — chưa đo]:

- **Đừng chạy `ctl` SONG SONG với `deploy.sh`.** `ctl` là container MỘT LẦN của service
  `celery-beat`; Step 4c của script đo "cửa ghi đã đóng" bằng `docker compose ps -q <service>`
  cho từng service, kể cả `celery-beat` (hàm `_dcg_cua_dong`): thấy container ĐANG CHẠY là phép
  đo đỏ. Danh sách ấy có đếm one-off đang chạy hay không là [PHẢI-ĐO]; nếu có thì 4c tự DỪNG
  (hướng an toàn), nếu không thì hai bên giẫm nhau mà không ai báo. Làm bước 1–2 xong, đợi lệnh
  `ctl` cuối KẾT THÚC hẳn rồi mới chạy script.
- **One-off sót ⇒ `docker rm`, đừng `docker logs`.** Stdout của `ctl` là JSON ĐẦY ĐỦ của
  `inspect` (kèm tham số việc — vd. `reset_url` của email đặt lại mật khẩu) và nó đi vào log
  `json-file` của Docker (`docker-compose.yml`, `x-logging`) cho tới khi container bị xoá;
  `--rm` xoá nó khi lệnh kết thúc bình thường, còn one-off sót (lệnh bị ngắt, `--rm` không kịp
  dọn) thì dừng nếu còn chạy rồi `docker rm <tên>` lấy tên từ lệnh `docker ps -a` ở trên. Đọc
  `docker logs` của nó là tự in tham số việc ra màn hình / kênh chung.

**Quy trình khi cần tạo lại worker** (các lệnh `control` / `inspect`, hàm `ctl` và bộ lọc đọc
từ mã Celery 5.5.3, **chưa chạy thử trên production** — kiểm một lần ở lượt đầu, kể cả đầu ra
`active_queues` rỗng sau `cancel_consumer`):

0. **Chuẩn bị** (mọi đường):
   - **Redis còn giữ nổi hàng đợi không?** Hàng đợi Celery dùng CHUNG Redis với cache; Redis đặt
     `maxmemory 512mb` + `allkeys-lru` (`docker-compose.yml`) — chạm trần thì Redis có thể bỏ
     khoá, kể cả hàng đợi chưa ai nhận, nên câu "việc nằm chờ trong hàng đợi, worker mới sẽ nhận"
     chỉ đúng khi Redis chưa chạm trần [SUY — chưa đo]. Ghi lại `evicted_keys` TRƯỚC:
     ```bash
     docker compose -f docker-compose.yml --env-file .env.production --profile production \
         exec -T redis redis-cli INFO memory | grep -E '^(used_memory_human|maxmemory_human|maxmemory_policy):'
     docker compose -f docker-compose.yml --env-file .env.production --profile production \
         exec -T redis redis-cli INFO stats | grep -E '^evicted_keys:'
     ```
     `used_memory` sát `maxmemory` ⇒ DỪNG, xử lý Redis trước. `evicted_keys` > 0 nghĩa là Redis
     ĐÃ từng bỏ khoá: đo lại sau vài phút, còn tăng ⇒ DỪNG. Đừng ngừng nhận việc khi chưa rõ
     hàng đợi có giữ nổi không. Sau khi worker nghe lại, `evicted_keys` không được tăng so với
     số ghi ở đây.
   - **Đường B: KHÔNG build.** Chạy cổng "mã trùng" (mục "Điều kiện để dùng đường B", ở trên)
     TRƯỚC; qua cổng thì mã trên đĩa trùng mã đang chạy, nên ảnh worker đang chạy CHÍNH là ảnh
     cần dùng. Dựng lại không đổi mã nhưng vẫn có thể ra image ID MỚI — vd. bước 4 của hướng
     dẫn này (`builder prune`) đã xoá cache build nên dựng lại từ đầu, hay một lớp nền đổi — và
     worker tạo ra từ ảnh ấy LỆCH marker ⇒ lần `deploy.sh` kế tiếp DỪNG ở Step 3b (lý do 3 ở
     trên). Vì vậy bước 3 dùng `--no-build`, và đo image ID của worker TRƯỚC và SAU, so với dòng
     `celery-worker` trong marker. Nên chạy luôn các dòng `MARKER` / `ANH_GHI` / `ANH_TRUOC` +
     phép so của bước 3 ngay ở bước 0: lệch thì dừng khi worker còn đang nghe hàng đợi, chưa
     phải làm nó điếc rồi mới biết.
     Đường A / A′: `build` nằm sẵn trong script / trong lệnh build của mục ấy; không build thêm.
1. **Ngừng nhận việc MỚI** (worker vẫn chạy nốt việc đang có). Worker nghe hai hàng đợi
   `default` và `celery` (`-Q default,celery`); `cancel_consumer` bảo worker thôi nghe một
   hàng đợi theo tên (`celery/worker/control.py`):
   ```bash
   ctl control cancel_consumer default -t 10
   ctl control cancel_consumer celery -t 10
   ctl inspect active_queues -t 10 -j | loc_hangdoi     # phải in []
   ```
   Beat vẫn đặt việc vào Redis; việc nằm chờ trong hàng đợi, worker mới sẽ nhận (với điều kiện
   Redis chưa chạm trần — bước 0). Riêng việc có `expires` (heartbeat, 300 s) sẽ hết hạn và bị
   bỏ; nếu để dài quá ~15 phút (3 nhịp heartbeat) thì `scripts/celery-heartbeat-monitor.sh` sẽ
   báo — đúng thiết kế.
2. **Xác nhận việc đang chạy đã kết thúc**:
   ```bash
   ctl inspect active -t 10 -j | loc_task        # phải ra: TONG 0
   ctl inspect reserved -t 10 -j | loc_task      # chỉ để BIẾT (nhận rồi, chưa chạy)
   ctl inspect scheduled -t 10 -j | loc_task     # chỉ để BIẾT (hẹn giờ / chờ thử lại; cột đầu là `eta`)
   ```
   Chờ tới khi `active` ra `TONG 0`. `reserved` / `scheduled` không phải việc đang chạy: tắt
   "ấm" sẽ trả tin chưa ACK của chúng về Redis [SUY từ `Channel.close`]; còn SIGKILL thì tin
   chưa ACK nằm đó tới `visibility_timeout` (3600 s) rồi mới về hàng đợi — trễ, không mất [SUY
   từ kombu — chưa đo].
   **Khe việc hẹn giờ / thử lại.** `cancel_consumer` chỉ ngừng nhận tin MỚI từ Redis. Việc hẹn
   giờ ĐÃ nằm trong bộ nhớ worker — task có `eta` / `countdown`, hay task tự thử lại sau N giây
   (kho có nhiều: vd. email thử lại sau 60 s, `app/tasks/email_tasks.py`) — vẫn tự chạy khi đến
   hạn và ACK sớm ngay lúc bắt đầu, tức từ khoảnh khắc đó là việc ĐANG CHẠY [ĐỌC MÃ Celery
   5.5.3, Codex 04-12]. Nên "`active` rỗng" và "`scheduled` rỗng" chỉ đúng TẠI khoảnh khắc đo.
   Cách xử lý: (i) `scheduled` có việc với `eta` rơi vào khoảng từ giờ tới lúc tạo lại ⇒ chờ nó
   chạy xong rồi đo lại `active`; (ii) đo lại `active` + `scheduled` NGAY trước lệnh tạo lại
   (bước 3 / lệnh `up -d` của mục ấy), không dùng kết quả cũ, rồi tạo lại ngay; (iii) việc hẹn
   giờ còn lại chưa tới hạn: ghi tên + id vào biên bản deploy (không ghi tham số).
3. ⛔ **ĐƯỜNG B CHƯA ĐƯỢC PHÉP (R152) — KHÔNG chạy bước này trên production.**
   **Tạo lại — CHỈ đường B** (đường A / A′: bỏ qua bước này, việc tạo lại do `deploy.sh` / lệnh
   `up -d` của mục ấy làm). Tạo lại bằng `up`, KHÔNG `restart` (`restart` không đọc lại cấu hình /
   env) và KHÔNG build (bước 0). Trước khi tạo lại: image ID của worker đang chạy phải KHỚP dòng
   `celery-worker` trong marker — lệch ⇒ DỪNG, không tạo lại (container đã bị thay ngoài đường
   deploy từ trước, tạo lại thêm chỉ làm khó lần tìm nguyên nhân). Đo lại việc, tạo lại ngay,
   rồi so image ID lần nữa:
   ```bash
   MARKER=/opt/qlts-ops/rollback/last-deploy.marker      # cùng đường với cổng "mã trùng"
   ANH_GHI=$(awk -F'\t' '$1=="celery-worker"{print $2}' "$MARKER")
   ANH_TRUOC=$(docker inspect -f '{{.Image}}' qlts-celery-worker-1) \
       || { echo "DUNG LAI: không đọc được ảnh của worker đang chạy."; exit 1; }
   [ -n "$ANH_GHI" ] && [ "$ANH_GHI" = "$ANH_TRUOC" ] \
       || { echo "DUNG LAI: ảnh worker đang chạy LỆCH marker — KHÔNG tạo lại. Worker đang ĐIẾC từ bước 1: nghe lại bằng khối add_consumer ở mục 'Cách lùi khi bỏ dở', rồi báo owner."; exit 1; }
   ctl inspect active -t 10 -j | loc_task        # phải ra: TONG 0
   ctl inspect scheduled -t 10 -j | loc_task     # không việc `eta` sắp tới hạn
   # `--no-build` = dùng ảnh ĐANG CÓ của service, không dựng lại; hai phép so ảnh–marker
   # ngay trước và ngay sau là thứ thay cho bước build (ca khoá guide đòi cả hai)
   docker compose -f docker-compose.yml --env-file .env.production --profile production \
       up -d --no-deps --no-build --wait celery-worker
   ANH_SAU=$(docker inspect -f '{{.Image}}' qlts-celery-worker-1) \
       || { echo "DUNG LAI: không đọc được ảnh của worker vừa tạo lại."; exit 1; }
   [ "$ANH_SAU" = "$ANH_GHI" ] \
       || { echo "DUNG LAI: worker ĐÃ tạo lại nhưng ảnh LỆCH marker — lần deploy.sh kế tiếp sẽ DỪNG ở Step 3b. Ghi lại, báo owner."; exit 1; }
   ```
   `--no-deps` cần vì worker `depends_on: backend`. Healthcheck của worker TẮT
   (`healthcheck: disable: true`) nên `--wait` chỉ chờ "đang chạy", KHÔNG chờ "đã nghe hàng đợi"
   — kiểm ở mục "Sau khi tạo lại" ngay dưới. Dòng `celery-worker` của marker và tên container
   `qlts-celery-worker-1` đọc từ `deploy.sh` Step 3b và các mục khác của hướng dẫn này, **chưa
   chạy thử trên marker thật** [PHẢI-ĐO trên VPS].
4. **Không xác nhận được** — coi là "chưa biết", KHÔNG coi là "rảnh":
   - `inspect` / `control` im lặng (rc ≠ 0, "No nodes replied within time constraint") không
     có nghĩa là không có việc. Thử lại với `-t 10`; xem log worker gần đây
     (`docker logs --since 1h qlts-celery-worker-1`: dòng "received" mà sau đó chưa có dòng
     "succeeded", "raised", "retry" hay "ignored" cùng mã). Đừng dán dòng log lên kênh chung — có
     thể chứa dữ liệu cá nhân.
   - `active` còn việc: chờ tới hạn đã định. Mọi task bị Celery tự giết ở ≤ 600 s (riêng
     watchdog lead 900 s), nên chờ quá mức đó mà `active` vẫn không rỗng là bất thường.
   - Quá hạn mà vẫn phải tạo lại: tạo lại = **chấp nhận mất** các việc ACK sớm đang chạy lúc
     đó. Ghi GIỜ dừng và tên task + id còn trong `active` (không ghi tham số — lấy bằng
     `loc_task`, không bằng `inspect` trần) vào biên bản deploy. Việc ACK sớm đã mất không tự
     chạy lại (task ACK muộn thì chạy lại sau `visibility_timeout`, xem phần ACK): email thì
     người dùng yêu cầu lại; bản ghi `notification_delivery` kẹt được `reconcile_stale_deliveries`
     (mỗi 15 phút) nhặt; việc khác hỏi chủ nghiệp vụ. Hành vi từng task khi bị giết giữa chừng
     **chưa được đo**.
   - Đừng tự nâng `-t` / `stop_grace_period`: đó là đổi cấu hình deploy, cần PR + phiếu đo riêng.

**Sau khi tạo lại** (MỌI đường — kể cả khi `deploy.sh` / lệnh `up -d` của mục khác là bên tạo
lại; healthcheck của worker tắt nên không có gì khác báo worker đã nghe hàng đợi):

```bash
ctl inspect active_queues -t 30 -j | loc_hangdoi     # phải in ['celery', 'default']
docker compose -f docker-compose.yml --env-file .env.production --profile production \
    exec -T redis redis-cli INFO stats | grep -E '^evicted_keys:'     # không được tăng so với bước 0
```

Worker cần vài giây sau khi container "Up" mới trả lời; không node nào trả lời ⇒ chờ rồi chạy
lại, đừng coi là xong. Thiếu `celery` hoặc `default` ⇒ nghe lại bằng khối `add_consumer` ở
"Cách lùi khi bỏ dở" phía trên rồi kiểm lại. `[]` ⇒ worker vẫn điếc.

### 7. Verify healthy

```bash
# Chờ 30-60s cho container startup
sleep 30

# Check all services
docker ps --format "table {{.Names}}\t{{.Status}}"

# Expected: 7 services (8 nếu tính certbot), tất cả Up/Healthy
# - postgres (healthy)
# - redis (healthy)
# - backend (healthy)
# - frontend (healthy)
# - nginx (healthy)
# - celery-worker (Up)
# - celery-beat (Up)

# Health endpoint
curl -s http://localhost:8000/health
```

### 8. Verify migration/sync

`alembic upgrade head` và `sync_notification_rules` chạy tự động qua entrypoint. Verify:

```bash
# Check alembic version
docker exec qlts-postgres-1 psql -U qlts -d qlts_production -t -c "SELECT version_num FROM alembic_version;"

# Check notification tables exist
docker exec qlts-postgres-1 psql -U qlts -d qlts_production -t -c "
  SELECT table_name FROM information_schema.tables
  WHERE table_schema='public' AND table_name LIKE 'notification%'
  ORDER BY table_name;
"

# Check rule count
docker exec qlts-postgres-1 psql -U qlts -d qlts_production -t -c "SELECT count(*) FROM notification_rule;"
```

### 9. Seed template library (khi có template mới)

```bash
# LUÔN dry-run trước
docker exec qlts-backend-1 python -m app.scripts.seed_notification_template_library --dry-run

# Verify output khớp expectation, rồi mới apply
docker exec qlts-backend-1 python -m app.scripts.seed_notification_template_library --apply

# Verify DB
docker exec qlts-postgres-1 psql -U qlts -d qlts_production -t -c "
  SELECT template_type, count(*) FROM notification_template GROUP BY template_type;
"
```

### 10. Smoke test

```bash
# Backend
curl -s http://localhost:8000/health

# Frontend
curl -sk -o /dev/null -w "HTTP %{http_code}" https://qlts.tnpc.edu.vn/login

# Check logs for errors
docker logs qlts-backend-1 --since=5m 2>&1 | grep -iE "error|traceback|500" | grep -v health
docker logs qlts-celery-worker-1 --tail=10 2>&1 | grep -E "ready|error"
```

---

## Gotchas / Bẫy đã gặp

### 1. `docker-compose.override.yml` chạy frontend dev mode

**Triệu chứng**: Frontend serve Turbopack chunks, Server Actions fail, login form submit không tới backend.

**Nguyên nhân**: `docker-compose.override.yml` tồn tại trên server → override frontend command thành `npm run dev`.

**Fix**: Rename hoặc xóa override file trên production:
```bash
mv docker-compose.override.yml docker-compose.override.yml.dev-only
```

**Phòng ngừa**: KHÔNG copy `docker-compose.override.yml` lên production. File này chỉ dùng cho dev.

### 2. Celery worker/beat crash vì thiếu volume

**Triệu chứng**: celery-worker và celery-beat restart loop, log hiện `PermissionError: /app/app/static/uploads/avatars`.

**Nguyên nhân**: `config.py` chạy `os.makedirs()` khi import. Backend container có volume `backend_static_uploads` nhưng celery containers thiếu.

**Fix**: Thêm volume vào celery services trong `docker-compose.yml`:
```yaml
celery-worker:
  volumes:
    - backend_static_uploads:/app/app/static/uploads  # thêm dòng này
    
celery-beat:
  volumes:
    - backend_static_uploads:/app/app/static/uploads  # thêm dòng này
```

### 3. POSTGRES_PASSWORD missing khi build

**Triệu chứng**: `error while interpolating: POSTGRES_PASSWORD is missing a value`

**Nguyên nhân**: Compose đọc `.env` mặc định, nhưng production dùng `.env.production`.

**Fix**: Luôn dùng `--env-file .env.production`:
```bash
docker compose -f docker-compose.yml --env-file .env.production --profile production build ...
```

### 4. MFA enforce cho admin/manager

**Triệu chứng**: Login OK nhưng mọi API trả 403 "MFA is required for privileged accounts".

**Nguyên nhân**: Backend enforce MFA cho role admin/manager (OWASP ASVS 5.0). Nếu MFA bị disable, admin không thể dùng hệ thống.

**Fix**: Admin phải bật MFA qua Settings > Xác thực 2 lớp. Nếu locked out:
```bash
# Tạm disable MFA (emergency only)
docker exec qlts-postgres-1 psql -U qlts -d qlts_production -c "
  UPDATE \"user\" SET mfa_enabled=false WHERE username='admin';
"
# Sau đó login và bật lại MFA ngay
```

---

## Rollback

Nếu deploy lỗi nghiêm trọng:

Dữ liệu không hỏng, migration của bản mới chỉ THÊM, và bản cũ đã chạy thử trên lược đồ mới kể cả luồng GHI ⇒ RUNBOOK §8.5 (giữ nguyên dữ liệu, gián đoạn khoảng nửa phút).
Mọi ca khác: MỘT quy trình duy nhất, MỘT nguồn lệnh: **RUNBOOK §8.1**
(`Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md`) — lùi bằng ẢNH ĐÃ GHIM (tag Step 3b của
`scripts/deploy.sh`), không build lại từ một commit cũ. Mục này KHÔNG chép lại khối lệnh: bản
chép trước đây (lượt L1b, Codex lượt 1 K5) đặt `apply` TRƯỚC bước phát lại CSDL — người trực dán
cả khối là bật ảnh cũ trên lược đồ MỚI rồi khôi phục CSDL khi dịch vụ đang chạy. Đường cũ
`git checkout <commit>` + build + `up` cũng đã BỎ: nó dựng bốn dịch vụ ngoài
`scripts/rollback-up.sh`, tức đi vòng cổng G4 và bước đo ảnh container sau `up`.

Thứ tự BẮT BUỘC (chạy đúng khối lệnh của RUNBOOK §8.1, không gõ tay theo danh sách này):

0. **Giữ khoá deploy** (§8.1 Step 0) — không lượt deploy hay đổi bản nào chen vào được; rồi **đóng băng ghi** (§8.1 Step 1)
   — chặn ghi suốt khe lùi.
1. **Ảnh + kế hoạch — TRƯỚC khi chạm CSDL** (§8.1 Step 2 / 2b): đặt `QLTS_ROLLBACK_TAG`,
   `scripts/rollback-preflight.sh`, rồi `scripts/rollback-up.sh plan`.
2. **CSDL — nếu cần lùi lược đồ** (§8.1 Step 3), TRƯỚC `apply`: dừng backend, celery-worker và celery-beat, chạy
   `scripts/restore-db.sh check`, ĐỐI SOÁT, rồi mới chạy dòng `restore` mà nó in ra. ⚠️ (13-10-2026, F28) Phát lại một bản sao XOÁ
   mọi ghi đã commit SAU lúc chụp nó — kể cả request đã nhận 2xx và phiên `psql`/cron ngoài ứng dụng. `check` chưa đổi gì: nó kê
   từng bảng sẽ mất bao nhiêu dòng và ghi chính các dòng ấy ra một tệp, để trích phần phải nhập lại ra trước. Thấy
   `KHÔI PHỤC XONG` rồi mới bật mã cũ. `scripts/deploy.sh` KHÔNG còn tự phát lại khi
   migration đỏ — nó in đúng các bước này (mục "PHỤC HỒI CÓ ĐỐI SOÁT").
3. **Áp ảnh cũ — SAU CSDL, CẢ BỐN dịch vụ ứng dụng** (§8.1 Step 4): `scripts/rollback-up.sh apply`
   (script tự mang hai `-f`, kiểm lại SHA / tag / G4 và đo ảnh container sau `up`). ⚠️ Lệnh ấy TẠO
   LẠI celery-worker (hạn dừng 10 s, không ngừng nhận việc trước): còn thời gian thì làm bước 1–2
   của mục 6b NGAY TRƯỚC nó; gấp quá mà bỏ qua thì chấp nhận mất việc ACK sớm đang chạy — ghi GIỜ và
   tên task (mục 6b, bước 4). Xong thì kiểm `active_queues` (6b, "Sau khi tạo lại").
4. **nginx** (§8.1 Step 5 / 5b): checkout `nginx/` về mốc cũ + áp ẢNH GHIM qua
   `QLTS_NGINX_ANH_GHIM`. Gọi trần script áp nginx lúc này là áp ảnh `qlts-nginx:local` = ảnh của
   bản LỖI.
5. **Marker** (`/opt/qlts-ops/rollback/last-deploy.marker`): `scripts/rollback-up.sh apply` ghi lại
   nó theo bản vừa lùi về (`# deployed-sha` = `# git-rev` của bản kê, cùng định dạng Step 8c) CHỈ
   khi mọi dịch vụ — kể cả nginx — đã chạy đúng ảnh bản kê; trước đó (§8.1 Step 4 / 5) marker cũ
   bị đổi tên `.stale-…` và lần `apply` ở Step 7 mới ghi. Hết lùi mà vẫn không có marker ⇒
   `deploy.sh` / `setup-ssl.sh` DỪNG ở "THIẾU marker" — báo owner, không tự dựng marker tay.
   **Bản kê v1** (làm tay §5.4 kiểu cũ, KHÔNG có hàng nginx): Step 7 cũng KHÔNG BAO GIỜ ghi được
   marker (luôn "marker CHƯA ghi") — đó không phải lỗi; đi hết RUNBOOK §8.1 rồi báo owner khởi tạo
   marker có phê duyệt. Gặp dòng "LÙI ĐẠT — CHỈ MARKER HỎNG" ⇒ container đã lùi đúng, chỉ marker
   hỏng: làm theo mục cùng tên ở RUNBOOK §8.1 Step 4 (đi tiếp, nhất là Step 5b).

⚠️ **Nợ K1 (chưa vá):** chế độ cài SSL của `scripts/nginx-apply.sh` (Nhịp 0, cờ `--no-recreate`)
KHÔNG thay container ứng dụng đang có nhưng VẪN BẬT container đang DỪNG — chạy `scripts/setup-ssl.sh`
trên một máy cố ý dừng ứng dụng (vd `deploy.sh` dừng sau migration đỏ) sẽ bật lại chúng; đừng chạy nó
trên máy như thế khi chưa có quyết định của owner.

---

## MFA backup code — triển khai HAI PHA (pha B cần GO riêng)

Định dạng lưu backup code đổi từ `list[str]` (legacy) sang `list[dict]` v2 có
selector. Ảnh CŨ chỉ biết legacy và đưa thẳng từng phần tử vào
`pwd_context.verify()`, nên **ghi v2 ngay lần deploy đầu là một cutover MỘT
CHIỀU**: deploy → có người regenerate → rollback → mã backup của họ hỏng, và
không có đường phục hồi vì bản rõ chỉ hiện một lần.

Vì thế đường ĐỌC và đường GHI được tách bằng `MFA_BACKUP_CODE_V2_WRITER_ENABLED`
(mặc định `false`).

### Pha A — deploy bản đọc-được-v2, vẫn ghi legacy

1. `.env.production` phải có `MFA_BACKUP_CODE_PEPPER` **thật** trước khi deploy.
   Thiếu nó backend **không khởi động được** (fail-fast trong `app/config.py`).
   Sinh bằng: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   ⚠️ Đổi pepper về sau = vô hiệu MỌI backup code v2 đã phát.
2. Giữ `MFA_BACKUP_CODE_V2_WRITER_ENABLED=false`.
3. Deploy theo đúng §6 ở trên (build đủ NĂM ảnh, `up -d --wait` liệt kê service
   tường minh, nginx qua `scripts/nginx-apply.sh`).

Pha A lấy được gì, và KHÔNG lấy được gì — nói cho đúng:

| | Pha A (writer=false) | Pha B (writer=true) |
|---|---|---|
| TOTP sai / sai hình dạng | không chạm backup, **0 bcrypt** | như pha A |
| 10-hex sai | **vẫn quét tối đa 8 bcrypt** (rounds 12, ngoài event loop) | selector trượt ⇒ **0 bcrypt** |
| 10-hex đúng | quét tới khi khớp | đúng **1 bcrypt** |
| Đặt chỗ nguyên tử chặn trước mọi bcrypt | có | có |

Nói cách khác: pha A cắt được đường tốn kém nhất (mã TOTP gõ nhầm rơi xuống quét
backup) và hạ chi phí mỗi phép băm từ rounds 15 xuống 12, nhưng **quét tuyến
tính vẫn còn** cho mã 10-hex sai vì dữ liệu vẫn ở định dạng legacy `list[str]`
(`mfa_service.generate_backup_codes` khi cờ tắt) và reader legacy lặp từng hash.
Chỉ selector v2 ở pha B mới xoá hẳn phép quét ấy.

### Mốc rollback an toàn

Chỉ được sang pha B khi **mọi ảnh còn nằm trong tầm rollback đều đọc được v2** —
nghĩa là ảnh pha A đã chạy đủ lâu để không còn kế hoạch lùi qua nó. Kiểm bằng
tag ảnh đang giữ để rollback (§Rollback) và đối chiếu với commit đưa reader v2
lên.

### Pha B — bật writer v2

Đây là **thao tác production riêng, cần GO riêng**, vì nó đổi định dạng dữ liệu
được ghi ra.

```bash
# 0. BASELINE TRƯỚC — LƯU VÀO BIẾN, không chỉ in ra màn hình. Không có nó thì
#    "có 1 bản ghi v2" không phân biệt được "vừa sinh ra" với "đã có từ trước",
#    và bước 5 không có gì để trừ.
TRUOC=$(docker exec -i qlts-postgres-1 psql -U qlts -d qlts_production -t -A -F' ' <<'SQL'
SELECT count(*) FILTER (WHERE btrim(backup_codes_hashed) LIKE '[{%'),
       count(*) FILTER (WHERE btrim(backup_codes_hashed) LIKE '["%'),
       count(*) FILTER (WHERE mfa_enabled)
FROM "user";
SQL
)
read -r v2_truoc legacy_truoc mfa_truoc <<<"$TRUOC"
printf 'truoc: v2=%s legacy=%s mfa_bat=%s\n' "$v2_truoc" "$legacy_truoc" "$mfa_truoc"
[ -n "$v2_truoc" ] && [ -n "$legacy_truoc" ] && [ -n "$mfa_truoc" ] \
    || { echo "DUNG LAI: không đọc được baseline — đừng bật cờ khi chưa có mốc so."; exit 1; }

# 1. Sửa .env.production
#    MFA_BACKUP_CODE_V2_WRITER_ENABLED=true

# 2. DỰNG LẠI các service đọc Settings — `restart` KHÔNG nạp lại env_file;
#    biến được nướng vào container lúc TẠO.
#
#    ⚠️ PHẢI chặn lỗi tường minh. Không có `|| exit 1`, một lượt `up --wait`
#    hỏng (image thiếu, healthcheck không đạt, container chết ngay) vẫn để khối
#    chạy tiếp — và bước 3 sẽ đọc cờ trên những container CŨ còn sống, thấy
#    `true`, rồi đi thẳng tới bước phát mã v2. Đo được: Compose trả 42 mà khối
#    vẫn in `=true` cho cả ba và chạy tới baseline sau.
#
#    ⚠️ Lệnh dựng lại dưới đây cũng TẠO LẠI celery-worker (hạn dừng mặc định 10 s, KHÔNG ngừng
#    nhận việc trước). Sau bước 1 (sửa .env.production) và TRƯỚC lệnh này: làm bước 1–2 của
#    mục 6b (ngừng nhận việc + xác nhận). Pha B chỉ đổi env, ảnh không đổi, nên lệnh dưới
#    chính là việc tạo lại — đừng chạy bước 3 của 6b riêng. Nếu mã đã đổi so với bản đang
#    chạy thì đi đường deploy.sh trước. Xong thì kiểm `active_queues` như 6b.
#
#    `--no-build` (owner Q2, 06-12): pha B dùng ĐÚNG ảnh đang chạy, không dựng lại — dựng lại
#    cùng mã vẫn có thể ra image ID MỚI (cache build đã dọn, lớp nền đổi) ⇒ lệch marker ⇒ lần
#    deploy.sh kế tiếp DỪNG ở Step 3b. Thay cho bước build là các phép so image ID với dòng
#    của từng dịch vụ trong marker, cho CẢ BA dịch vụ, ngay TRƯỚC và ngay SAU lệnh dựng lại.
#    Lệch TRƯỚC ⇒ container đã bị thay ngoài đường deploy: KHÔNG dựng lại, đi đường deploy.sh.
#
#    TRƯỚC `up` phải so HAI thứ với marker (Codex rà mã L1b lượt 2): ảnh của container ĐANG
#    chạy, VÀ ảnh mà TAG Compose đang trỏ. `up --no-build` tạo container từ TAG, không từ ảnh
#    của container cũ. Tag là `qlts-<dịch vụ>:latest`: bốn dịch vụ ứng dụng chỉ khai `build:`
#    nên Compose đặt tên ảnh `<project>-<service>` (docker-compose.rollback.yml:24-25; :42/:46/:50
#    dùng đúng tên `qlts-backend` / `qlts-celery-worker` / `qlts-celery-beat`; deploy.sh:1484
#    gọi `qlts-<svc>:latest` là "tag DI ĐỘNG"; ADMISSION_DAILY_LOG.md:1514 ghi ảnh prod
#    `qlts-backend:latest`). deploy.sh build ở Step 4 và KHÔNG trả tag về
#    ảnh cũ khi dừng giữa chừng ⇒ một lượt dừng sau build (vd preflight 4b đỏ, cổng ngân sách
#    4c / 5) để lại container cũ KHỚP marker trong khi tag trỏ ảnh ỨNG VIÊN chưa qua cổng; pha
#    B mà không so tag sẽ đưa ảnh ấy lên (backend tự `alembic upgrade head` khi tạo container).
#    Lệch TAG ⇒ KHÔNG dựng lại, đi đường deploy.sh, báo owner.
#    Container `.Image` và tag `.Id` cùng là image ID `sha256:…` [PHẢI-ĐO trên VPS: một lần
#    `docker image inspect -f '{{.Id}}' qlts-backend:latest` cạnh dòng `backend` của marker].
MARKER=/opt/qlts-ops/rollback/last-deploy.marker      # marker Step 8c của deploy.sh
GHI_BE=$(awk -F'\t' '$1=="backend"{print $2}' "$MARKER")
GHI_WK=$(awk -F'\t' '$1=="celery-worker"{print $2}' "$MARKER")
GHI_BT=$(awk -F'\t' '$1=="celery-beat"{print $2}' "$MARKER")
TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
    || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
TRUOC_WK=$(docker inspect -f '{{.Image}}' qlts-celery-worker-1) \
    || { echo "DUNG LAI: không đọc được ảnh của celery-worker đang chạy."; exit 1; }
TRUOC_BT=$(docker inspect -f '{{.Image}}' qlts-celery-beat-1) \
    || { echo "DUNG LAI: không đọc được ảnh của celery-beat đang chạy."; exit 1; }
[ -n "$GHI_BE" ] && [ "$GHI_BE" = "$TRUOC_BE" ] \
    || { echo "DUNG LAI: ảnh backend đang chạy LỆCH marker — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
[ -n "$GHI_WK" ] && [ "$GHI_WK" = "$TRUOC_WK" ] \
    || { echo "DUNG LAI: ảnh celery-worker đang chạy LỆCH marker — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
[ -n "$GHI_BT" ] && [ "$GHI_BT" = "$TRUOC_BT" ] \
    || { echo "DUNG LAI: ảnh celery-beat đang chạy LỆCH marker — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
TAG_WK=$(docker image inspect -f '{{.Id}}' qlts-celery-worker:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-celery-worker:latest."; exit 1; }
TAG_BT=$(docker image inspect -f '{{.Id}}' qlts-celery-beat:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-celery-beat:latest."; exit 1; }
[ "$TAG_BE" = "$GHI_BE" ] \
    || { echo "DUNG LAI: tag qlts-backend:latest LỆCH marker (ảnh ứng viên của một lượt deploy dở?) — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
[ "$TAG_WK" = "$GHI_WK" ] \
    || { echo "DUNG LAI: tag qlts-celery-worker:latest LỆCH marker (ảnh ứng viên của một lượt deploy dở?) — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
[ "$TAG_BT" = "$GHI_BT" ] \
    || { echo "DUNG LAI: tag qlts-celery-beat:latest LỆCH marker (ảnh ứng viên của một lượt deploy dở?) — KHÔNG dựng lại; đi đường deploy.sh."; exit 1; }
docker compose -f docker-compose.yml --env-file .env.production --profile production \
    up -d --no-deps --no-build --wait backend celery-worker celery-beat \
    || { echo "DUNG LAI: up --wait hỏng — KHÔNG kiểm cờ trên container cũ."; exit 1; }
SAU_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
    || { echo "DUNG LAI: không đọc được ảnh của backend vừa dựng lại."; exit 1; }
SAU_WK=$(docker inspect -f '{{.Image}}' qlts-celery-worker-1) \
    || { echo "DUNG LAI: không đọc được ảnh của celery-worker vừa dựng lại."; exit 1; }
SAU_BT=$(docker inspect -f '{{.Image}}' qlts-celery-beat-1) \
    || { echo "DUNG LAI: không đọc được ảnh của celery-beat vừa dựng lại."; exit 1; }
[ "$SAU_BE" = "$GHI_BE" ] \
    || { echo "DUNG LAI: backend ĐÃ dựng lại nhưng ảnh LỆCH marker — ghi lại, báo owner, KHÔNG phát mã v2."; exit 1; }
[ "$SAU_WK" = "$GHI_WK" ] \
    || { echo "DUNG LAI: celery-worker ĐÃ dựng lại nhưng ảnh LỆCH marker — ghi lại, báo owner, KHÔNG phát mã v2."; exit 1; }
[ "$SAU_BT" = "$GHI_BT" ] \
    || { echo "DUNG LAI: celery-beat ĐÃ dựng lại nhưng ảnh LỆCH marker — ghi lại, báo owner, KHÔNG phát mã v2."; exit 1; }

# 3. KIỂM CỜ ĐÃ NƯỚNG VÀO CẢ BA container — không suy từ việc `up -d` trả 0.
#    Compose chỉ recreate service nào có model lệch; một service không recreate
#    sẽ giữ writer=false trong khi hai service kia đã bật. Hệ quả là ghi legacy
#    hay v2 tuỳ tiến trình nào phục vụ — lệch âm thầm, không log nào báo.
#
#    ⚠️ PHẢI so GIÁ TRỊ, không chỉ tìm TÊN BIẾN: `grep '^VAR='` khớp cả `=false`.
#    Và phải `exit 1` — một dòng chữ "DỪNG LẠI" không dừng được gì; người trực
#    dán cả khối vào terminal thì lệnh sau vẫn chạy tiếp.
loi=0
for c in qlts-backend-1 qlts-celery-worker-1 qlts-celery-beat-1; do
    # Lưu output THÔ rồi đếm trên đó. Đếm sau khi đã tách giá trị là sai:
    # command substitution xoá newline cuối, và `grep -c .` bỏ dòng RỖNG — nên
    # một container có CẢ `VAR=true` LẪN `VAR=` cho ra `gt=true, so_dong=1` và
    # LỌT. Đã đo đúng cặp giá trị ấy.
    env_tho=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c") \
        || { echo "DUNG LAI: không đọc được env của $c."; exit 1; }
    so_khai=$(printf '%s\n' "$env_tho" \
        | grep -c '^MFA_BACKUP_CODE_V2_WRITER_ENABLED=' || true)
    gt=$(printf '%s\n' "$env_tho" \
        | sed -n 's/^MFA_BACKUP_CODE_V2_WRITER_ENABLED=//p' | head -1)
    if [ "$so_khai" -ne 1 ]; then
        # 0 = container không có biến. >1 = khai TRÙNG, giá trị nào thắng là
        # tuỳ thứ tự nạp — không đoán, coi là hỏng.
        printf '%-24s THIEU/TRUNG (%s dòng khai)\n' "$c" "$so_khai"; loi=1
    elif [ "$gt" != "true" ]; then
        printf '%-24s = "%s" (phải là true)\n' "$c" "$gt"; loi=1
    else
        printf '%-24s = true\n' "$c"
    fi
done
[ "$loi" -eq 0 ] || { echo "DUNG LAI: cờ writer chưa đúng trên đủ ba container."; exit 1; }

# 4. Nghiệm thu bằng hành vi thật, không bằng exit code: cấp lại backup code cho
#    MỘT tài khoản thử, rồi kiểm bản ghi trong DB là list[dict] có khoá "v": 2.

# 5. BASELINE SAU — chạy LẠI đúng truy vấn ở bước 0 và so DELTA bằng máy.
#    Đọc hai bảng số bằng mắt là chỗ sai sót vào lúc 3 giờ sáng; ở đây để lệnh
#    tự kết luận. Kỳ vọng: v2 +1 · legacy −1 · mfa_bat không đổi.
SAU=$(docker exec -i qlts-postgres-1 psql -U qlts -d qlts_production -t -A -F' ' <<'SQL'
SELECT count(*) FILTER (WHERE btrim(backup_codes_hashed) LIKE '[{%'),
       count(*) FILTER (WHERE btrim(backup_codes_hashed) LIKE '["%'),
       count(*) FILTER (WHERE mfa_enabled)
FROM "user";
SQL
)
read -r v2_sau legacy_sau mfa_sau <<<"$SAU"
d_v2=$((v2_sau - v2_truoc)); d_legacy=$((legacy_sau - legacy_truoc)); d_mfa=$((mfa_sau - mfa_truoc))
printf 'delta: v2=%+d legacy=%+d mfa_bat=%+d\n' "$d_v2" "$d_legacy" "$d_mfa"
if [ "$d_v2" -ne 1 ] || [ "$d_legacy" -ne -1 ] || [ "$d_mfa" -ne 0 ]; then
    echo "DUNG LAI: delta khác (+1, -1, 0) — có đường ghi thứ hai, hoặc bước 4 chưa chạy."
    exit 1
fi
```

### Sau khi pha B đã phát mã

🔴 **CẤM rollback về ảnh trước reader-capable.** Ảnh đó sẽ ném lỗi khi gặp
`dict` trong danh sách, và mọi backup code v2 đã phát thành vô dụng.

**Thứ tự ưu tiên đường lùi — hai tiêu chí, không phải một:**

| Ưu tiên | Ảnh | Đọc v2 | Có bản vá race MFA (#576) |
|---|---|---|---|
| 1 | `…-811cdf17` **hoặc mới hơn** | ✅ | ✅ |
| 2 (chỉ khi bất khả kháng) | `…-e84e0cd8` | ✅ | ❌ **mở lại hai race** |
| ⛔ cấm | `…-953d6338` và cũ hơn | ❌ | ❌ |

Lùi về `e84e0cd8` là đổi một sự cố lấy hai lỗ đã vá ở #576 — TOTP replay và
`mfa_token` reuse, cả hai **fail-open khi Redis lỗi**. Nó vẫn nằm trong bảng vì
đọc được v2, nhưng chỉ dùng khi không còn ảnh nào mới hơn. Dù lùi tới đâu, đặt
lại `MFA_BACKUP_CODE_V2_WRITER_ENABLED=false` rồi dựng lại **cả ba** service và
kiểm cờ như bước 3 ở trên.

⇒ "Reader-capable" KHÔNG còn là tiêu chí đủ để chọn ảnh lùi. Phải hỏi thêm: ảnh
đó có mang bản vá bảo mật nào mà ta đang dựa vào không?

### Nếu buộc phải đổi pepper

Đổi `MFA_BACKUP_CODE_PEPPER` làm **mọi mã v2 đã phát thành vô dụng ngay lập
tức**: selector là `HMAC(pepper, code)`, không tính lại được từ hash đã lưu. Mã
legacy không ảnh hưởng (bcrypt thuần), nên thiệt hại đúng bằng tập người dùng đã
regenerate sau pha B.

Kế hoạch bắt buộc trước khi đổi:

1. **Đếm phạm vi** — ai đang giữ mã v2:
   `SELECT count(*) FROM "user" WHERE btrim(backup_codes_hashed) LIKE '[{%';`
2. **Thông báo trước** cho đúng tập ấy — sau khi đổi, mã in ra giấy của họ vô
   dụng mà không có thông báo lỗi nào nói rõ nguyên nhân.
3. **Đổi pepper + dựng lại ba service**, kiểm cờ như bước 3.
4. **Cấp lại mã** cho từng tài khoản trong tập đó (bản rõ chỉ hiện MỘT lần —
   không có đường phục hồi nếu người dùng không lưu).
5. **Nghiệm thu**: đếm lại v2, và với ít nhất một tài khoản, xác minh mã mới
   dùng được còn mã cũ thì không.

⚠️ Không có bước nào ở trên là tự động. Nếu chưa làm được bước 4 cho **toàn bộ**
tập ở bước 1 thì **đừng đổi pepper**.

---

## Server info

| Item | Value |
|------|-------|
| Host | qlts.tnpc.edu.vn |
| IP | VPS (check DNS) |
| OS | Ubuntu, kernel 6.8.0 |
| SSH user | root |
| SSH key | `~/.ssh/id_ed25519_qlts` |
| Repo path | `/opt/qlts` |
| DB name | `qlts_production` |
| DB user | `qlts` |
| Env file | `.env.production` |
| Timezone | Asia/Ho_Chi_Minh (+07) |
| SSL | Let's Encrypt, auto-renew via certbot |
