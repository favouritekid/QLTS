# Admission Production Replacement Runbook

**Version:** 1.0
**Last updated:** 2026-05-01
**Document type:** Operations runbook (KHÔNG phải spec nghiệp vụ).
**Source of truth cho spec:** `Documents/ADMISSION_REFACTOR_PLAN.md` v2.13.1.

---

## 1. Purpose

Build và test toàn bộ Admission refactor (full v2.13/v2.13.1 scope) trên môi trường local + staging clone của production. Khi pass migration rehearsal + E2E vận hành, **thay thế production một lần bằng cold cutover** trong maintenance window. Production hiện đang khóa Admission intake, không nhận hồ sơ mới — không có hot path live cần backward-compat staged rollout.

## 2. Source of Truth

| Topic | Document |
|---|---|
| Schema, migration, business rules, RBAC, IDOR, notification, state machine, FE contract, scoring engine, multi-NV, multi-round | `Documents/ADMISSION_REFACTOR_PLAN.md` v2.13.1 (4437 dòng) |
| Risk findings + 10 product decisions Q1-Q10 + P0/P1 blocker tracker | `Documents/ADMISSION_REFACTOR_RISK_REVIEW.md` |
| Daily progress tracker (task status, owner, branch/PR, blocker) | `Documents/ADMISSION_IMPLEMENTATION_TRACKER.md` |

**Event/pipeline projection source of truth = code, KHÔNG documentation** (matrix file `ADMISSION_MATRIX_MAPPING.md` đã archive vì stale 2026-01-15 lệch với code thật):
- `Backend_FastAPI/app/core/admission_event_mapping.py` — `ADMISSION_TO_LEAD_STATUS_MAP` + `ADMISSION_EVENT_PROJECTIONS` dict.
- `Backend_FastAPI/app/services/lead_admission_sync.py` — projection logic + sync function.
- `Backend_FastAPI/scripts/data/consultation_status_v3.csv` — lead consultation_status seed.
- `Backend_FastAPI/scripts/data/allowed_transitions_v3.csv` — allowed transitions seed.

Runbook này KHÔNG copy nội dung spec. Mọi câu hỏi về "schema field gì", "transition rule gì", "migration nội dung gì" → đọc PLAN. Mọi câu hỏi "event/status projection mapping" → đọc 4 file code trên.

## 3. Non-goals

Runbook này KHÔNG:
- Định nghĩa lại schema, business rules, migration contract, transition matrix, scoring engine, RBAC matrix.
- Liệt kê acceptance criteria per code task — đọc PLAN Phần 4 + RISK_REVIEW Phần 8 patches.
- Track P0 blocker progress — đọc RISK_REVIEW Phần 2.
- Quyết định product Q1-Q10 — đọc PLAN changelog v2.13 + RISK_REVIEW Phần 0. (Q11 đã resolved trong PLAN §3.3.g.1, không phải open decision nữa.)

## 3.5. Task 0 — Pre-implementation Prerequisites (BẮT BUỘC ship TRƯỚC staging rehearsal)

⚠️ **Runbook này giả định 5 infrastructure family dưới đã được implement trong code.** Verified codebase 2026-05-01: tất cả CHƯA TỒN TẠI. Phải ship trong implementation phase (sub-PR riêng) TRƯỚC khi bắt đầu staging rehearsal Phần 7. KHÔNG assume. T0-4 được tách thành 2 tracker row: T0-4a skeleton an toàn trước khi có outbox table, T0-4b worker thật sau B2 + M-1-19a.

| Task 0 | Why | Codebase evidence (CHƯA CÓ) | Acceptance |
|---|---|---|---|
| **T0-1: 2 env flag gates** trong `Backend_FastAPI/docker-entrypoint.sh`: `RUN_MIGRATIONS_ON_STARTUP` + `RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP` | Cold cutover yêu cầu manual `alembic upgrade head` + manual `sync_notification_rules` SAU migration + backfill (KHÔNG auto trên container start vì pre-migration state có thể chưa có notification_rule table hoặc chưa seed → script fail/race) | `docker-entrypoint.sh` auto chạy `alembic upgrade head` (line 4-5) + `python -m app.scripts.sync_notification_rules` (line 7-8), cả 2 không conditional | Entrypoint thêm 2 gate độc lập: `if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" != "false" ]; then alembic upgrade head; fi` + `if [ "${RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP:-true}" != "false" ]; then python -m app.scripts.sync_notification_rules; fi`. Default `true` cho routine deploy. Cutover set CẢ 2 = `false`. Defensive: chỉ exact lowercase `"false"` mới skip; mọi value khác (TRUE/FALSE/typo) chạy như cũ. |
| **T0-2: `ADMISSION_FROZEN` middleware** | Freeze admission write endpoints khi maintenance window | Grep zero match `ADMISSION_FROZEN` trong `app/config.py`, `app/middleware/`, `app/routers/admissions.py` | Settings field + middleware trả 503 cho POST/PUT/PATCH/DELETE trên tập tiền tố khai trong `FROZEN_PREFIXES` — **xem `app/middleware/admission_freeze.py`, ĐỪNG chép danh sách ra đây** (§6.2 giải thích vì sao: bản chép ba tiền tố đã để lọt 39 đường ghi `/api/v2/`). |
| **T0-3: Nginx admission block config** | Defense-in-depth với T0-2 backend middleware | `nginx/conf.d/default.conf.template` chỉ generic `/api/` proxy, zero conditional admission block | Khối `location ~` env-driven `${NGINX_ADMISSION_FROZEN}` trong `nginx/templates/default.conf.template`, dùng ĐÚNG tập tiền tố của T0-2 (`FROZEN_PREFIXES`); `scripts/test_nginx_admission_freeze.sh` rút danh sách từ middleware rồi đòi khối này khớp NGUYÊN VĂN. |
| **T0-4a: `dispatch_pending_outbox` skeleton task** | Register Celery beat safely before outbox table/model exists | `app/celery_app.py:108-150` zero match | Beat schedule entry 30s + task function exists, logs "outbox not yet active", returns early, KHÔNG query/insert/dispatch `NotificationOutbox`. Safe to ship before B2 + M-1-19a. |
| **T0-4b: `dispatch_pending_outbox` real worker wiring** | Worker drain outbox notification queue | `notification_outbox` table/model chưa tồn tại trước B2 + M-1-19a | Replace skeleton with 3-step claim/dispatch/finalize implementation per PLAN Phần 3.3.e. Gate: B2 + M-1-19a shipped first. |
| **T0-5: `POST /api/v2/admin/casbin/reload` endpoint** | Diagnostic / smoke reload sau seed deny rules direct DB. **Chỉ tác động 1 Gunicorn worker process — KHÔNG fleet-wide.** Cutover-correct reload là restart backend container (lifespan re-init enforcer ở mọi worker, xem §7.2 T+3:15). | `admin/roles.py` chỉ side-effect trong CRUD endpoint, zero dedicated reload endpoint | Admin-only endpoint (`Depends(require_admin)` + `@limiter.limit(ADMIN_WRITE)`) gọi `await enforcer.load_policy()` + return `{"success", "reloaded_at", "policy_count", "actor_id", "scope": "current_process"}` + audit log. Failure → 500 với same shape, enforcer giữ in-memory state cũ (no partial flush). |

**Gate**: Phần 9.3 production readiness checklist verify 5 infrastructure family trên (6 tracker row vì T0-4 split) shipped + tested trên staging trước Go decision.

## 4. Environment Strategy

```
Local dev          →   Staging (prod clone)   →   Production (cold cutover)
─────────────          ──────────────────         ──────────────────────
Full implementation    Migration rehearsal        Maintenance window
sub-PR work breakdown  E2E vận hành               replace whole system
unit + integration     2-pass idempotency         post-deploy soak 48h
test loop              cutover dry-run
```

**Local dev:**
- Branch: `feat/admission-full-cutover` (parent của sub-feature branches per workstream).
- DB: Postgres 16 local (Docker) clone từ production dump anonymized PII.
- Dev workflow: sub-PR → review → merge vào `feat/admission-full-cutover`. KHÔNG ship sub-PR riêng lẻ lên production.

**Staging (production clone):**
- DB clone full from production via `pg_dump -Fc`.
- Identical infra với production (Postgres 16, Redis 7, same OS, same Nginx config).
- Apply migration chain + backfill + E2E vận hành. Reset clone + re-apply lần 2 cho idempotency.

**Production:**
- Hiện đang freeze admission intake (per quyết định kinh doanh — không nhận hồ sơ mới giai đoạn refactor).
- Cold cutover trong maintenance window 4-6h replace whole image + DB schema.
- KHÔNG staged rollout, KHÔNG soak windows giữa phase.

## 5. Safe Production Backup

**MUST complete TRƯỚC freeze.** Không có backup verified = không cutover.

### 5.1. Database snapshot

⚠️ **TTY flag `-T` BẮT BUỘC** cho `docker compose exec` khi redirect binary stdout. KHÔNG có `-T` → TTY allocation chèn `\r\n` vào `pg_dump -Fc` binary stream → dump file corrupt, không restore được.

⚠️ **File location**: `>` redirect chạy ở **host shell** → file output ở host current directory. `pg_restore -l <file>` phải chạy **inside container** (vì cần đọc file đó qua tool postgres) → cần copy file vào container TRƯỚC khi verify, hoặc pipe qua stdin.

```bash
# Trên production HOST (không phải container)
DATE=$(date +%Y%m%d_%H%M%S)
DB_USER=${POSTGRES_USER:-qlts}
DB_NAME=${POSTGRES_DB:-qlts_production}

# pg_dump với -T disable TTY, output binary -Fc về host file
docker compose -f docker-compose.yml exec -T postgres pg_dump -U ${DB_USER} -Fc ${DB_NAME} > prod_${DATE}_pre_cutover.dump

# Verify file size + magic bytes (PGDMP header)
ls -la prod_${DATE}_pre_cutover.dump
file prod_${DATE}_pre_cutover.dump  # Expect: "PostgreSQL custom database dump"
head -c 5 prod_${DATE}_pre_cutover.dump | xxd  # Expect first bytes: 50 47 44 4d 50 (= PGDMP)

# Verify integrity qua pg_restore -l (list contents, không restore)
# Pipe file vào container stdin để pg_restore -l có thể đọc:
cat prod_${DATE}_pre_cutover.dump | docker compose -f docker-compose.yml exec -T postgres pg_restore -l | wc -l
# Expect: số > 0 (số TOC entry trong dump)

# Upload offsite (S3 hoặc cloud storage organization-approved)
aws s3 cp prod_${DATE}_pre_cutover.dump s3://qlts-backup/admission-cutover/
aws s3 ls s3://qlts-backup/admission-cutover/ | grep ${DATE}
```

### 5.2. Uploaded files / media backup

⚠️ **Paths verified codebase 2026-05-01** (`Backend_FastAPI/Dockerfile:44-49` + `docker-compose.yml:80-81, 116-117`):
- `/app/uploads` (Docker named volume `backend_uploads`) — admission documents, magic link attachments.
- `/app/app/static/uploads` (Docker named volume `backend_static_uploads`) — static uploads (avatars, documents).

KHÔNG có `/app/media`. Sử dụng đúng 2 path trên.

```bash
# Tar uploaded files INSIDE backend container (mount points đã có volume)
docker compose -f docker-compose.yml exec -T backend tar czf /tmp/uploads_${DATE}.tar.gz /app/uploads /app/app/static/uploads

# Copy archive từ container ra host
docker compose -f docker-compose.yml cp backend:/tmp/uploads_${DATE}.tar.gz ./

# Cleanup tmp file inside container
docker compose -f docker-compose.yml exec -T backend rm /tmp/uploads_${DATE}.tar.gz

# Verify archive size + structure
ls -la uploads_${DATE}.tar.gz
tar tzf uploads_${DATE}.tar.gz | head -10

# Upload offsite
aws s3 cp uploads_${DATE}.tar.gz s3://qlts-backup/admission-cutover/
```

**Alternative** (Docker volume backup direct, không cần backend container running):
```bash
docker run --rm -v backend_uploads:/data/uploads -v backend_static_uploads:/data/static_uploads \
    -v $(pwd):/backup alpine \
    tar czf /backup/uploads_${DATE}.tar.gz /data/uploads /data/static_uploads
```

### 5.3. Env / config backup

```bash
# .env files (KHÔNG commit secrets, copy ra offsite riêng)
cp .env env_backup_${DATE}.txt
cp Backend_FastAPI/.env backend_env_backup_${DATE}.txt
cp frontend/.env.local frontend_env_backup_${DATE}.txt
cp .env.production prod_env_backup_${DATE}.txt

# Nginx config
# Từ 12-08-2026 cấu hình nginx nằm ở `nginx/` và đi theo IMAGE (xem
# nginx/Dockerfile) — không còn `nginx/conf.d/` để sao lưu, và cũng không còn
# tệp render nào nằm ngoài git. Sao lưu ở đây chỉ để có bản chụp tại chỗ; nguồn
# chuẩn là git.
cp -r nginx/ nginx_backup_${DATE}/

# Docker compose
cp docker-compose.yml docker-compose_backup_${DATE}.yml
cp docker-compose.override.yml docker-compose_override_backup_${DATE}.yml

# Upload bundle offsite
tar czf config_backup_${DATE}.tar.gz env_backup_*.txt nginx_backup_${DATE}/ docker-compose_*_backup_${DATE}.yml
aws s3 cp config_backup_${DATE}.tar.gz s3://qlts-backup/admission-cutover/
```

### 5.4. Docker image tag backup

```bash
# BỐN ảnh, không phải hai. Compose đặt tên ảnh dựng được theo
# `<project>-<service>`, nên `celery-worker` và `celery-beat` có ảnh RIÊNG chứ
# không dùng chung ảnh của `backend` (kiểm: `docker images | grep qlts-celery`).
# Tag thiếu hai cái đó thì rollback sẽ lùi backend mà để worker ở phiên bản
# MỚI, chạy trên lược đồ CSDL đã lùi.
# Tag theo ID ẢNH CỦA CONTAINER ĐANG CHẠY, KHÔNG theo `:latest`.
# `qlts-<service>:latest` là một tag DI ĐỘNG: nó có thể đã trôi sang một bản
# build khác từ trước khi ta chạm vào. Tag từ nó nghĩa là tài sản rollback sai
# ngay lúc tạo ra, và không có gì phát hiện được điều đó về sau. `.Image` của
# container đang chạy là thứ duy nhất chắc chắn đúng "phiên bản đang phục vụ".
export QLTS_ROLLBACK_TAG=pre-admission-cutover-${DATE}
MANIFEST=rollback_manifest_${QLTS_ROLLBACK_TAG}.txt
: > "$MANIFEST"

# `set -e` phủ TRỌN khối, kể cả `docker push`. Đừng tắt nó giữa chừng: một lần
# push hỏng (hết hạn đăng nhập, sai repo, registry sập) mà bị nuốt thì tag chỉ
# tồn tại TRÊN CHÍNH MÁY NÀY — và preflight vẫn ĐẠT, vì `docker image inspect`
# thấy tag local nên không bao giờ thử `pull`. Cổng T-1d sẽ tuyên bố "sẵn sàng
# rollback" cho một tài sản sẽ bốc hơi ngay khi máy chủ mất hoặc bị prune.
set -e

# Ghi cả REVISION GIT — §8.1 Step 5 cần nó để khôi phục cây nginx chính xác.
printf '# git-rev\t%s\n' "$(git rev-parse HEAD)" >> "$MANIFEST"

for S in backend celery-worker celery-beat frontend; do
    CID=$(docker compose -f docker-compose.yml --env-file .env.production \
        --profile production ps -q "$S")
    [ -n "$CID" ] || { echo "KHONG THAY container dang chay cho '$S'"; exit 1; }
    IMG_ID=$(docker inspect -f '{{.Image}}' "$CID")
    docker tag "$IMG_ID" "qlts-${S}:${QLTS_ROLLBACK_TAG}"
    printf '%s\t%s\t%s\t%s\n' \
        "$S" "$CID" "$IMG_ID" "qlts-${S}:${QLTS_ROLLBACK_TAG}" >> "$MANIFEST"
done

# Từ đây rẽ HAI NHÁNH, và cả hai đều chạy được NGUYÊN KHỐI. Bản trước đặt
# `${QLTS_ROLLBACK_REGISTRY:?…}` ở mức khối, nên máy không có registry chết ngay
# tại dòng đó — dù chính tài liệu bảo "có thể dùng QLTS_ROLLBACK_LOCAL_ONLY=1".
# Người trực khi ấy phải tự hiểu mà bỏ qua một đoạn giữa. Một quy trình cứu hộ
# đòi đọc-hiểu-rồi-chọn-tay là quy trình sẽ sai vào lúc 3 giờ sáng.
QLTS_ROLLBACK_LOCAL_ONLY="${QLTS_ROLLBACK_LOCAL_ONLY:-0}"

if [ "$QLTS_ROLLBACK_LOCAL_ONLY" = "1" ]; then
    # RỦI RO ĐÃ KHAI: ảnh và bản kê chỉ nằm trên đĩa máy này. Mất máy, hỏng
    # đĩa, hay một lần `docker image prune` = KHÔNG còn đường lùi. Chỉ dùng khi
    # thật sự không có registry, và phải ghi vào biên bản cutover.
    echo "CANH BAO: QLTS_ROLLBACK_LOCAL_ONLY=1 — KHONG day anh ra ngoai may."
    echo "CANH BAO: mat may / prune = KHONG rollback duoc. Ghi vao bien ban."
else
    # Push registry — VẪN trong `set -e`. Hỏng ở đây là DỪNG, không phải ghi chú.
    #
    # REGISTRY phải khai TƯỜNG MINH. `docker push qlts-backend:<tag>` KHÔNG đẩy
    # vào kho của dự án: một ref không có namespace được Docker phân giải thành
    # `docker.io/library/qlts-backend` — không gian tên của các ảnh thư viện
    # chính thức, ta không sở hữu. Ref trỏ kho riêng bắt buộc có dạng
    # `namespace/repo` hoặc `registry/namespace/repo`.
    : "${QLTS_ROLLBACK_REGISTRY:?dat vd ghcr.io/favouritekid hoac <acct>.dkr.ecr.<region>.amazonaws.com/qlts}"

    for S in backend celery-worker celery-beat frontend; do
        REMOTE="${QLTS_ROLLBACK_REGISTRY}/qlts-${S}:${QLTS_ROLLBACK_TAG}"
        docker tag "qlts-${S}:${QLTS_ROLLBACK_TAG}" "$REMOTE"
        docker push "$REMOTE"
        # DIGEST là thứ duy nhất bất biến: tag ở xa có thể bị đẩy đè bởi ảnh
        # khác, digest thì không. Preflight KÉO ẢNH VỀ BẰNG chuỗi này (không
        # phải bằng tag), nên tag trôi mới thật sự thành chuyện không liên quan.
        #
        # Lọc theo đúng repo vừa push: `{{index .RepoDigests 0}}` lấy phần tử
        # ĐẦU, mà một ảnh từng được push vào nhiều repo sẽ có nhiều RepoDigests
        # — phần tử 0 khi ấy có thể là digest của repo KHÁC.
        DIGEST=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$REMOTE" \
            | grep "^${QLTS_ROLLBACK_REGISTRY}/qlts-${S}@" | head -1)
        [ -n "$DIGEST" ] || { echo "KHONG lay duoc digest cho $S sau khi push"; exit 1; }
        # thêm digest vào đúng dòng của service đó (cột 5)
        awk -F'\t' -v s="$S" -v d="$DIGEST" 'BEGIN{OFS="\t"} $1==s{$5=d} {print}' \
            "$MANIFEST" > "$MANIFEST.tmp" && mv "$MANIFEST.tmp" "$MANIFEST"
    done

    # Bản kê phải RA KHỎI MÁY — và bản RA KHỎI MÁY phải là bản HOÀN CHỈNH.
    #
    # Thứ tự dưới đây là bản chất chứ không phải khẩu vị. Bản nháp trước `cp`
    # TRƯỚC rồi mới `printf '# offsite'` vào bản local, nên tệp đưa lên S3 thiếu
    # đúng cái dòng mà preflight bắt buộc phải có: khôi phục bản kê từ S3 rồi
    # chạy preflight là tự đỏ. Đường lùi hỏng đúng vào lúc dùng tới nó.
    # Đích offsite khai qua BIẾN, không đóng cứng vào S3. Hai provider được hỗ
    # trợ, nhận diện theo hình dạng đường dẫn (`rollback-preflight.sh` dùng đúng
    # quy tắc này): `s3://…` ⇒ aws · `<remote>:<path>` ⇒ rclone.
    #
    # QLTS dùng rclone remote `gdrive-crypt:` — cùng remote mà cron backup CSDL
    # đã dùng và đã đo end-to-end. Chọn nó thay vì cài `aws` chỉ để chiều script:
    # thêm một CLI là thêm một thứ phải cài lại trên máy cứu hộ lúc 3 giờ sáng.
    OFFSITE_URL="${QLTS_OFFSITE_URL:-gdrive-crypt:qlts-rollback/config_backup_${DATE}_manifest.txt}"

    day_offsite() {   # $1 = tệp nguồn, $2 = đích
        case "$2" in
            s3://*) aws s3 cp "$1" "$2" ;;
            *://*)  echo "khong nhan ra dich offsite: $2"; return 1 ;;
            ?*:*)   rclone copyto "$1" "$2" ;;
            *)      echo "khong nhan ra dich offsite: $2"; return 1 ;;
        esac
    }
    lay_offsite() {   # $1 = nguồn, $2 = tệp đích
        case "$1" in
            s3://*) aws s3 cp "$1" "$2" ;;
            *://*)  echo "khong nhan ra nguon offsite: $1"; return 1 ;;
            # `copyto` chứ không `copy`: `copy` coi đích là THƯ MỤC nên tệp rơi
            # vào "$2/<tên gốc>", và mọi phép so sau đó trượt — trong khi lệnh
            # vẫn trả 0.
            ?*:*)   rclone copyto "$1" "$2" ;;
            *)      echo "khong nhan ra nguon offsite: $1"; return 1 ;;
        esac
    }

    printf '# offsite\t%s\n' "$OFFSITE_URL" >> "$MANIFEST"   # 1. hoàn chỉnh TRƯỚC
    cp "$MANIFEST" "config_backup_${DATE}_manifest.txt"      # 2. copy bản hoàn chỉnh
    sha256sum "config_backup_${DATE}_manifest.txt" | awk '{print $1}' \
        > "config_backup_${DATE}_manifest.txt.sha256"        # 3. checksum đi kèm
    day_offsite "config_backup_${DATE}_manifest.txt" "$OFFSITE_URL"
    day_offsite "config_backup_${DATE}_manifest.txt.sha256" "${OFFSITE_URL}.sha256"

    # 4. Tải NGƯỢC về và so NỘI DUNG. Lệnh upload trả 0 KHÔNG chứng minh object
    #    đọc lại được — quyền, KMS, lifecycle, sai bucket, hay (với rclone) một
    #    remote crypt mà máy này không giải mã nổi, đều chỉ lộ ra ở đây.
    lay_offsite "$OFFSITE_URL" "${MANIFEST}.offsite-check"
    cmp -s "${MANIFEST}.offsite-check" "$MANIFEST" \
        || { echo "ban ke offsite KHAC ban local — DUNG LAI"; exit 1; }
    rm -f "${MANIFEST}.offsite-check"
fi
set +e

cat "$MANIFEST"    # git-rev · offsite · service · CID · image ID · reference · digest

# Diễn tập NGAY tại T-1d bằng ĐÚNG script mà rollback sẽ chạy.
# `docker-compose.rollback.yml` đã có sẵn trong repo — KHÔNG sinh ad-hoc.
#
# Truyền CẢ cờ local-only xuống. Bản trước chỉ truyền tag, nên ở chế độ
# local-only preflight vẫn đi hỏi registry và đỏ — trừ khi người trực nhớ tự
# `export`. "Nhớ tự export" không phải một cơ chế.
QLTS_ROLLBACK_LOCAL_ONLY="$QLTS_ROLLBACK_LOCAL_ONLY" \
    QLTS_ROLLBACK_TAG="$QLTS_ROLLBACK_TAG" \
    bash scripts/rollback-preflight.sh

# LOGOUT sau khi đã tạo xong thế hệ mới — SAU preflight, không phải trước.
#
# Preflight non-local phải hỏi registry, nên logout sớm là tự làm đỏ chính phép
# kiểm mình vừa cần chạy.
#
# Bước TẠO thế hệ mới cần `write:packages`; rollback về sau chỉ cần
# `read:packages`. Đừng để token quyền GHI nằm lại trên máy chủ sau khi xong —
# nó ở dạng base64 KHÔNG mã hoá trong $HOME/.docker/config.json.
if [ "$QLTS_ROLLBACK_LOCAL_ONLY" != "1" ]; then
    docker logout "${QLTS_ROLLBACK_REGISTRY%%/*}"
fi
# Nó fail-closed ở cả năm ca: thiếu manifest · manifest thiếu service · ảnh
# không lấy được · tag đã trôi sang ID khác · service còn `build:`.
# Không ĐẠT ở đây = KHÔNG có đường lùi = KHÔNG cutover.
```

### 5.5. Restore rehearsal (BẮT BUỘC trước cutover)

⚠️ **File location mismatch fix**: `pg_restore` chạy **inside container** nhưng dump file ở **host** (do Phần 5.1 redirect). Phải pipe qua stdin hoặc copy vào container TRƯỚC.

```bash
# Trên staging env (KHÔNG phải production)
DB_USER=${POSTGRES_USER:-qlts}
STAGING_DB=qlts_staging  # hoặc tên DB staging tương ứng

# Step 1: Đúng lệnh của §8.1 Step 3, chỉ khác tên CSDL
BAN_SAO=prod_${DATE}_pre_cutover.dump
START_TIME=$(date +%s)
DAU=khoi-phuc-$(date +%s%N)
( set -o pipefail
  { echo 'SET client_min_messages = warning; SET lock_timeout = 60000; BEGIN; DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
    case "$BAN_SAO" in
        *.dump) docker compose -f docker-compose.yml --env-file .env.production exec -T postgres pg_restore -f - --no-owner --no-acl < "$BAN_SAO" ;;
        *.sql) [[ "$(tail -n 10 "$BAN_SAO")" == *"PostgreSQL database dump complete"* ]] && cat "$BAN_SAO" ;;
        *) echo "không nhận loại tệp này" >&2; false ;;
    esac && echo "COMMENT ON DATABASE \"${STAGING_DB}\" IS '$DAU'; COMMIT;"
  } | docker compose -f docker-compose.yml --env-file .env.production exec -T -e PGAPPNAME="$DAU" postgres psql -X -q -v ON_ERROR_STOP=1 \
        -U ${DB_USER} -d ${STAGING_DB} > /dev/null
) || { echo "KHÔI PHỤC ĐỎ: chưa đạt thì chưa được cutover"; exit 1; }
END_TIME=$(date +%s)
RESTORE_TIME=$((END_TIME - START_TIME))

# Step 2: Verify count match production qua psql trực tiếp (ổn định hơn Python ad-hoc)
docker compose -f docker-compose.yml exec -T postgres psql -U ${DB_USER} -d ${STAGING_DB} <<'SQL'
SELECT 'lead' AS table_name, COUNT(*) AS row_count FROM lead
UNION ALL
SELECT 'admission_profile', COUNT(*) FROM admission_profile
UNION ALL
SELECT 'admission_path', COUNT(*) FROM admission_path
UNION ALL
SELECT 'admission_confirmation_token', COUNT(*) FROM admission_confirmation_token
UNION ALL
SELECT 'payment', COUNT(*) FROM payment;
SQL

# Step 3: Document restore time + counts
echo "Restore time: ${RESTORE_TIME}s" >> backup_rehearsal_log_${DATE}.md
echo "Restore date: $(date)" >> backup_rehearsal_log_${DATE}.md
```

**Acceptance gate (BẮT BUỘC pass trước cutover)**:
- [ ] Restore complete với exit code 0 (không có ERROR trong stderr).
- [ ] Restore time documented (cho window estimate cutover Phần 7.2).
- [ ] Row count 5 critical table match production exactly.
- [ ] Smoke query: `SELECT * FROM admission_profile LIMIT 1` trả 1 row có dữ liệu.

Nếu restore fail bất kỳ step → **KHÔNG cutover**. Investigate root cause.

## 6. Production Freeze Plan

### 6.1. Khóa Admission intake

⚠️ **Pydantic BaseSettings load env 1 lần module-level → BẮT BUỘC DỰNG LẠI container** (`up -d`, KHÔNG phải `restart` — `restart` không đọc lại `env_file`) để pickup `ADMISSION_FROZEN=true`. KHÔNG có hot-reload runtime mechanism mặc định. Nếu cần zero-downtime reload, T0-2 phải implement Redis-backed config + cache invalidate (không khuyến nghị cho cutover scope).

```bash
# Backend env — BẮT BUỘC dựng lại container sau khi set (KHÔNG phải `restart`:
# `env_file` chỉ được đọc lúc container được TẠO — xem §6.1b, đã đo hai chiều).
# Edit .env.production:
#   ADMISSION_FROZEN=true
# Đổi ENV, KHÔNG đổi ẢNH: `--no-build` + so TAG Compose với ảnh backend ĐANG chạy TRƯỚC `up`
# (owner Q2, 07-12 — lý do ở §6.1b "Vì sao `--no-build` + so TAG"). Lệch ⇒ DỪNG, không dựng lại.
TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
    || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
[ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ] \
    || { echo "DUNG LAI: tag qlts-backend:latest LỆCH ảnh backend đang chạy (ảnh ứng viên của một lượt deploy dở?) — dựng lại sẽ ĐỔI ẢNH. KHÔNG dựng lại; báo owner."; exit 1; }
docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --no-deps --no-build --wait backend
docker compose -f docker-compose.yml --env-file .env.production --profile production ps backend

# Verify middleware active — PHẢI đủ bốn loại; v1 KHÔNG đại diện cho v2:
#   cần gạt từng hở đúng ở v2 trong khi v1 vẫn chặn đúng, nên một cặp v1 xanh
#   chứng minh được rất ít.
curl -X POST http://localhost:8000/api/admissions/test-endpoint            # 503  (v1 ghi)
curl -X POST http://localhost:8000/api/v2/admissions/1/choices             # 503  (v2 ghi)
curl -X POST http://localhost:8000/api/v2/admin/rounds/1/extend            # 503  (v2, path KHÔNG chứa "admission")
curl -X GET  http://localhost:8000/api/admissions/                         # KHÁC 503 (đọc vẫn đi)
curl -X POST http://localhost:8000/api/v2/admin/casbin/reload              # KHÁC 503 (ngoài miền, không được khoá)

# Nginx env (T0-3): xem §6.1b "Cần gạt đóng băng — quy trình DUY NHẤT" ngay
# dưới đây. TUYỆT ĐỐI không dùng `nginx -s reload` hay `docker compose restart
# nginx`: cả hai đều KHÔNG bật được cần gạt, mà vẫn in ra ba dòng xanh.
```

**Quan trọng**: dựng lại backend mất ~10-30s, có downtime ngắn. Nếu cần zero-downtime → escalate scope T0-2 implement Redis-backed config (out of scope runbook hiện tại).

### 6.1b. Cần gạt đóng băng — quy trình DUY NHẤT

> **Đây là nơi duy nhất mô tả cách bật/tắt cần gạt.** §7.2 T+0:15 và §8 Step 1 /
> Step 6 đều trỏ về đây. Trước 13-08-2026 mỗi chỗ tự chép một biến thể, và cả
> ba biến thể đều đã CHẾT mà vẫn in ra màu xanh.

**Vì sao ba lệnh quen thuộc đều không dùng được:**

| Lệnh | Kết quả thật |
|---|---|
| `envsubst … > nginx/conf.d/default.conf` | đường vào không còn tồn tại; `>` vẫn cắt cụt một tệp mà **không container nào mount** |
| `nginx -s reload` | tiến trình đang chạy nạp lại đúng bản render **CŨ của chính nó**; `nginx -t` vẫn "syntax is ok", reload vẫn exit 0 |
| `docker compose restart nginx` | `restart` tái dùng biến môi trường đã nướng vào container, **không đọc lại** `.env.production` |
| `docker compose restart backend` | **Cùng một lỗi, ở tầng backend.** `ADMISSION_FROZEN` vào container qua `env_file`, mà `env_file` chỉ được đọc lúc container được TẠO. Đã đo hai chiều trên một stack tối giản: sửa tệp env rồi `restart` ⇒ container y nguyên, biến vẫn `false`; `up -d` ⇒ container MỚI, biến thành `true`. Nên cả hai tầng của cần gạt (nginx và backend) đều câm nếu dùng `restart`. |

Vì `up -d` chỉ dựng lại khi cấu hình đã đổi thật, nó **không** phải `--force-recreate`: đổi
`.env.production` thì nó recreate, không đổi gì thì nó là no-op. `--wait` để lệnh chỉ trả về
khi container mới đã `healthy`.

**Vì sao `--no-build` + so TAG trước `up`** (owner Q2, 07-12-2026). Cần gạt chỉ đổi ENV, không
được đổi ẢNH. `up` thiếu `--no-build` có thể DỰNG ảnh mới từ cây làm việc. Có `--no-build` thì
Compose tạo container từ TAG `qlts-backend:latest`, KHÔNG từ ảnh của container đang chạy: bốn
dịch vụ ứng dụng chỉ khai `build:`, không `image:` (`docker-compose.yml:156`/`:217`/`:283`/`:322`) nên ảnh mang tên
`<project>-<service>` (`docker-compose.rollback.yml:24-25`, `:42`/`:46`/`:50`/`:54`), và
`scripts/deploy.sh:1484` gọi `qlts-<svc>:latest` là "tag DI ĐỘNG". Một lượt `deploy.sh` dừng sau
Step 4 (build) để lại tag trỏ ẢNH ỨNG VIÊN chưa qua G3 trong khi container vẫn chạy ảnh cũ — gạt
cần đúng lúc ấy là đưa ảnh ứng viên lên (backend tự `alembic upgrade head` khi tạo container), không
log nào báo. Nên TRƯỚC `up`: image ID của tag PHẢI bằng image ID của container đang chạy, lệch ⇒
DỪNG, không dựng lại, báo owner. Sau khi lùi (§8.1) container chạy ảnh CŨ còn `:latest` vẫn là ảnh
MỚI ⇒ phép so ĐỎ đúng lúc: mở băng sau lùi là `rollback-up.sh apply --no-deps` (§8.1 Step 7).
Khoá tĩnh: `test_b27_xv_up_ung_dung_go_tay_phai_no_build_va_so_tag`
(`Backend_FastAPI/tests/unit/test_rollback_asset_contract.py`) — mọi `up` gõ tay chạm backend /
celery / frontend trong tài liệu vận hành phải có `--no-build` VÀ phép so chặn này, cùng khối.
[PHẢI-ĐO trên VPS]: Compose làm gì khi tag THIẾU (`--no-build` + ảnh vắng: đổ, hay tự `pull`?) và
khi tag LỆCH ảnh container (dựng lại theo tag) — hiện SUY theo tài liệu Compose, chưa đo; `.Id`
của tag và `.Image` của container cùng định dạng `sha256:…` (cùng [PHẢI-ĐO] với GUIDE MFA pha B).

Cờ được `envsubst` bake vào bản render lúc container **khởi động**, không đọc lúc chạy. Nên cách duy nhất là để Compose **tạo container mới** với biến mới.

> 🔴 **`-f docker-compose.yml` là BẮT BUỘC ở mọi lệnh production.** Thiếu nó, Compose tự nạp
> `docker-compose.override.yml` — tệp override của DEV. Đã đo trong worktree này: cùng một
> lệnh `--env-file .env.production --profile production config`, bản thiếu `-f` cho backend
> `command = uvicorn app.main:app --reload` và `APP_ENV = development`, kèm `env_file:
> ./Backend_FastAPI/.env` và bind-mount mã nguồn; bản có `-f` cho `command = None`,
> `APP_ENV = None`. Trên máy chưa có `Backend_FastAPI/.env` thì lệnh đổ — ồn ào nhưng vô
> hại. Trên máy CÓ tệp đó, nó **dựng cấu hình development trên production** và không báo gì.
> `test_lenh_compose_phai_ghim_docker_compose_yml` khoá bất biến này cho cả runbook,
> `PRODUCTION_DEPLOY_GUIDE.md` và các script chạm production.

```bash
# 1. Sửa .env.production:
#      ADMISSION_FROZEN=true
#      NGINX_ADMISSION_FROZEN=true
#    Chỉ đúng chuỗi thường `true` mới bật. Guard entrypoint
#    (nginx/docker-entrypoint.d/10-qlts-kiem-bien.sh) TỪ CHỐI mọi giá trị khác,
#    nên một cú gõ nhầm (TRUE, 1, "true ") thành container không lên — thấy
#    ngay — thay vì một cần gạt câm mà ai cũng tưởng đã đóng.

# 2. Áp. `nginx-apply.sh` dựng một container candidate, đo hành vi thật của nó
#    (TLS + SNI thật, route backend, route frontend), CHỈ KHI ĐẠT mới thay
#    container đang phục vụ. Cấu hình hỏng ⇒ dừng lại, last-good vẫn chạy.
#
#    BUILD TRƯỚC — `nginx-apply.sh` KHÔNG tự build. Cấu hình nginx đi theo
#    IMAGE (`nginx/Dockerfile` COPY `templates/`) và service ghim tag cố định
#    `qlts-nginx:local`, nên `up -d` KHÔNG dựng lại khi tag ấy đã tồn tại. Cây
#    `nginx/` đã khác ảnh đang chạy ⇒ candidate đo ảnh CŨ, `up -d` cũng áp ảnh
#    CŨ, và script vẫn báo ĐẠT. Chuỗi đúng: COPY → build → up; Compose recreate
#    vì IMAGE ID đổi, không phải vì thấy tệp nguồn đổi.
#    Cây đang ở đúng SHA đang chạy thì build là cache hit — cùng image ID, `up
#    -d` no-op thật, nên dòng này rẻ. ⚠️ Nhưng nó build từ CÂY LÀM VIỆC: cây đã
#    trôi khỏi SHA đang chạy thì nó đưa luôn phần trôi ấy lên, giữa lúc đóng
#    băng.
#
#    Nên cổng dưới đây là LỆNH CHẶN, không phải lời nhắc "soi git status".
#    `git status` chỉ IN ra; người trực lúc 2 giờ sáng đọc lướt nó đúng như đọc
#    lướt mọi dòng log khác, và một cổng nối bằng `&&` thì cũng chỉ in ra.
#
#    HAI phép kiểm, không phải một, vì chúng thấy hai thứ KHÁC nhau:
#      * `git diff --quiet HEAD` thấy tệp ĐƯỢC THEO DÕI bị sửa/xoá (so với HEAD
#        chứ không phải `git diff` trần: bản trần bỏ qua phần đã `git add`);
#      * `git ls-files --others` thấy tệp UNTRACKED — thứ `git diff` KHÔNG BAO
#        GIỜ thấy mà `COPY templates/` trong `nginx/Dockerfile` thì CÓ. Đây
#        đúng là đường một tệp render tay lọt được vào image production.
#    CỐ Ý không dùng `--exclude-standard`: `.gitignore` có `nginx-test.env` và
#    `nginx-test-certs/` không neo đường dẫn, nên chúng khớp cả dưới `nginx/` —
#    một tệp như thế vừa vô hình với `git diff`, vừa vô hình với
#    `--exclude-standard`, mà `COPY` vẫn nhặt. Đo trên cây sạch: cả hai biến thể
#    đều trả về RỖNG, nên bản ngặt hơn không ồn thêm.
#    `docker-compose.yml` nằm trong cổng vì nó quyết định build context và tag
#    `qlts-nginx:local`; nó trôi thì `build nginx` dựng ra một thứ khác hẳn.
#
#    Break-glass — thao tác owner CÓ CHỦ ĐÍCH, không phải lối thoát mặc định:
#    biến RIÊNG `QLTS_BUILD_NGINX_CAY_BAN`, gõ tay từng lần, KHÔNG đặt trong
#    script và không export vào hồ sơ shell. Nó in một khối cảnh báo lớn kèm
#    đúng những gì đang bẩn, để dòng ấy nằm lại trong log ca trực.
if [ "${QLTS_BUILD_NGINX_CAY_BAN:-}" = "toi-chap-nhan-anh-khong-khop-commit" ]; then
    echo "=============================================================="
    echo "== BREAK-GLASS: cổng cây sạch ĐÃ BỊ BỎ QUA. Ảnh nginx sắp"
    echo "== dựng KHÔNG tương ứng commit nào. Ghi ai bật và vì sao."
    echo "=============================================================="
    git status --porcelain -- nginx/ docker-compose.yml
else
    git diff --quiet HEAD -- nginx/ docker-compose.yml || { echo "CÂY BẨN ở nginx/ hoặc docker-compose.yml — build sẽ đưa phần trôi ấy lên production. DỪNG."; git status --porcelain -- nginx/ docker-compose.yml; exit 1; }
    [ -z "$(git ls-files --others -- nginx/)" ] || { echo "nginx/ còn tệp UNTRACKED — git diff không thấy chúng, COPY thì có. DỪNG."; git ls-files --others -- nginx/; exit 1; }
fi
set -a && source .env.production && set +a
#    Backend: đổi ENV, KHÔNG đổi ẢNH — `--no-build` + so TAG Compose với ảnh đang chạy TRƯỚC
#    `up` (xem "Vì sao `--no-build` + so TAG" ở trên). Lệch ⇒ DỪNG, không dựng lại.
TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
    || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
[ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ] \
    || { echo "DUNG LAI: tag qlts-backend:latest LỆCH ảnh backend đang chạy (ảnh ứng viên của một lượt deploy dở?) — dựng lại sẽ ĐỔI ẢNH. KHÔNG dựng lại; báo owner."; exit 1; }
docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --no-deps --no-build --wait backend
docker compose -f docker-compose.yml --env-file .env.production --profile production build nginx
bash scripts/nginx-apply.sh "$DOMAIN"

# 3. CHỨNG MINH bằng request thật. Không dòng log nào được tính là bằng chứng.
curl -s -o /dev/null -w 'POST v1 admissions   -> %{http_code}\n' -X POST "https://$DOMAIN/api/admissions/"
#    PHẢI 503
curl -s -o /dev/null -w 'POST v2 choices       -> %{http_code}\n' -X POST "https://$DOMAIN/api/v2/admissions/1/choices"
#    PHẢI 503 — v1 xanh KHÔNG chứng minh v2 đóng; đây đúng chỗ từng hở ở CẢ HAI tầng
curl -s -o /dev/null -w 'POST v2 rounds/extend -> %{http_code}\n' -X POST "https://$DOMAIN/api/v2/admin/rounds/1/extend"
#    PHẢI 503 — tiền tố không mang chữ "admission"
curl -s -o /dev/null -w 'POST casbin/reload    -> %{http_code}\n' -X POST "https://$DOMAIN/api/v2/admin/casbin/reload"
#    PHẢI KHÁC 503 — ngoài miền tuyển sinh, cửa sổ đóng băng không được khoá

curl -s -o /dev/null -w 'GET  admissions -> %{http_code}\n' "https://$DOMAIN/api/admissions/"
#    KHÔNG được 503 — đọc vẫn phải mở để còn soi dữ liệu

curl -s -o /dev/null -w 'POST payments   -> %{http_code}\n' -X POST "https://$DOMAIN/api/payments/"
#    KHÔNG được 503 — ngoài phạm vi đóng băng
```

**Mở băng** = đúng ba bước trên với `false`, và phép chứng minh đảo lại: `POST /api/admissions/` phải **thôi** trả 503 (401/422 tuỳ payload đều được — điều cần thấy là nó đã đi tới backend).

Cặp 200 ↔ 503 này có ca chạy thật trong `tests-e2e/nginx-packaging/` (mục "Cần gạt đóng băng"), chạy trên stack cô lập nên diễn tập được mà không đụng prod.

### 6.1c. Khoá nginx–máy chủ của kết nối tức thời (`SOCKET_PROXY_KEY`, gói S-IP)

**Nó là gì.** Một dòng `SOCKET_PROXY_KEY=<khoá>` trong `/opt/qlts/.env.production`. nginx gửi khoá ở
`location /socket.io/` (header `X-QLTS-Proxy-Key`, cùng `X-Real-IP $remote_addr`); backend chỉ tin địa chỉ người
dùng của lượt bắt tay socket khi khoá khớp (`Backend_FastAPI/app/core/client_ip.py`). Thiếu / sai khoá ⇒ mọi kết nối
dùng chung MỘT bộ đếm giới hạn (`socket_rate_limit:untrusted-proxy`) — không ai tự chọn được bộ đếm, nhưng giới hạn
theo người dùng mất tác dụng. HTTP KHÔNG đòi khoá; đường HTTP giữ nguyên, trừ MỘT ngoại lệ có chủ ý: `X-Real-IP`
khác rỗng mà KHÔNG phải một địa chỉ IP hợp lệ thì bị bỏ qua, lùi xuống chặng đầu `X-Forwarded-For` → đầu kia TCP (bản
trước gói dùng nguyên chuỗi ấy làm địa chỉ). Chỉ lộ khi không có nginx đứng trước — qua nginx, `X-Real-IP` luôn bị ghi đè
bằng `$remote_addr`. Owner chốt 17-12-2026 ("giữ bản mới, ghi ngoại lệ", Q2 của
`QUYET-DINH-OWNER-SAU-CODEX-MA-S-SD-S-IP-2026-12-17.md`); lý do đầy đủ ở docstring `get_client_ip`.

**Luật.** ≥ 64 ký tự hex thường `[0-9a-f]`, không ký tự nào khác (không dấu cách thừa). Backend (validator `Settings`)
và nginx (guard `nginx/docker-entrypoint.d/10-qlts-kiem-bien.sh` mục 4) dùng CÙNG luật. Ai đọc: backend qua `env_file`;
nginx qua `x-nginx-env` của `docker-compose.yml`. Cả hai chỉ đọc lúc container được TẠO.

**Thiếu khoá ở production (owner chọn phương án A):** `deploy.sh` Step 4b (preflight, ảnh mới, TRƯỚC `pg_dump`) DỪNG
và chỉ in tên biến; nginx mới TỪ CHỐI khởi động ⇒ `nginx-apply.sh` dừng, container đang phục vụ vẫn chạy. Backend đang
chạy thì KHÔNG bao giờ từ chối khởi động vì thiếu khoá. Step 4b cũng DỪNG khi `APP_ENV` thiếu hoặc khác đúng chuỗi
`production` (Codex K4, owner chốt 17-12-2026) — thiếu dòng ấy thì `Settings` mặc định `development` và mọi phép kiểm
production tự tắt. Phép kiểm khoá KHÔNG phụ thuộc `APP_ENV`: thiếu cả hai dòng ⇒ cùng một lượt báo cả hai lý do.

Đầu ra của lệnh preflight (TOÀN BỘ — kể cả các dòng `INFO [config.py]: …` mà `app/config.py` tự in lúc nạp, vì cả hai
cùng vào log Deploy của kho PUBLIC) tuân một luật (Codex lượt 2, owner chốt Q1 17-12-2026): lý do thất bại chỉ nói "thiếu /
khác production"; giá trị `APP_ENV` thuộc `production` / `development` / `test` thì được in nguyên (như `APP_ENV=production`
ở dòng ĐẠT); giá trị LẠ thì chỉ in MỘT chuỗi cố định `<APP_ENV ngoai tap chuan - khong in>` — không giá trị, không độ dài,
không ký tự nào của nó; `SOCKET_PROXY_KEY` thì KHÔNG BAO GIỜ in. Phần này do `app_env_for_log` (`app/config.py`) giữ, khoá bằng
các ca `test_l2_…` trong `tests/unit/test_deploy_startup_gates.py`.

**CẤM in khoá — ở mọi bước:** không `cat` / `grep` ra dòng khoá, không `set -x`, không `printenv`, không `docker compose
… config` không cờ (in cấu hình đã nội suy = giải mật), không đọc `.Config.Env` của `docker inspect`, không in độ dài.
Không chạy `docker inspect` TRẦN (không `-f` / `--format`) trên container backend hay nginx: bản in đầy đủ có
`Config.Env`, tức có khoá — mọi lệnh `docker inspect` / `docker image inspect` trong RUNBOOK này đều mang `-f` /
`--format` chỉ đọc một trường không phải môi trường (`.Id`, `.Image`, `.RepoDigests`). Chỉ in SỐ: số dòng, đúng / sai
định dạng.

**GO-K — ghi khoá lần đầu** (owner GO RIÊNG, TRƯỚC đợt phát hành có gói S-IP; agent không tự chạy). Không tạo lại
container nào ở bước này: container đang chạy không đọc lại env, ảnh cũ bỏ qua biến lạ.

```bash
set -euo pipefail; cd /opt/qlts; umask 077
awk -F= '$1=="SOCKET_PROXY_KEY"{n++} END{print "so_dong_truoc=" n+0}' .env.production
# so_dong_truoc PHẢI = 0; khác 0 ⇒ DỪNG, đi đường "Xoay khoá" bên dưới.
B=".env.production.bak-$(date -u +%Y%m%dT%H%M%SZ)"; cp -p .env.production "$B"
cmp -s .env.production "$B" && echo "sao_luu_khop=1" || { echo "sao_luu_khop=0"; exit 1; }
[ -z "$(tail -c1 .env.production)" ] || printf '\n' >> .env.production
printf 'SOCKET_PROXY_KEY=%s\n' "$(openssl rand -hex 32)" >> .env.production
awk -F= '$1=="SOCKET_PROXY_KEY"{n++; ok=($2 ~ /^[0-9a-f]+$/ && length($2) >= 64)} END{print "so_dong_sau=" n+0; print "dinh_dang_dung=" ok+0}' .env.production
stat -c 'quyen_tep=%a' .env.production
```

- Hợp lệ ⇔ `so_dong_truoc=0`, `sao_luu_khop=1`, `so_dong_sau=1`, `dinh_dang_dung=1`, `quyen_tep` bằng trước khi ghi.
- Khoá sinh BÊN TRONG thay thế lệnh nối thẳng vào `printf` (lệnh dựng sẵn của bash) ⇒ giá trị không thành tham số tiến
  trình, không vào lịch sử shell. Bản sao lưu chứa bí mật như tệp gốc; xoá nó là GO riêng.

**Phát hành — MỘT đợt** (backend + nginx cùng lúc): GO-K → GO deploy (`deploy.sh` qua `deploy.yml` như mọi lần; Step 4b
kiểm định dạng và sự có mặt của khoá trên ảnh mới; Step 8 dựng lại backend; Step 8b `nginx-apply.sh` dựng candidate CÓ
khoá, đo, rồi mới thay) → GO hậu kiểm (bên dưới). Quãng Step 8 → 8b: backend mới + nginx cũ ⇒ bộ đếm chung + cảnh báo
`socket.proxy_proof_untrusted` lý do `missing` — đúng dự đoán; hậu kiểm tính từ SAU Step 8b.

**Lùi.** Mọi thứ tự lùi đều an toàn (không tổ hợp nginx cũ / mới × backend cũ / mới nào để người dùng tự chọn bộ đếm):
lùi ứng dụng theo §8.1, lùi nginx theo §8.1 Step 5b, không điều cấm trình tự nào. Khoá ở lại `.env.production` sau khi
lùi: vô hại (ảnh cũ bỏ qua biến lạ, nginx cũ không dùng nó).

**Xoay khoá** (khi nghi lộ, hoặc khi owner muốn; mỗi bước một GO):

1. Sao lưu như GO-K (`cp -p` + `cmp`).
2. Đọc → biến đổi → ghi tệp tạm → `mv` (không `sed -i` mù trên tệp bí mật). Khoá mới đi qua MÔI TRƯỜNG của `awk`,
   không qua tham số (`/proc/<pid>/cmdline` ai cũng đọc được):

   ```bash
   K="$(openssl rand -hex 32)" awk -F= '$1=="SOCKET_PROXY_KEY"{print "SOCKET_PROXY_KEY=" ENVIRON["K"]; n++; next} {print} END{if (n != 1) exit 3}' .env.production > .env.production.tmp && chmod --reference=.env.production .env.production.tmp && mv .env.production.tmp .env.production
   ```

3. Kiểm số dòng / định dạng như GO-K; chạy preflight trên ảnh đang chạy:

   ```bash
   docker compose -f docker-compose.yml --env-file .env.production --profile production run --rm --no-deps --entrypoint python backend -m scripts.preflight_config
   ```

4. Ghi lại ID container backend TRƯỚC (`docker inspect -f '{{.Id}}' qlts-backend-1`), rồi chạy NGUYÊN khối "2. Áp"
   của §6.1b (cổng cây sạch → so TAG → dựng lại backend `--no-build --no-deps` → `build nginx` → `nginx-apply.sh`) —
   KHÔNG sửa gì trong khối ấy: đổi khoá là đổi ENV, đúng loại thay đổi khối ấy được viết cho. KHÔNG dùng lệnh "khởi
   động lại" container (env chỉ đọc lúc TẠO).
5. Đo ID container backend SAU: PHẢI KHÁC trước. Bằng nhau ⇒ backend chưa nạp khoá mới ⇒ DỪNG, báo owner.
6. Quãng giữa lúc backend và nginx nhận khoá mới: khoá lệch ⇒ bộ đếm chung (như trước gói), không mở lỗ. Hậu kiểm sau
   bước 4 hơn 60 giây. Không làm "nhận hai khoá cùng lúc": quãng lệch chỉ vài phút.

**Hậu kiểm** (chỉ ĐỌC, chỉ in số / 0-1, cần GO). Sau mốc Step 8b (hoặc bước 4 xoay khoá) hơn 60 giây — TTL bộ đếm —
đo ít nhất ba lần cách nhau:

```bash
cd /opt/qlts
docker compose -f docker-compose.yml --env-file .env.production --profile production exec -T redis redis-cli -n 1 EXISTS socket_rate_limit:untrusted-proxy </dev/null
#    PHẢI 0 — khác 0: có lượt bắt tay không đủ bằng chứng (khoá lệch / nginx cũ)
docker compose -f docker-compose.yml --env-file .env.production --profile production exec -T redis redis-cli -n 1 EXISTS socket_rate_limit:127.0.0.1 </dev/null
#    PHẢI 0 — khác 0: backend CŨ còn chạy (đếm theo địa chỉ cố định)
docker compose -f docker-compose.yml --env-file .env.production --profile production exec -T redis redis-cli -n 1 --scan --pattern 'socket_rate_limit:*' </dev/null | wc -l
#    PHẢI ≥ 1 trong giờ hành chính (0 lúc vắng người là bình thường; đo lại trong giờ)
docker exec "$(docker compose -f docker-compose.yml --env-file .env.production --profile production ps -q nginx)" awk '/proxy_set_header X-QLTS-Proxy-Key "[0-9a-f]+";/{n++} END{print "nginx_dong_khoa=" n+0}' /etc/nginx/conf.d/default.conf
#    PHẢI 1 — bản render đang phục vụ có đúng MỘT dòng khoá thật (chỉ in SỐ, không in dòng)
```

- Có kiểm soát (GO riêng): owner mở từ hai mạng ⇒ số khoá ≥ 2; từ ngoài gửi một lượt kèm `X-Real-IP: 203.0.113.77` và
  một lượt kèm `X-Forwarded-For: 198.51.100.7` ⇒ `EXISTS` hai khoá `socket_rate_limit:<địa chỉ ấy>` đều = 0.
- Phụ (log backend, chỉ ĐẾM): `socket.proxy_proof_untrusted` từ sau Step 8b = 0. Giới hạn: cảnh báo MỘT lần mỗi lý do
  mỗi tiến trình — tiến trình đã cảnh báo `missing` trong quãng 8 → 8b sẽ im nếu lỗi tái diễn ⇒ số này KHÔNG đủ để kết
  luận; bằng chứng là các dòng Redis ở trên.
- Tắt máy con (gói S-SD, cùng đợt): đếm `socket.shutdown_cut_done` và `socket.shutdown_cut_timeout` trong log backend
  quanh lượt dựng lại; `timeout` > 0 ⇒ báo owner (lượt cắt quá hạn, máy con thoát mà chưa rút khỏi tập).

### 6.2. Read-only allowed endpoints

T0-2 middleware filter theo HTTP method, KHÔNG hard-code path list. Method matrix:

| Method | Path prefix | Behavior khi `ADMISSION_FROZEN=true` |
|---|---|---|
| GET / HEAD / OPTIONS | 10 tiền tố trong `FROZEN_PREFIXES` (xem `Backend_FastAPI/app/middleware/admission_freeze.py`) | **Allowed** — view profiles/paths/criteria/documents |
| POST/PUT/PATCH/DELETE | 98 đường ghi tuyển sinh trong `ADMISSION_WRITE_ROUTES`, trải trên 10 tiền tố ấy | **503 Service Unavailable** với JSON body `{detail, code: "ADMISSION_FROZEN", frozen_prefix}` |
| POST | `/api/admissions/confirm/{token}` (magic link consume) | **503** — block candidate consume token trong window |

⚠️ **ĐỪNG chép danh sách tiền tố vào tài liệu này.** Bản trước ghim ba tiền tố
kèm chú thích *"verified-from-code trên `feat/admission-full-cutover` HEAD
`2c57e5d6`"* — đúng lúc viết, rồi các router `/api/v2/` ra đời và không ai rà
lại. Cả middleware, khối `location` của nginx, harness `scripts/`, lẫn mục
nghiệm thu ở đây đều tụt hậu **cùng lúc**, nên không nguồn nào phát hiện được
nguồn nào. Kết quả: **39 đường ghi `/api/v2/` không bị đóng băng ở CẢ HAI tầng**
(đo bằng HTTP thật; xem `tests-e2e/admission-freeze/README.md`).

Nguồn chuẩn duy nhất là bốn khai báo trong
`Backend_FastAPI/app/middleware/admission_freeze.py`:

| Khai báo | Ý nghĩa |
|---|---|
| `ADMISSION_ROUTER_MODULES` | 11 module SỞ HỮU miền tuyển sinh |
| `NON_ADMISSION_ROUTER_MODULES` | 49 module còn lại có route ghi — **thế giới đóng** |
| `FROZEN_PREFIXES` | 10 tiền tố hai tầng dùng để chặn |
| `ADMISSION_WRITE_ROUTES` | 98 cặp `(method, path)` đã rà |

Phân loại là **thế giới đóng**: mọi module có route ghi phải thuộc đúng một
trong hai tập đầu. Router mới chưa phân loại ⇒ CI ĐỎ. Không có bước này thì một
router ở tiền tố mới (`admissions_v3` → `/api/v3/admissions`) lọt qua mọi phép
kiểm còn lại — đúng hình dạng đã sinh ra sự cố v2.

Phạm vi bị chặn, theo miền chứ không theo chuỗi trong path:
- Profile mutation (create/update/delete)
- Status transition (approve/reject/confirm/withdraw/override/…)
- Document upload + reset; nguyện vọng, minh chứng ưu tiên, KV override (v2)
- Magic link issue/consume + token verification (v1 và v2)
- Path/config admin CRUD; quota, subject-group config, đợt tuyển sinh (v2)
- Cấu hình đối tượng/khu vực ưu tiên theo năm (v2)
- Public storefront submit endpoints

**KHÔNG** chặn `/api/v2/admin` nói chung: casbin, system-config, vn-school,
vn-locality không thuộc tuyển sinh và phải chạy bình thường trong cửa sổ đóng
băng. Ranh giới này có ca kiểm riêng (`test_khong_hut_nham_route_ngoai_mien_tuyen_sinh`).

**Nghiệm thu T0-2/T0-3** — bằng request thật, không bằng đọc hằng số:

| Phép đo | Cách chạy | Kết quả cần |
|---|---|---|
| Unit + cổng chống trôi | `tests/middleware/test_admission_freeze.py` (nằm trong lát **Tier 4**) | 144 passed cho RIÊNG tệp này — **không** phải tổng Tier 4; tổng Tier 4 phải TĂNG đúng 144 so với lượt ngay trước |
| Smoke backend trực tiếp | `bash tests-e2e/admission-freeze/run-smoke-backend.sh` | 0/21 lệch, cả BẬT lẫn TẮT, kèm dòng xác nhận cô lập |
| Smoke qua nginx | `tests-e2e/admission-freeze/smoke-nginx.sh` | 0/20 lệch, cả BẬT lẫn TẮT |
| Harness render/syntax/regex | `scripts/test_nginx_admission_freeze.sh` | 59 PASS, 0 FAIL |

Hai script smoke **fail-closed**. Chúng từ chối đo khi:

- `DATABASE_URL`/`REDIS_URL` không khớp **nguyên văn** hai DSN sentinel — không
  parse, không thử kết nối: một CSDL thật đang tạm dừng cũng "không kết nối
  được", nên phép thử kết nối chứng minh sai;
- `ADMISSION_FROZEN` không thuộc {`true`,`false`} — để thiếu thì smoke xanh mà
  chẳng đo gì về trạng thái đóng băng;
- container còn **interface nào ngoài loopback**, hoặc không liệt kê được
  interface (đây mới là phép đo thật của `--network none`; hỏi DNS tên dịch vụ
  KHÔNG phải, vì bridge mặc định cũng không phân giải chúng);
- trích khối nginx ra rỗng hoặc quá dài do CRLF;
- `envsubst` nuốt mất `$request_method`.

### 6.3. Module không liên quan vẫn chạy

KHÔNG khóa: Lead module (CRUD), Finance (payment view), Dashboard, KPI reports, User management, Casbin policy admin.

### 6.4. Thông báo vận hành

| Thời điểm | Audience | Channel | Message |
|---|---|---|---|
| T-7d | All staff + Admin/Officer | Email | "Maintenance window scheduled ${DATE} ${HH:MM_START} → ${HH:MM_END}. Admission intake sẽ khóa toàn bộ. Detail attached." |
| T-3d | Admin/Officer | In-app banner | "Hệ thống tuyển sinh sẽ bảo trì lớn ngày ${DATE}." |
| T-1d | Candidate (active leads) | Email + Zalo | "Hệ thống nâng cấp ngày ${DATE}. Hồ sơ sẽ được xử lý sau bảo trì." |
| T-1h | All | Slack #ops + in-app | "Maintenance starting in 1 hour." |
| T+0 | All | Slack #ops + in-app banner | "Maintenance đã bắt đầu. Admission frozen." |
| T+end | All | All channels | "Maintenance complete. Admission unlocked." |

## 7. Cutover Sequence

### 7.1. Preflight checklist (T-1d → T-0)

- [ ] Backup verified offsite (Phần 5.5 PASS).
- [ ] Staging migration rehearsal 2 lần PASS (idempotency).
- [ ] E2E vận hành smoke test PASS toàn bộ flow trên staging.
- [ ] Casbin matrix 4 role × 14 action PASS.
- [ ] Sign-off 7 stakeholder (Phần 10).
- [ ] Rollback playbook tested (Phần 8).
- [ ] Maintenance window communicated 7d trước.
- [ ] Standby team confirmed: 2 BE + 1 FE + 1 DBA + 1 Ops + 1 QA.
- [ ] Profile creation flow per PLAN §3.3.g.1 implemented (Q11 resolved): officer/admin tạo Lead → system auto-create draft AdmissionProfile + issue submit token (TTL 7d) → candidate click link submit.
- [ ] Image tag pre-cutover saved (Phần 5.4).
- [ ] Migration apply time documented từ rehearsal (estimate cho window timing).

### 7.2. Cutover steps (target window 4-6h)

> **🚨 Self-update caveat — pre-stage `deploy.sh` before invoking** (lesson
> from 2026-05-07 cutover ship):
>
> When `scripts/deploy.sh` changes ship via main, invoking
> `./scripts/deploy.sh` directly on prod runs the **OLD** logic — bash
> loads the script into memory at invocation, then Step 2 `git pull
> origin main` updates the file on disk but the in-memory copy stays
> OLD. Any new flag (e.g. `COLD_CUTOVER` detection added in Hotfix #4)
> only takes effect from the **SECOND** invocation onwards.
>
> **Mitigation**: pre-stage updated script before invoking:
>
> ```bash
> ssh prod && cd /opt/qlts
> git fetch origin && git checkout main && git pull --ff-only origin main
> cp scripts/deploy.sh /tmp/deploy_NEW.sh && chmod +x /tmp/deploy_NEW.sh
> COLD_CUTOVER=true /tmp/deploy_NEW.sh
> ```
>
> The `/tmp` copy is loaded into bash memory; Step 2's git pull updates
> the on-disk script but our running invocation already loaded the NEW
> logic. See `scripts/deploy.sh` Self-update caveat header for full
> rationale.

```
T+0:00   Communicate freeze (email + Slack + in-app banner)
T+0:15   Edit .env.production: ADMISSION_FROZEN=true + NGINX_ADMISSION_FROZEN=true
         Apply + Verify: theo §6.1b "Cần gạt đóng băng — quy trình DUY NHẤT"
           git diff --quiet HEAD -- nginx/ docker-compose.yml || { echo "CÂY BẨN — DỪNG"; git status --porcelain -- nginx/ docker-compose.yml; exit 1; }
           [ -z "$(git ls-files --others -- nginx/)" ] || { echo "nginx/ còn tệp UNTRACKED — DỪNG"; git ls-files --others -- nginx/; exit 1; }
           set -a && source .env.production && set +a
           TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
               || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
           TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
               || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
           [ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ] \
               || { echo "DUNG LAI: tag qlts-backend:latest LỆCH ảnh backend đang chạy — dựng lại sẽ ĐỔI ẢNH. KHÔNG dựng lại; báo owner."; exit 1; }
           docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --no-deps --no-build --wait backend
           docker compose -f docker-compose.yml --env-file .env.production --profile production build nginx
           bash scripts/nginx-apply.sh "$DOMAIN"
         # TRUOC_BE / TAG_BE / phép so + `--no-build`: cần gạt đổi ENV, KHÔNG đổi ẢNH
         # (§6.1b "Vì sao `--no-build` + so TAG"). Ảnh MỚI chỉ lên ở T+1:00 qua
         # deploy.sh; lỡ build sẵn ảnh mới trước T+0:15 thì tag đã trỏ ảnh ấy ⇒
         # phép so DỪNG — đúng: đóng băng không được kéo ảnh mới lên trước migration.
         # Hai dòng đầu là CỔNG CHẶN của §6.1b, không phải lời nhắc: `build
         # nginx` dựng từ CÂY LÀM VIỆC, nên cây trôi là phần trôi lên thẳng
         # production giữa cửa sổ đóng băng. `git status` chỉ IN ra nên không
         # dùng được làm cổng; break-glass có chủ đích thì xem §6.1b.
         # `build nginx` KHÔNG được bỏ: cấu hình nginx đi theo image và service
         # ghim tag `qlts-nginx:local`, nên `up -d` dùng lại ảnh CŨ nếu tag đã
         # có. `nginx-apply.sh` không tự build — bỏ bước này thì candidate đo
         # ảnh cũ và script vẫn báo ĐẠT (§6.1b).
         # KHÔNG dùng envsubst trên host / nginx -s reload / restart nginx —
         # cả ba đều KHÔNG bật được cần gạt mà vẫn in ra màu xanh (§6.1b).
         Verify BẮT BUỘC: curl POST /api/admissions/ → 503, và GET → khác 503
T+0:30   Final pg_dump + uploads tar + config backup → upload S3 + integrity verify
T+1:00   Deploy backend image MỚI với 3 env flag = false:
           RUN_MIGRATIONS_ON_STARTUP=false
           RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP=false
           RUN_CASBIN_LOAD_ON_STARTUP=false
         (per RISK_REVIEW OG-1 + B1 cold-cutover gate: tách Alembic + notification rule
          sync + Casbin policy load khỏi container startup cho cutover.
          Lý do skip sync rules: pre-migration state có thể chưa có notification_rule table hoặc chưa seed
          12 ADMISSION_* DB rows → script fail/race. Manual run ở T+3:30 sau migration + DB seed.
          Lý do skip Casbin load: 4-field auth_model.conf trên image mới yêu cầu casbin_rule.v3
          được backfill 'allow' cho 210 row legacy + 6 deny row accountant đã seed; nếu lifespan load
          policy trước khi migration phase1_19b chạy → enforcer.enforce() raise
          RuntimeError("invalid policy size") trên mọi request. Manual reload qua container restart
          ở T+3:15 sau migration backfill.)
         Verify: container start → KHÔNG chạy alembic, KHÔNG chạy sync_notification_rules,
                 KHÔNG load Casbin policy, chỉ uvicorn ready (log "Skipping..." cho cả 3 gate).
T+1:30   Manual run Alembic chain:
           docker compose -f docker-compose.yml exec backend alembic upgrade head
         Stream log realtime; checkpoint mỗi migration step.
         Time tracking — nếu một migration > 5 phút unexpected → pause, investigate.
         Estimate full chain ~30-60 phút (data backfill heavy).
T+3:00   Manual run backfill scripts theo PLAN Phần 4 + 5b:
           - status_history initial (1 row/profile + 5 scattered scalar)
           - selected_subject_group_id decision tree 3 rule
           - GPA backfill từ academic_history JSON (length-bounded regex)
           - graduation_year backfill
           - Casbin v3='allow' + seed deny rules accountant
T+3:15   **Restart backend container** để fleet-wide reload Casbin enforcer
         (T0-5 endpoint reload chỉ tác động 1 Gunicorn worker — KHÔNG đủ
          cho multi-worker production; cần lifespan re-load mọi worker).
         Giữ 2 cutover env flags để tránh re-trigger auto-migration / sync,
         FLIP RUN_CASBIN_LOAD_ON_STARTUP về true (hoặc unset) cho lifespan
         load_policy() đọc casbin_rule đã backfill ở T+3:00:
           RUN_MIGRATIONS_ON_STARTUP=false
           RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP=false
           RUN_CASBIN_LOAD_ON_STARTUP=true   # ← B1: bật lại load để enforcer pickup 4-field rule
         # Đổi ENV, KHÔNG đổi ẢNH (§6.1b "Vì sao `--no-build` + so TAG"): container phải
         # là ảnh deploy.sh đưa lên ở T+1:00 — tag lệch ⇒ DỪNG.
           TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
               || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
           TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
               || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
           [ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ] \
               || { echo "DUNG LAI: tag qlts-backend:latest LỆCH ảnh backend đang chạy — dựng lại sẽ ĐỔI ẢNH. KHÔNG dựng lại; báo owner."; exit 1; }
           docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --no-deps --no-build --wait backend
         Verify mọi worker:
           - `docker compose -f docker-compose.yml --profile production logs backend --tail=50` — kiểm
             tra log lifespan boot success từ ALL Gunicorn workers (≥2 dòng
             "✅ Casbin AsyncEnforcer initialized and policies loaded.").
           - 4 role × 14 action smoke matrix qua Casbin (Phần 7.3 smoke có
             cover) hoặc curl `/api/v2/admin/casbin/reload` chỉ để diagnostic
             cho worker đang nhận request — KHÔNG dùng làm cơ chế reload chính.
T+3:30   Manual run sync notification rules:
           docker compose -f docker-compose.yml exec backend python -m app.scripts.sync_notification_rules
         Verify: 12 ADMISSION_* event có DB rule row.
T+3:45   Deploy frontend image MỚI (Next.js standalone container restart)
         KHÔNG có CDN purge — verify browser cache header `Cache-Control: no-cache, no-store`.
T+4:00   Deploy celery worker + celery beat images (new schedule với dispatch_pending_outbox 30s)
         Verify: celery beat schedule includes new task; worker registered.
T+4:15   Smoke tests (Phần 7.3)
T+4:45   Set ADMISSION_FROZEN=false + Nginx reload bỏ admission block
T+5:00   Communicate unlock (email + Slack + in-app banner)
T+5:15   Monitor handoff to oncall (Phần 9)
T+24h    Switch backend env back CẢ 3 flag về true (hoặc unset) cho future routine deploy:
           RUN_MIGRATIONS_ON_STARTUP=true (or unset)
           RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP=true (or unset)
           RUN_CASBIN_LOAD_ON_STARTUP=true (or unset)
         (cutover behavior chỉ áp dụng 1 lần; routine deploy phục hồi auto migration + auto sync
          + auto Casbin load như trước)
```

### 7.3. Smoke tests (T+4:15 — T+4:45)

Reference PLAN Phần 6 test strategy + RISK_REVIEW Phần 6 E2E checklist.

**Critical journeys (top-down):**
1. Officer/admin tạo Lead → system auto-create draft AdmissionProfile + issue submit token (per PLAN §3.3.g.1) → candidate click magic link submit → status `submitted`.
2. Officer claim → `reviewing` → admin publish-result → `result_published` → system distribute → `admitted`/`waitlisted`/`rejected`.
3. Candidate magic link confirm → `confirmed`. System enroll → `enrolled` + Student row created.
4. Casbin matrix: accountant call any 14 admission action → 403.
5. Multi-NV (per PLAN scope): profile có 3 NV → engine compute 3 eligibility → admin xem result.
6. Outbox worker: backlog = 0 sau 60s post bulk publish 100 profile.
7. Lead pipeline projection: `Lead.consultation_status_id` update đúng cho mọi 14 status.
8. Frontend: 14 status badge render đúng + typed `available_actions` button rendering correct.

**Acceptance**: 8 critical PASS toàn bộ. Nếu fail bất kỳ → STOP, không unlock; trigger rollback (Phần 8).

## 8. Rollback Strategy

### 8.1. Default rollback

Dữ liệu không hỏng và migration của bản mới chỉ THÊM ⇒ xem §8.5 trước: đủ ba điều kiện ở đó thì lùi nhanh hơn và không mất phần nhập sau lần sao lưu.

```
Default = restore DB snapshot + old images + old env/config
Estimate recovery: 1-2h
```

```bash
# Step 0: GIỮ KHOÁ DEPLOY tới hết §8.1, Step 8 mới nhả. `rollback-up.sh`, `nginx-apply.sh` và `pg_restore` không tự giữ khoá
# nào: thiếu dòng này thì một lượt deploy, hay `rollback-keep-data.sh` của §8.5, đổi container đồng thời được. Shell đang giữ khoá
# mà chạy lại dòng này thì khoá giữ nguyên. Đổi ý sang §8.5 thì chạy `exec 9>&-` trước.
# Shell này thoát là khoá nhả. Mở shell mới thì chạy dòng này trước mọi lệnh khác, và coi như chưa đo gì: lượt khác có thể đã chen vào.
# Chưa khôi phục CSDL thì làm lại từ Step 1. Khôi phục rồi thì chạy lệnh mà Step 3 in ra: nó trả lời `xong` mới làm tiếp từ bước dở. Trả
# lời khác, hay không còn lệnh ấy, thì báo owner.
{ [ /proc/self/fd/9 -ef /run/lock/qlts-deploy.lock ] || exec 9>>/run/lock/qlts-deploy.lock; } && flock -n 9 || { echo "Khoá deploy đang bận: có lượt deploy hoặc đổi bản khác đang chạy. Chờ nó xong — DỪNG"; exit 1; }
# Khoá rảnh chưa nói được là không còn migration nào chạy: lượt deploy bị giết thì lệnh alembic của nó vẫn chạy tiếp trong container riêng.
CON_CHAY=$(docker ps --filter label=com.docker.compose.oneoff=True --filter label=com.docker.compose.service=backend --format '{{.Names}}: {{.Command}}, {{.RunningFor}}') \
    && [ -z "$CON_CHAY" ] || { echo "Không hỏi được Docker, hoặc backend còn lệnh chạy một lần, có thể là migration: $CON_CHAY. Chờ nó xong rồi làm lại — DỪNG"; exit 1; }

# Step 1: Re-freeze admission (block writes during rollback window)
# Edit .env.production: ADMISSION_FROZEN=true + NGINX_ADMISSION_FROZEN=true
# Rồi theo §6.1b — quy trình DUY NHẤT. Đây là thời điểm TỆ NHẤT để cần gạt câm:
# đang trong cửa sổ rollback, ai cũng tin ghi đã bị chặn.
#
# `build nginx` là BƯỚC CỦA §6.1b, không phải thứ thêm cho đẹp: `nginx-apply.sh`
# không tự build, service ghim tag `qlts-nginx:local`, nên `up -d` dùng lại ảnh
# CŨ khi tag đã có. Ở ĐÂY cây vẫn đang là bản MỚI (cây `nginx/` chỉ được đưa về
# $PRE_SHA ở Step 5), nên build này trùng đúng ảnh đang chạy — cache hit, cùng
# image ID, không đưa gì lạ lên. Nó chỉ bảo đảm ảnh được đo = ảnh dựng từ cây.
#
# Cổng cây sạch của §6.1b áp NGUYÊN VẸN ở đây, và ở ĐÂY nó so với `HEAD`: chưa
# có `git checkout` nào chạy, cây PHẢI còn là đúng bản vừa deploy. (Từ Step 5
# trở đi phép so đổi sang `$PRE_SHA` — hai luồng, hai phép so, xem Step 5.)
git diff --quiet HEAD -- nginx/ docker-compose.yml || { echo "CÂY BẨN ở nginx/ hoặc docker-compose.yml — DỪNG"; git status --porcelain -- nginx/ docker-compose.yml; exit 1; }
[ -z "$(git ls-files --others -- nginx/)" ] || { echo "nginx/ còn tệp UNTRACKED — DỪNG"; git ls-files --others -- nginx/; exit 1; }
set -a && source .env.production && set +a
# Backend: đổi ENV, KHÔNG đổi ẢNH (§6.1b "Vì sao `--no-build` + so TAG"). Ở ĐÂY chưa lùi gì
# nên container và tag `:latest` PHẢI là cùng ảnh vừa deploy; lệch ⇒ DỪNG, không dựng lại.
TRUOC_BE=$(docker inspect -f '{{.Image}}' qlts-backend-1) \
    || { echo "DUNG LAI: không đọc được ảnh của backend đang chạy."; exit 1; }
TAG_BE=$(docker image inspect -f '{{.Id}}' qlts-backend:latest) \
    || { echo "DUNG LAI: không đọc được tag qlts-backend:latest."; exit 1; }
[ -n "$TRUOC_BE" ] && [ "$TAG_BE" = "$TRUOC_BE" ] \
    || { echo "DUNG LAI: tag qlts-backend:latest LỆCH ảnh backend đang chạy — dựng lại sẽ ĐỔI ẢNH. KHÔNG dựng lại; báo owner."; exit 1; }
# `up` đỏ thì vẫn đi tiếp: bản đang lùi có thể chính là bản không lên nổi. Dòng cuối ra 503 là không còn ghi mới từ ngoài vào, đủ cho cửa
# sổ lùi. Nó KHÔNG nói tầng chặn trong backend đã đóng: nginx đóng một mình cũng ra 503.
docker compose -f docker-compose.yml --env-file .env.production --profile production up -d --no-deps --no-build --wait backend
docker compose -f docker-compose.yml --env-file .env.production --profile production build nginx
bash scripts/nginx-apply.sh "$DOMAIN"
curl -s -o /dev/null -w 'POST admissions -> %{http_code}\n' -X POST "https://$DOMAIN/api/admissions/"   # PHẢI 503

# Step 2: KIỂM TÀI SẢN ROLLBACK — TRƯỚC KHI CHẠM VÀO CSDL
#
# Thứ tự này là toàn bộ vấn đề. Bản trước khôi phục CSDL ở Step 2 rồi mới đi
# tìm ảnh cũ ở Step 3. Nếu ảnh không còn (registry đã dọn, tag đã trôi, máy đã
# prune) thì lúc phát hiện ra, bước khôi phục đã xoá và nạp lại lược đồ
# CŨ trong khi mã đang chạy vẫn là mã MỚI — không tiến được, không lùi được.
#
# Script fail-closed ở cả năm ca; `docker pull ... || echo` của bản trước thì
# KHÔNG: nó trả exit 0, in ra chữ "DỪNG LẠI" rồi chạy tiếp.
export QLTS_ROLLBACK_TAG=pre-admission-cutover-${DATE}   # tag đã ghi ở §5.4

# Step 2a: ĐĂNG NHẬP REGISTRY TRƯỚC KHI CHẠY PREFLIGHT
#
# Package rollback của QLTS là PRIVATE trên GHCR. Chưa xác thực thì
# `docker manifest inspect` báo "không phân giải được" cho MỌI digest — kể cả
# ảnh còn nguyên vẹn. Preflight sẽ đỏ, và người trực lúc 3 giờ sáng rất dễ đọc
# cái đỏ đó thành "mất đường lùi" rồi quyết định sai.
#
# Quy trình vận hành CỐ Ý logout sau mỗi lần dùng: token nằm base64 KHÔNG mã hoá
# trong $HOME/.docker/config.json. Nên trạng thái BÌNH THƯỜNG của máy chủ là
# CHƯA đăng nhập, và bước này là bắt buộc chứ không phải tuỳ tình huống.
#
# Scope chỉ cần `read:packages` — rollback chỉ ĐỌC ảnh. `write:packages` chỉ cần
# khi TẠO thế hệ mới ở §5.4. Cấp đúng quyền tối thiểu cho việc đang làm.
#
# `read -rs` không hiện ký tự, và giá trị KHÔNG vào ~/.bash_history vì nó không
# nằm trong dòng lệnh. Đừng `export PAT=...` rồi `echo $PAT | docker login`:
# cách đó để token lại trong history và trong `ps` của tiến trình.
#
# Ba chi tiết dưới đây đều là bản chất, không phải khẩu vị — và phải GIỐNG HỆT
# lệnh mà `rollback-preflight.sh` in ra khi nó bắt được ca chưa đăng nhập. Hai
# nơi lệch nhau là một trong hai nơi sẽ hỏng, và nơi hỏng sẽ là nơi ít được đọc:
#
#   * `printf %s` chứ không `echo`: `echo` của một số shell diễn giải dấu gạch
#     chéo ngược, làm hỏng token chứa chúng.
#   * KHÔNG dùng placeholder `<user>`: bash đọc `<` là chuyển hướng nhập, nên
#     lệnh copy vào chạy báo "No such file or directory". Điền tên thật.
#   * `if … then … else rc=$?; …; exit "$rc"; fi` chứ không `…; unset PAT`:
#     `unset` luôn trả 0 nên nó NUỐT mã lỗi của login, và người trực chạy trong
#     script sẽ đi tiếp như thể đã đăng nhập. `unset PAT` nằm ở CẢ HAI nhánh.
if read -rs PAT && printf %s "$PAT" | docker login ghcr.io -u favouritekid --password-stdin; then
    unset PAT
else
    rc=$?; unset PAT; exit "$rc"
fi

bash scripts/rollback-preflight.sh || exit 1
# ĐẠT rồi mới được đi tiếp. Chưa đạt thì CSDL vẫn còn nguyên và cửa tiến vẫn mở.
#
# ⚠️ Nếu preflight báo "CHƯA ĐĂNG NHẬP '<registry>'" thì đó KHÔNG phải mất đường
# lùi — chỉ là bước 2a chưa chạy hoặc token đã hết hạn. Ảnh vẫn có thể còn đủ.

# Step 2b: KẾ HOẠCH LÙI + G4 (hợp đồng menu) — vẫn TRƯỚC khi chạm CSDL (lượt L1b)
#
# `rollback-up.sh` là MỘT nguồn danh sách dịch vụ sẽ chạy: đọc ĐÚNG bản kê mà
# preflight vừa đọc, đòi đủ BỐN dịch vụ ứng dụng (lùi lẻ bị CẤM — owner R147),
# kiểm lại ảnh `qlts-<s>:$QLTS_ROLLBACK_TAG` đúng ID, rồi G4: ảnh giao diện SAU lùi
# có chạy được với ảnh backend SAU lùi không (đọc `nav-contract.json`, bản kê nguồn
# trong ảnh, `navigation_contract.py` — không chạy mã ứng dụng). ĐẠT ⇒ ghi
# `rollback_plan_${QLTS_ROLLBACK_TAG}.txt` + `.sha256`; đỏ ⇒ KHÔNG có tệp kế hoạch,
# CSDL vẫn nguyên. Script KHÔNG nhận tên dịch vụ.
#
# Cờ CHO PHÉP duy nhất (Q-L2-11): `QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED=true`
# — chỉ khi ảnh giao diện không có `nav-contract.json` VÀ bản kê nguồn trong ảnh
# không đọc được. Đặt TRÊN CHÍNH DÒNG LỆNH; có trong `.env.production` / `.env`
# ⇒ script ĐỎ. Dùng cờ ⇒ in ra stderr + ghi vào tệp kế hoạch.
bash scripts/rollback-up.sh plan || exit 1

# Ảnh nginx trong bản kê phải khớp `nginx/` của đúng commit ấy trong git. Không khớp (nó từng được dựng từ một `nginx/` có sửa tay) thì
# `nginx-apply.sh` từ chối nó ở Step 5b, lúc CSDL và ứng dụng đã lùi xong. Đây là chính phép so ấy, hỏi trước khi chạm CSDL. Bản kê v1
# không ghi ảnh nginx, Step 5 dựng lại nó từ nguồn. Đỏ mà vẫn phải lùi thì cũng đi cách ấy: ở Step 5 sửa dòng gán thành `NGINX_ANH_GHIM=`,
# khi đó phần sửa tay không theo sang và marker không tự ghi được, y như bản kê v1.
ANH_NGINX_CU=$(awk -F'\t' '$1=="nginx"{print $3}' rollback_manifest_${QLTS_ROLLBACK_TAG}.txt) \
    || { echo "Không đọc được rollback_manifest_${QLTS_ROLLBACK_TAG}.txt ở thư mục này. Step 5 cũng đọc nó ở đây, lúc CSDL đã khôi phục: chép nó về đã. CSDL còn nguyên — DỪNG"; exit 1; }
NGUON_NGINX_CU=$(mktemp -d)
[ -z "$ANH_NGINX_CU" ] || {
    git archive "$(awk -F'\t' '$1=="# git-rev"{print $2}' rollback_manifest_${QLTS_ROLLBACK_TAG}.txt)" nginx/ | tar -x -C "$NGUON_NGINX_CU" \
        && QLTS_NGINX_DOCKERFILE="$NGUON_NGINX_CU/nginx/Dockerfile" bash scripts/nginx-anh-nen.sh chuan-bi \
        && bash scripts/nginx-apply.sh --so-anh "$ANH_NGINX_CU" "$NGUON_NGINX_CU/nginx"
} || { echo "Ảnh nginx của bản cũ KHÔNG khớp nginx/ của nó trong git, hoặc không so được: lý do ở trên. CSDL còn nguyên — DỪNG, báo owner"; exit 1; }

# Để dấu cho §8.5: từ đây lượt gần nhất đụng tới máy là lượt lùi này. Thiếu nó mà giữa chừng đổi sang §8.5 thì script ở đó có thể
# bắt dùng tag của một lượt deploy khác, tức đưa bản của lượt ấy lên trên lược đồ vừa khôi phục.
echo "$(date -u +%Y%m%dT%H%M%SZ) ${QLTS_ROLLBACK_TAG:?}" > /opt/qlts-ops/rollback/last-switch

# Step 3: Restore DB từ bản sao chụp ngay trước lượt deploy muốn lùi: `.dump` chụp tay ở §5.1, hoặc `.sql` mà lượt nào `deploy.sh`
# cũng tự chụp ở Step 5 của nó. Lượt ấy đi tiếp sau một migration đỏ thì lấy tệp của lượt đỏ đầu tiên, vì tệp của lượt đi tiếp chụp
# khi migration đã chạy dở. Giờ trong tên tệp là giờ máy chủ, giờ trong tag lùi là giờ UTC. Tệp `.sql.gz` thì `gunzip -k` trước.
# Dòng đầu lấy khoá như Step 0, vì `deploy.sh` đỏ ở migration thì dẫn tới khối này. Shell đang giữ khoá thì nó không mở lại tệp khoá: mở
# lại là nhả ra trong chốc lát, đủ cho một lượt khác chen vào giữa lúc đối soát và lúc khôi phục.
{ [ /proc/self/fd/9 -ef /run/lock/qlts-deploy.lock ] || exec 9>>/run/lock/qlts-deploy.lock; } && flock -n 9 || { echo "Khoá deploy đang bận: có lượt deploy hoặc đổi bản khác đang chạy. Chờ nó xong — DỪNG"; exit 1; }
BAN_SAO=prod_${DATE}_pre_cutover.dump   # lượt deploy thường: BAN_SAO=backups/pre_deploy_<giờ của lượt ấy>.sql
# Dọn lược đồ rồi khôi phục trong MỘT giao dịch: lỗi hay đứt trước COMMIT thì CSDL vẫn nguyên như trước, chạy lại được. Đừng thay bằng
# `pg_restore --clean` hay `psql < bản sao`: bản mới đã thêm bảng có khoá ngoại trỏ vào một bảng cũ thì chúng không gỡ được bảng cũ
# ấy. Lệnh trước đi tiếp, để bảng ấy giữ nguyên dữ liệu đang có; lệnh sau dừng khi đã gỡ gần hết khoá ngoại và chỉ mục.
# Báo `lock timeout` ⇒ ứng dụng giữ một bảng quá 1 phút: chạy lại, vẫn vậy thì dừng backend và hai celery trước.
# DAU là dấu của riêng lượt này, câu cuối trước COMMIT ghi nó vào chú thích của CSDL. Mất kết nối sau khi PostgreSQL đã nhận COMMIT
# thì lệnh cũng đỏ, mà CSDL đã khôi phục xong: thấy dấu ấy là xong. DAU_CU là dấu đang có, đọc trước khi gửi gì: vẫn thấy nó thì CSDL
# còn nguyên. Không phải dấu nào trong hai dấu ấy là đã có một lượt khôi phục khác chạy sau lượt này. So bằng md5 vì chú thích đang có
# có thể là chữ bất kỳ, hay để trống. Phiên khôi phục còn chạy thì chưa kết luận được, phải đợi nó hết.
DAU=khoi-phuc-$(date +%s%N)
PSQL="cd $PWD && timeout -k 5 60 docker compose -f docker-compose.yml --env-file .env.production exec -T postgres psql -X -A -t -v ON_ERROR_STOP=1 \
-U ${POSTGRES_USER:-qlts} -d ${POSTGRES_DB:-qlts_production}"
CHU_THICH="md5(coalesce(shobj_description(oid, 'pg_database'), ''))"
DAU_CU=$(eval "$PSQL -c \"SELECT $CHU_THICH FROM pg_database WHERE datname = current_database()\" < /dev/null")
# Hai câu riêng, hỏi phiên TRƯỚC rồi mới hỏi dấu: không còn phiên nào thì dấu đọc sau đó là lời cuối.
HOI="($PSQL -c \"SELECT 'dang-chay' FROM pg_stat_activity WHERE application_name LIKE 'khoi-phuc-%' LIMIT 1\" \
-c \"SELECT CASE $CHU_THICH WHEN md5('$DAU') THEN 'xong' WHEN '$DAU_CU' THEN 'nguyen' ELSE 'luot-khac' END FROM pg_database WHERE datname = current_database()\" < /dev/null)"
# Để hỏi từ cửa sổ khác, khi khoá đã nhả: một lượt deploy hay đổi bản chen vào thì đổi được lược đồ mà không đụng tới dấu. Lượt deploy
# thường và lượt đổi bản nào cũng để lại một trong hai tệp này trước khi đổi gì, nên có tệp mới hơn lúc này, hay không tìm được, là không dựa
# vào dấu được nữa. Migration gõ tay, như ở §7.2, hay do backend tự chạy lúc khởi động, thì không để lại tệp nào: câu này không thấy nó.
HOI_LAI="if MOI_HON=\$(find $PWD/backups /opt/qlts-ops/rollback -maxdepth 1 \( -name '*.trang-thai' -o -name last-switch \) -newermt $(date +@%s.%N)) && [ -z \"\$MOI_HON\" ]; then $HOI; else echo luot-khac; fi"
# Khối này đỏ là đóng luôn cửa sổ, tức là nhả khoá: một lượt khác có thể chen vào, ứng dụng có thể được mở lại và có ghi mới. Nên không
# chạy thẳng lại nó, mà đo và đối soát lại từ đầu.
TU_DAU="làm lại TỪ ĐẦU: từ Step 0, hoặc từ bước 0 mà deploy.sh in ra nếu tới đây từ đó"
LUOT_KHAC="một lượt KHÁC (khôi phục, deploy hay đổi bản) đã chạy sau lượt này. KHÔNG chạy lại bước này, KHÔNG mở ứng dụng dựa trên lượt này: hỏi người đã chạy lượt kia"
# Cửa sổ của lượt trước đã đóng mà phiên của nó có thể còn chạy. Nó COMMIT trong lúc lượt này chờ thì câu "còn nguyên" ở dưới là sai.
[ "$(eval "$HOI")" = nguyen ] || { echo "CHƯA BẮT ĐẦU: postgres không trả lời, hoặc một lượt khôi phục trước còn chạy hay vừa mới xong. Đợi rồi $TU_DAU"; exit 1; }
( set -o pipefail
  { echo 'SET client_min_messages = warning; SET lock_timeout = 60000; BEGIN; DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
    case "$BAN_SAO" in
        *.dump) docker compose -f docker-compose.yml --env-file .env.production exec -T postgres pg_restore -f - --no-owner --no-acl < "$BAN_SAO" ;;
        *.sql) [[ "$(tail -n 10 "$BAN_SAO")" == *"PostgreSQL database dump complete"* ]] && cat "$BAN_SAO" ;;
        *) echo "không nhận loại tệp này" >&2; false ;;
    esac && echo "COMMENT ON DATABASE \"${POSTGRES_DB:-qlts_production}\" IS '$DAU'; COMMIT;"
  } | docker compose -f docker-compose.yml --env-file .env.production exec -T -e PGAPPNAME="$DAU" postgres psql -X -q -v ON_ERROR_STOP=1 \
        -U ${POSTGRES_USER:-qlts} -d ${POSTGRES_DB:-qlts_production} > /dev/null
) || {
    echo "Lệnh khôi phục đỏ. Đang hỏi lại CSDL, tối đa 5 phút, đừng ngắt"
    HAN=$((SECONDS + 230))  # câu hỏi cuối bắt đầu muộn nhất 5 giây sau đó và dài nhất 65 giây, nên cả vòng không quá 5 phút
    until TRA_LOI=$(eval "$HOI" 2> /dev/null); [[ "$TRA_LOI" == *xong ]]; do
        [ "$TRA_LOI" != nguyen ] || { echo "KHÔI PHỤC ĐỎ, CSDL còn nguyên như trước. Sửa lỗi ở trên rồi $TU_DAU. Không thấy lỗi nào thì bản sao .sql bị cụt"; exit 1; }
        [ "$TRA_LOI" != luot-khac ] || { echo "CSDL KHÔNG phải của lượt này: $LUOT_KHAC"; exit 1; }
        [ "$SECONDS" -lt "$HAN" ] || {
            echo "CHƯA BIẾT đã khôi phục hay chưa: postgres không trả lời, hoặc lượt khôi phục vẫn còn chạy. ĐỪNG khôi phục lại, ĐỪNG mở ứng dụng trước khi hỏi được. Mở cửa sổ khác, chạy dòng lấy khoá ở đầu bước này TRƯỚC, rồi mới chạy lệnh ở dưới. Nó trả lời:
  xong       đã khôi phục xong bằng lượt này: làm bước kế tiếp trong chính cửa sổ ấy
  nguyen     lượt này chưa khôi phục gì: $TU_DAU
  luot-khac  $LUOT_KHAC
  dang-chay  mà không kèm xong, hoặc không trả lời gì: đợi rồi hỏi lại"
            echo "$HOI_LAI"; exit 1; }
        sleep 5
    done
}
echo "KHÔI PHỤC XONG. Cửa sổ này đóng trước khi lùi xong thì mở cửa sổ khác, chạy dòng lấy khoá ở đầu bước này rồi chạy lệnh dưới đây. Nó trả lời xong mới làm tiếp từ bước dở, trả lời khác thì báo owner:"
echo "$HOI_LAI"

# Step 4: Deploy old images — MỘT quy trình duy nhất
#
# 13-08-2026: "Cách A" cũ (export BACKEND_IMAGE_TAG / FRONTEND_IMAGE_TAG rồi
# down/up) đã bị GỠ vì nó KHÔNG rollback gì cả. `docker-compose.yml` không hề
# đọc hai biến đó — bốn service ứng dụng chỉ khai `build:`, không khai `image:`.
# Đo thật: render compose với hai tag giả cho `services.backend.image` = None và
# `services.frontend.image` = None; `grep -c IMAGE_TAG docker-compose.yml` = 0.
# Nên `down` + `up -d` chỉ dựng lại đúng ảnh hiện hành. Chính chú thích của Cách
# A cũng ghi "Yêu cầu: docker-compose.yml phải support env var trong image tag"
# — một tiền đề chưa bao giờ được đáp ứng.
#
# "Cách B" cũ cũng hỏng theo hai đường: nó chép đè `docker-compose.override.yml`
# (tệp mà prod CỐ Ý giữ ở trạng thái đã xoá), và mọi lệnh production nay đều
# ghim `-f docker-compose.yml` nên override sẽ KHÔNG được nạp.
#
# Quy trình đúng: thêm MỘT `-f`. `docker-compose.rollback.yml` nằm sẵn trong
# repo, ghim `image:` + `build: !reset null` cho ĐỦ BỐN service.
# Ảnh đã được Step 2 chứng minh là có thật và đúng ID. Ở đây chỉ còn việc áp.
#
# ⚠️ TỪ ĐÂY TỚI HẾT §8.1, MỌI lần dựng backend/celery/frontend đi qua
# `scripts/rollback-up.sh apply` (L1b) — script tự mang CẢ HAI `-f`, đúng danh sách
# của tệp kế hoạch Step 2b, chạy lại kiểm ảnh + G4, rồi ĐO ảnh của từng container
# sau `up` (rc 0 không đủ). KHÔNG gõ tay `docker compose … up` cho bốn service:
# thiếu tệp rollback thì Compose thấy service không có `image:` và dựng lại từ mã
# MỚI — tức tự hoàn tác rollback, im lặng. Đo model: có rollback `backend
# image=qlts-backend:<cũ> build=false`; không có rollback `image=None build=true`.
# Tệp kế hoạch BẤT BIẾN; mỗi lần `apply` ghi nối `rollback_apply_${QLTS_ROLLBACK_TAG}.log`.
#
# ⚠️ Lệnh dưới cũng TẠO LẠI celery-worker (đổi ảnh): việc ACK sớm đang chạy lúc đó có thể
# MẤT. Nếu còn thời gian, đọc mục 6b của `Documents/PRODUCTION_DEPLOY_GUIDE.md` và làm
# bước 1–2 của nó NGAY TRƯỚC lệnh này (không làm bước 3 riêng — lệnh này đã là việc tạo lại).
#
# MARKER `/opt/qlts-ops/rollback/last-deploy.marker` (gói dọn nhỏ lượt 3, 09-12-2026): sau khi
# ĐO xong bốn container, `apply` ghi lại marker theo bản vừa lùi về — `# deployed-sha` = `# git-rev`
# của bản kê, dòng ảnh = ảnh đang chạy, CÙNG định dạng Step 8c của deploy.sh — để deploy.sh Step 3b
# và setup-ssl.sh Step 0a-1 không tin một SHA bản MỚI trong khi container chạy ảnh CŨ. Nó CHỈ ghi
# khi MỌI dịch vụ của marker (kể cả nginx) chạy đúng ảnh bản kê ghi. Ở Step 4 / Step 5 nginx còn
# ảnh bản lỗi (nó lùi ở Step 5b) ⇒ marker cũ bị đổi tên `last-deploy.marker.stale-<UTC>-<pid>`,
# lệnh vẫn thoát 0, in "marker CHƯA ghi"; lần `apply` ở Step 7 mới ghi. Thoát ≠ 0 sau khi đã
# `up` (đo đỏ, không xác định được SHA, ghi marker lỗi) ⇒ marker cũ cũng bị đổi tên như thế, và
# lỗi in rõ; không đổi tên được thì script in lệnh đổi tên tay — làm NGAY, trước mọi deploy / setup-ssl.
# Ba ca "dịch vụ vắng trong bản kê / không có container đang chạy / chạy ảnh khác bản kê" (vd nginx
# chết đúng lúc này) đều là "marker CHƯA ghi" + thoát 0 — không phải lỗi, §8.1 đi tiếp tới Step 5b.
#
# BẢN KÊ v1 (làm tay §5.4 kiểu cũ, KHÔNG có hàng `nginx`): SHA `# git-rev` không mô tả được ảnh
# nginx ⇒ KHÔNG lần `apply` nào ghi được marker — kể cả Step 7 (script in cảnh báo "… là v1").
# Cứ đi hết §8.1 như thường; xong thì BÁO OWNER để khởi tạo marker có phê duyệt — tới lúc đó
# deploy.sh / setup-ssl.sh DỪNG ở "THIẾU marker".
#
# GẶP DÒNG "LÙI ĐẠT — CHỈ MARKER HỎNG" (ở lệnh này, Step 5 hay Step 7): bốn container ĐÃ lùi
# đúng (đã đo, nhật ký có `ket-qua DAT`) — CHỈ phần ghi marker hỏng. Lệnh thoát ≠ 0 nên
# `|| exit 1` dừng khối lệnh: đó là để bạn ĐỌC, không phải lùi hỏng. Đi tiếp như sau:
#   1. Dòng ấy nói marker cũ "KHÔNG vô hiệu được" ⇒ chạy NGAY lệnh `mv -T … .stale-tay` mà
#      script vừa in (marker cũ còn nói SHA bản lỗi), trước mọi việc khác.
#   2. KHÔNG lặp Step 3 / Step 4, KHÔNG `up` tay. Shell đã thoát ⇒ mở shell mới, lấy lại khoá
#      (Step 0), nạp lại `QLTS_ROLLBACK_TAG` (Step 2) và `DATE`.
#   3. Chạy tiếp TỪ DÒNG NGAY SAU lệnh apply vừa dừng: sau Step 4 là Step 5; sau Step 5 là
#      `source .env.production` + Step 5b (BẮT BUỘC — bước duy nhất đưa nginx về ảnh bản lùi);
#      sau Step 7 là `nginx-apply.sh` + curl.
#   4. Sửa nguyên nhân ở dòng `[ĐỎ]` rồi chạy lại `rollback-up.sh apply --no-deps` (nó ghi
#      marker khi mọi dịch vụ đã đồng bộ); vẫn hỏng ⇒ báo owner.
bash scripts/rollback-up.sh apply || exit 1

# Quên đặt QLTS_ROLLBACK_TAG thì lệnh ĐỔ ngay (`:?` trong tệp rollback) thay vì
# lặng lẽ dựng lại ảnh hiện hành — đúng cái bẫy của quy trình cũ.

# Step 5: Restore env/config từ backup
tar xzf config_backup_${DATE}.tar.gz
cp env_backup_${DATE}.txt .env
cp backend_env_backup_${DATE}.txt Backend_FastAPI/.env
cp frontend_env_backup_${DATE}.txt frontend/.env.local
cp prod_env_backup_${DATE}.txt .env.production
# Cấu hình nginx đi theo IMAGE: khôi phục = đưa cây về ĐÚNG commit rồi BUILD
# LẠI. `cp` vào `nginx/conf.d/` là vô nghĩa (thư mục ấy không còn được mount);
# và `restart nginx` KHÔNG nạp lại biến môi trường.
#
# ⚠️ KHÔNG dùng `cp -r nginx_backup/* nginx/`. Chép chồng chỉ ghi đè những tệp
# TRÙNG ĐƯỜNG; tệp mà bản lỗi THÊM vào `nginx/` (template mới, script
# entrypoint mới) vẫn nằm nguyên. Image dựng ra là bản LAI giữa cấu hình cũ và
# chính cấu hình vừa gây sự cố — rollback có thể tái tạo lại đúng sự cố.
PRE_SHA=$(awk -F'\t' '$1=="# git-rev"{print $2}' rollback_manifest_${QLTS_ROLLBACK_TAG}.txt)
[ -n "$PRE_SHA" ] || { echo "manifest thiếu git-rev — DỪNG"; exit 1; }

git checkout "$PRE_SHA" -- nginx/     # đưa mọi tệp được theo dõi về đúng bản cũ
git clean -fd nginx/                  # xoá tệp CHỈ CÓ ở bản lỗi
git status --porcelain nginx/         # chỉ để NHÌN; cổng thật là hai dòng dưới
# ⚠️ HAI LUỒNG, HAI PHÉP SO — đừng dùng chung một lệnh cho cả hai.
#   * Luồng bình thường (§6.1b, Step 1): so với `HEAD`, vì cây PHẢI khớp bản
#     đang deploy.
#   * Luồng rollback TỪ ĐÂY: so với `$PRE_SHA`. Cây `nginx/` vừa được CỐ Ý đưa
#     về bản cũ nên nó khác `HEAD` — so với `HEAD` ở đây sẽ đỏ ở đúng ca đang
#     làm đúng, và người trực sẽ học cách bỏ qua cổng.
git diff --quiet "$PRE_SHA" -- nginx/ || { echo "cây nginx CHƯA khớp $PRE_SHA — DỪNG"; exit 1; }
# `git clean -fd` KHÔNG xoá tệp bị `.gitignore` bỏ qua, và `git diff` không bao
# giờ thấy tệp untracked. Mà `.gitignore` có `nginx-test.env` + `nginx-test-certs/`
# không neo đường dẫn ⇒ chúng khớp cả dưới `nginx/`. Một tệp như thế sống sót cả
# `clean` lẫn `diff` mà `COPY` vẫn nhặt vào image. Nên phải hỏi thẳng, và hỏi
# KHÔNG kèm `--exclude-standard`.
[ -z "$(git ls-files --others -- nginx/)" ] || { echo "nginx/ còn tệp UNTRACKED sau git clean — DỪNG"; git ls-files --others -- nginx/; exit 1; }
# nginx — ĐỔI CHÍNH SÁCH 24-09-2026 (Đường A). Bản kê v2 CÓ tài sản ảnh nginx
# nên lùi bằng ĐÚNG ẢNH CŨ, KHÔNG build lại. Dựng lại từ nguồn không tương
# đương lùi ảnh: base image, build-arg và cache đều có thể đã đổi.
NGINX_ANH_GHIM=$(awk -F'	' '$1=="nginx"{print $3}' rollback_manifest_${QLTS_ROLLBACK_TAG}.txt)
if [ -n "$NGINX_ANH_GHIM" ]; then
  echo "bản kê CÓ tài sản nginx: $NGINX_ANH_GHIM — KHÔNG build, áp bằng ảnh ghim ở Step 5b"
  # Phan giai ref ghim thanh IMAGE ID chinh tac, bang MOT lenh chan. Dieu ⑤ cua
  # Step 7 doi dung hinh dang `VAR=$(docker image inspect --format ...)` — gan
  # thang "$NGINX_ANH_GHIM" thi guard khong con gi de doi chieu.
  NGINX_IMG_SAU_BUILD=$(docker image inspect --format '{{.Id}}' "$NGINX_ANH_GHIM") || { echo "ảnh nginx đã ghim KHÔNG có trên máy — DỪNG"; exit 1; }
else
  echo "⚠️ bản kê LEGACY (v1): KHÔNG có ảnh nginx đã ghim — buộc DỰNG LẠI từ nguồn."
  echo "   Đây KHÔNG phải rollback ảnh; base image/build-arg/cache có thể đã đổi."
  docker compose -f docker-compose.yml --env-file .env.production --profile production build nginx
  NGINX_IMG_SAU_BUILD=$(docker image inspect --format '{{.Id}}' qlts-nginx:local) || { echo "không đọc được image ID của qlts-nginx:local ngay sau build — DỪNG"; exit 1; }
fi
# GHI LẠI ID ẢNH VỪA DỰNG. Step 7 CỐ Ý không build lần hai (lý lẽ ở Step 7), nên
# nó phải chứng minh được `qlts-nginx:local` lúc ấy vẫn là ĐÚNG ảnh này. Một cái
# TAG không chứng minh gì: `docker tag` tay, một lần build ở shell khác, hay
# stack E2E (`-p qltsngx`) đều có thể đã trỏ tag ấy sang chỗ khác.
[ -n "$NGINX_IMG_SAU_BUILD" ] || { echo "image ID rỗng sau build — DỪNG"; exit 1; }
echo "nginx image sau Step 5: $NGINX_IMG_SAU_BUILD"   # chép vào sổ ca trực
# Nhưng bốn service ứng dụng thì CÓ: thiếu `-f docker-compose.rollback.yml` ở
# đây là dựng lại chúng từ mã MỚI, hoàn tác đúng thứ Step 4 vừa làm.
# ⚠️ Lệnh dưới cũng TẠO LẠI celery-worker: cùng cảnh báo mất việc ACK sớm như ở Step 4 — đọc
# mục 6b của `Documents/PRODUCTION_DEPLOY_GUIDE.md`; bước 1–2 của nó NGAY TRƯỚC lệnh này.
bash scripts/rollback-up.sh apply --no-deps || exit 1
set -a && source .env.production && set +a
# Step 5b — ÁP nginx. Bản kê v2 ⇒ truyền ảnh ghim; `nginx-apply.sh` vẫn chạy ĐỦ
# candidate → G1 (nội dung) → nginx-verify.sh (TLS + SNI thật) → G2 rồi mới thay
# container đang phục vụ. KHÔNG có đường tắt nào bỏ verify.
# ⭐ `git checkout "$PRE_SHA" -- nginx/` ở Step 5 BẮT BUỘC đứng TRƯỚC lệnh này:
# G1 so nội dung ảnh với cây `nginx/` hiện tại, nên chạy sai thứ tự thì G1 từ
# chối — đó là hành vi ĐÚNG, không phải lỗi.
#
# ⚠️ ẢNH nginx TRƯỚC N17.04 BỊ VERIFY MỚI TỪ CHỐI (PR #718, 01-11-2026). Step 5
# chỉ lùi `nginx/`; `scripts/nginx-verify.sh` vẫn là bản MỚI, có đầu dò query
# thường N17.04 (`/api/leads?search=<giả>` + Referer `…/leads?q=<giả>` phải ra
# `?<redacted>`). Ảnh dựng từ cấu hình chỉ che token (mọi `$PRE_SHA` trước PR
# #718) ghi nguyên giá trị query ⇒ đầu dò ĐỎ ⇒ `nginx-apply.sh` KHÔNG thay
# container (fail-closed: nginx đang phục vụ giữ nguyên). Cùng kiểu với đầu dò
# token V6 đối với ảnh trước V6.
# ⇒ Phương án lùi nginx phải được XÉT RIÊNG, TRƯỚC deploy có PR #718 — không
# quyết giữa cửa sổ rollback. Lùi cả `scripts/nginx-verify.sh` để cho ảnh cũ
# qua cổng là MỞ LẠI rò PII N17.04: thao tác có chủ đích, cần owner chấp thuận.
#
# Bản kê v1 không có ảnh ghim nên gọi không kèm biến ấy: áp ảnh vừa dựng ở Step 5. Cửa sổ mới, chưa có biến, thì phải làm lại Step 5 trước:
# gọi trần lúc ấy là áp `qlts-nginx:local`, ảnh của bản lỗi.
[ -n "${NGINX_ANH_GHIM+co}" ] || { echo "Cửa sổ này chưa chạy Step 5 — DỪNG"; exit 1; }
if [ -n "$NGINX_ANH_GHIM" ]; then
  QLTS_NGINX_ANH_GHIM="$NGINX_ANH_GHIM" bash scripts/nginx-apply.sh "$DOMAIN" || exit 1
else
  bash scripts/nginx-apply.sh "$DOMAIN" || exit 1
fi

# Step 6: Verify smoke
curl http://localhost:8000/api/admissions/health  # Expect 200
docker compose -f docker-compose.yml exec -T postgres psql -U ${POSTGRES_USER:-qlts} -d ${POSTGRES_DB:-qlts_production} \
    -c "SELECT COUNT(*) FROM admission_profile"   # Expect: count match pre-cutover

# Step 7: Unlock (nếu smoke PASS)
# Edit .env.production: ADMISSION_FROZEN=false + NGINX_ADMISSION_FROZEN=false
# Theo §6.1b — cùng quy trình với Step 1, phép chứng minh đảo chiều.
# VẪN mang cả hai `-f`: stack đang chạy ảnh CŨ, và lệnh mở băng này dựng lại
# backend. Thiếu tệp rollback ở bước cuối cùng là lùi xong rồi tiến lại.
#
# ⛔ KHÔNG `build nginx` lần thứ hai ở đây — và đó là một QUYẾT ĐỊNH, không phải
# một chỗ quên. Step 5 đã `checkout $PRE_SHA`, dọn untracked, build và áp ảnh.
# Từ đó tới đây chỉ có curl, psql và một lần sửa `.env.production`; không gì
# chạm `nginx/`. Đổi env thì `up -d` tự recreate vì MODEL lệch — không cần ảnh
# mới. Build lại giữa cửa sổ rollback vừa thừa vừa thêm một điểm có thể hỏng
# (và nó build từ CÂY, nên nếu cây đã trôi thì chính nó là đường đưa cái trôi
# ấy lên, đúng lúc tệ nhất).
#
# Cái giá của quyết định ấy là NĂM tiền đề phải còn đúng. Chúng được kiểm bằng
# LỆNH THOÁT, không bằng `&&` và không bằng một dòng nhắc trong chú thích: nối
# `&&` chỉ IN ra rồi chạy tiếp — đúng loại cổng đã làm một lần approval trễ 17
# giây vì nó "xanh" trong khi chẳng chặn gì.
#
# ① $PRE_SHA còn tồn tại — và đây còn là phép kiểm "vẫn ĐÚNG shell đã chạy Step
#    5": mở shell mới lúc 3 giờ sáng thì biến rỗng, và `git diff --quiet ""` sẽ
#    so với cây làm việc chứ không đỏ.
#
#    ⚠️ Cổng này đỏ vì shell mới thì ĐỪNG bỏ qua nó — nạp lại hai biến rồi chạy
#    lại. Cả hai đều lấy lại được, không phải đi lại từ đầu:
#      PRE_SHA=$(awk -F'\t' '$1=="# git-rev"{print $2}' rollback_manifest_${QLTS_ROLLBACK_TAG}.txt)
#      NGINX_IMG_SAU_BUILD=<ID đã in ở Step 5, chép từ sổ ca trực>
#    KHÔNG lấy `NGINX_IMG_SAU_BUILD` bằng cách hỏi lại `docker image inspect`:
#    làm thế là so một giá trị với chính nó, cổng ⑤ sẽ xanh với MỌI ảnh.
[ -n "$PRE_SHA" ] || { echo "PRE_SHA rỗng — đây không phải shell đã chạy Step 5. DỪNG"; exit 1; }
git rev-parse --verify --quiet "$PRE_SHA^{commit}" >/dev/null || { echo "PRE_SHA không còn phân giải được thành commit — DỪNG"; exit 1; }
# ② nginx/ vẫn khớp $PRE_SHA — PHÉP SO CỦA LUỒNG ROLLBACK. Ở đây KHÔNG được so
#    với HEAD: cây `nginx/` đang CỐ Ý khác HEAD kể từ Step 5.
git diff --quiet "$PRE_SHA" -- nginx/ || { echo "nginx/ đã trôi khỏi $PRE_SHA sau Step 5 — ảnh đang chạy không còn là thứ cây này mô tả. DỪNG"; git diff --stat "$PRE_SHA" -- nginx/; exit 1; }
# ③ không có untracked dưới nginx/ — `git diff` ở ② mù với chúng.
[ -z "$(git ls-files --others -- nginx/)" ] || { echo "nginx/ có tệp UNTRACKED mới xuất hiện sau Step 5 — DỪNG"; git ls-files --others -- nginx/; exit 1; }
# ④ docker-compose.yml không trôi — PHÉP SO CỦA LUỒNG BÌNH THƯỜNG, cố ý khác ②.
#    Rollback chỉ đưa `nginx/` về bản cũ; `docker-compose.yml` và
#    `docker-compose.rollback.yml` phải vẫn là bản HEAD đang dùng để lùi.
git diff --quiet HEAD -- docker-compose.yml docker-compose.rollback.yml || { echo "docker-compose*.yml đã trôi khỏi HEAD giữa cửa sổ rollback — DỪNG"; git status --porcelain -- docker-compose.yml docker-compose.rollback.yml; exit 1; }
# ⑤ ảnh `qlts-nginx:local` vẫn ĐÚNG ID đã ghi ở Step 5. Đây là điều kiện cho
#    phép bỏ build: nếu tag đã bị trỏ sang chỗ khác thì `nginx-apply.sh` sẽ đo
#    một ảnh không ai kiểm, và vẫn báo ĐẠT.
[ -n "$NGINX_IMG_SAU_BUILD" ] || { echo "NGINX_IMG_SAU_BUILD rỗng — Step 5 chưa ghi ID, hoặc shell đã đổi. DỪNG"; exit 1; }
[ "$(docker image inspect --format '{{.Id}}' qlts-nginx:local)" = "$NGINX_IMG_SAU_BUILD" ] || { echo "qlts-nginx:local KHÔNG còn là ảnh Step 5 đã dựng ($NGINX_IMG_SAU_BUILD) — DỪNG"; exit 1; }
set -a && source .env.production && set +a
# L1b: mở băng cũng đi qua `rollback-up.sh apply --no-deps` (không gõ tay `up … backend`).
# Compose chỉ tạo lại service có MODEL đổi — đổi `.env.production` thì backend VÀ
# celery-worker/beat (cùng `env_file`) được tạo lại: cùng cảnh báo ACK sớm như Step 4.
# Marker: đây là lần `apply` đầu tiên SAU Step 5b (nginx đã chạy ảnh ghim) ⇒ nó GHI marker theo
# bản lùi (dòng "✓ marker: …"). Vẫn thấy "marker CHƯA ghi" ⇒ nginx (hoặc dịch vụ in trong câu ấy)
# chưa chạy ảnh của bản lùi: máy KHÔNG có marker, deploy.sh / setup-ssl.sh sẽ DỪNG — báo owner.
# Bản kê v1 (không có hàng nginx — xem Step 4): ở ĐÂY cũng KHÔNG ghi được, luôn "marker CHƯA ghi"
# — không phải lỗi của bước này; đi tiếp hết §8.1 rồi báo owner khởi tạo marker có phê duyệt.
# Gặp "LÙI ĐẠT — CHỈ MARKER HỎNG" ⇒ làm theo mục cùng tên ở Step 4 (đi tiếp `nginx-apply.sh` + curl).
bash scripts/rollback-up.sh apply --no-deps || exit 1
bash scripts/nginx-apply.sh "$DOMAIN"
curl -s -o /dev/null -w 'POST admissions -> %{http_code}\n' -X POST "https://$DOMAIN/api/admissions/"   # PHẢI THÔI 503

# Step 8: LOGOUT REGISTRY — bước CUỐI CÙNG, không phải bước tuỳ chọn
#
# `docker login` ghi token vào $HOME/.docker/config.json dưới dạng base64 —
# KHÔNG mã hoá, chỉ là mã hoá chuyển vị. Ai đọc được tệp đó thì đọc được token,
# và token `read:packages` đủ để kéo toàn bộ ảnh production về máy họ.
#
# Để lại đăng nhập sau khi rollback xong nghĩa là biến một sự cố đã xử lý xong
# thành một credential nằm chờ vô thời hạn trên máy chủ.
docker logout ghcr.io
# Nghiệm thu bằng NỘI DUNG, không tin dòng "Removing login credentials".
#
# ⚠️ Bản nháp đầu bắt mọi Exception rồi gán `a = []`, nên một `config.json` HỎNG
# được đọc thành "auths rỗng" và nghiệm thu XANH GIẢ — đúng lúc credential có
# thể vẫn còn nằm đó. Mọi nhánh không đọc được phải THOÁT KHÁC 0.
python3 - <<'PY'
import json, os, sys

duong = os.path.join(os.environ.get("HOME", "/root"), ".docker", "config.json")
if not os.path.exists(duong):
    print("config.json không tồn tại — không còn credential nào."); sys.exit(0)

try:
    with open(duong, encoding="utf-8") as f:
        d = json.load(f)
except Exception as e:                      # JSON hỏng / không đọc được
    sys.exit("KHÔNG ĐỌC ĐƯỢC %s (%s) — KHÔNG kết luận được đã logout hay chưa. "
             "Kiểm tay trước khi coi là xong." % (duong, e.__class__.__name__))
if not isinstance(d, dict):
    sys.exit("config.json không phải object JSON — không kết luận được.")

auths = d.get("auths") or {}
helpers = d.get("credHelpers") or {}
store = d.get("credsStore")

print("auths:", list(auths) or "(RỖNG)")
print("credHelpers:", list(helpers) or "(RỖNG)")
print("credsStore:", store or "(không có)")

if "ghcr.io" in auths:
    sys.exit("ghcr.io VẪN còn trong auths — logout CHƯA có tác dụng.")
if "ghcr.io" in helpers:
    sys.exit("ghcr.io còn trong credHelpers — credential do helper giữ, "
             "phải xoá bằng chính helper đó.")
if store:
    # Store toàn cục giữ credential NGOÀI tệp này; vắng mặt trong `auths` không
    # chứng minh được gì. Fail-closed thay vì đoán.
    sys.exit("credsStore='%s' đang bật: credential nằm ngoài config.json. "
             "Xác minh bằng `docker-credential-%s list` rồi mới coi là đã xoá."
             % (store, store))
print("✓ không còn credential nào cho ghcr.io trong config.json")
PY
# ⚠️ Sau bước này, chạy lại `rollback-preflight.sh` sẽ ĐỎ với thông báo
# "CHƯA ĐĂNG NHẬP" — đó là trạng thái ĐÚNG và mong muốn, không phải hỏng hóc.
exec 9>&-   # nhả khoá của Step 0
```

### 8.2. KHÔNG rollback nửa vời

**One-way migrations** trong PLAN.md chain không reversible an toàn:
- `phase1_11_extend_profile_status_check_constraint` (CHECK extend)
- `phase1_15_drop_lead_id_unique_constraint`
- `phase2_02b_admission_path_round_not_null_swap_unique`
- `phase1_18_extend_confirmation_token_for_multi_action` (UNIQUE swap)
- `phase2_04_widen_score_precision`

Nếu cutover đã apply một trong 5 migration trên + phát hiện bug critical:
- ❌ KHÔNG `alembic downgrade` từng step.
- ❌ KHÔNG patch hot-fix trên schema mới (risk data drift).
- ✅ **Restore DB snapshot full + old images** (Phần 8.1) — chấp nhận mất data window cutover (admission đã frozen, không có write activity → mất 0 transaction).

**Ảnh ứng dụng — lùi CẢ BỐN, chỉ qua script** (lượt L1b, owner R147 Q-L1b-7):
- ❌ CẤM lùi lẻ (chỉ backend + celery, hoặc chỉ frontend): giao diện và backend phải cùng thế hệ hợp đồng menu (`nav-contract.json` ↔ `NAV_CONTRACT_VERSION`). Không có cờ nào mở lùi lẻ.
- ❌ CẤM `docker compose … up` bốn dịch vụ ứng dụng ngoài `scripts/rollback-up.sh` — lệnh gõ tay đi vòng cổng G4 và bước đo ảnh sau `up`.
- ❌ CẤM dựng riêng frontend ngoài `scripts/deploy.sh` (`compose up -d --build frontend`) — đi vòng cổng G2 (giao diện đòi hợp đồng mà backend đang chạy chưa đáp ứng).
- Lưới cuối (L2): giao diện tự kiểm hợp đồng (G5) và về menu cũ khi lệch.

### 8.3. Trigger rollback

| Severity | Action |
|---|---|
| Smoke test fail bất kỳ critical step trong Phần 7.3 | Rollback ngay theo Phần 8.1 |
| Error rate > 5% trong 30 phút post-unlock | Rollback ngay |
| Critical bug data corruption phát hiện | Rollback ngay |
| UX bug, no data corruption | Hot-fix forward trong 24h, KHÔNG rollback |

### 8.4. Post-rollback

- Communicate revert: email + Slack + in-app banner.
- Schedule post-mortem trong 72h.
- Standby team root cause + fix + reschedule cutover (target +14 days).
- Log worker có `Received unregistered task of type …` là bình thường, KHÔNG xoá hàng đợi: worker bản cũ gặp việc
  nền mà nó chưa có thì bỏ việc ấy. Ví dụ `refresh_due_appointments_task`: mất vài lượt tính lại hẹn vừa qua, không
  mất dữ liệu. Lên lại bản mới thì các lượt sau tự tính bù, vì tác vụ chọn lead theo cờ đang lệch chứ không theo giờ chạy.
- Lùi theo §8.1 thì `nginx/` trên đĩa còn là của bản cũ (Step 5). Trước lượt deploy kế tiếp phải trả nó về HEAD:
  `git restore --source=HEAD --staged --worktree -- nginx/`. Quên thì `deploy.sh` dừng ở Step 3, lúc chưa đổi gì, và kê ra
  các tệp còn khác. Lùi theo §8.5 thì không có bước này.

### 8.5. Lùi bản GIỮ NGUYÊN dữ liệu

Trang web gián đoạn khoảng nửa phút (đo trên máy thử) và không mất phần nhập sau lần sao lưu. Dùng khi đủ cả ba:

1. Dữ liệu không hỏng.
2. Migration của bản mới chỉ THÊM (bảng, cột có mặc định, quyền): không xoá, không đổi tên, không siết ràng buộc trên bảng cũ.
3. Bản cũ đã chạy thử trên lược đồ mới và bằng `docker-compose.yml` của bản mới, cả phần đọc lẫn các luồng GHI. Chỉ THÊM chưa đủ: cột mới có mặc định thì bản cũ vẫn ghi được, không báo lỗi, mà bản ghi có thể thiếu nghĩa (ví dụ lùi qua PR #816: nộp lại hồ sơ thì khu vực ưu tiên để trống). Mọi luồng như vậy phải ngừng được trong lúc chạy bản cũ.

Thiếu một điều ⇒ §8.1. Đã khôi phục CSDL theo §8.1 rồi thì ở đây chỉ còn dùng được `to-old`; lên lại bản mới thì phải deploy.

Lượt deploy đỏ thì xem nó đỏ ở bước nào (lượt gõ tay với `QLTS_SKIP_ROLLBACK_ASSET=1` không để lại tag: báo owner, đừng làm theo ba gạch dưới):

- Trước Step 6: CSDL chưa bị đụng, và `deploy.sh` tự mở lại bản cũ nếu đã dừng nó. Không có gì để lùi, trừ khi nó in `mở lại container cũ KHÔNG đạt` hay `mở lại container cũ CHƯA XÁC ĐỊNH`, hoặc nó chết mà chưa kịp in gì: lúc ấy chạy `to-old` bằng tag của chính lượt ấy, tức tag mang giờ nó chạy (giờ UTC). Không có tag nào như vậy thì đừng lùi: nó chưa dừng gì, tag mới nhất lúc ấy là của một lượt trước. Lượt đi tiếp sau một migration đỏ (`QLTS_DI_TIEP_SAU_MIGRATE_DO=1`) thì xem như đỏ ở Step 6.
- Step 6 hay Step 7: migration có thể đã chạy. Đọc lời `deploy.sh` in ra trước đã: nó báo `ĐÃ mở lại container CŨ` thì thôi, còn ứng dụng đang dừng thì nó ưu tiên đi tiếp bằng bản đã sửa. Đủ ba điều kiện trên, xét cả phần migration đã kịp chạy, mới chạy `to-old`, và chạy rồi thì không đi tiếp cách ấy được nữa, lên lại bằng deploy thường.
- Từ Step 8: cái đang chạy đã là bản mới. Đăng nhập được cũng phải `to-old` trước rồi mới deploy lại.

Mục này không khôi phục CSDL, không `alembic downgrade`, không dựng lại postgres hay redis (đang dừng thì chỉ bật lại). Nó vẫn có ghi CSDL: backend cũ lúc khởi động chạy `sync_notification_rules`, thêm quy tắc thông báo và kênh gửi mặc định mà danh mục của nó có còn CSDL thiếu; hàng đang có giữ nguyên.

**Trước khi chạy:**

- Báo người dùng ngừng các luồng ghi thiếu nghĩa ở điều 3, vì bản cũ vẫn nhận mà không báo gì.
- Cần đóng băng tuyển sinh thì gạt cần theo §6.1b TRƯỚC `to-old`, và mở băng SAU khi đã về bản mới hoặc đã deploy bản đã sửa. Đang ở bản cũ thì đừng chạy hai lệnh của §6.1b: lệnh dựng lại backend lấy ảnh `:latest`, tức ảnh bản mới; còn `nginx-apply.sh` gõ tay thì so ảnh nginx cũ với `nginx/` của bản mới, hai bản khác `nginx/` là nó từ chối.
- Còn thời gian thì làm bước 1–2 mục 6b của `Documents/PRODUCTION_DEPLOY_GUIDE.md` ngay trước `to-old` hay `to-new`, vì cả hai tạo lại celery-worker.

```bash
cd /opt/qlts || exit 1
# Tag của CHÍNH lượt deploy muốn lùi, dạng pre-<bản mới>-from-<bản cũ>-<giờ UTC của lượt ấy>: Step 3b của nó in ra, tìm lại bằng
# ls -d /opt/qlts-ops/rollback/pre-<8 chữ đầu của bản mới>-from-*
export QLTS_ROLLBACK_TAG="<tag ấy>"
bash scripts/rollback-keep-data.sh to-old
```

**Chỉ dòng `HOÀN TẤT` mới là xong**; các dòng `ĐẠT` ở giữa là lời của từng bước. Hai lệnh, cùng một `QLTS_ROLLBACK_TAG`:

| Muốn | Lệnh |
|---|---|
| Về bản cũ: bản đang chạy trước lượt deploy ấy | `bash scripts/rollback-keep-data.sh to-old` |
| Thôi không lùi, hoặc bản cũ không lên nổi: về lại bản mới mà lượt deploy ấy đưa lên | `bash scripts/rollback-keep-data.sh to-new` |

Trước khi rời bản mới, `to-old` giữ năm ảnh của nó dưới tag `kept-<SHA bản mới>`, bản kê nằm trong thư mục cùng tên; `to-new` dùng đúng bộ ảnh ấy. Ảnh nginx của nó không còn trên máy (có người đã dựng lại nginx, ví dụ để gạt cần đóng băng), hay còn mà được dựng từ một `nginx/` có sửa tay, thì script dựng lại từ `nginx/` của đúng bản ấy trong git, phần sửa tay không theo sang, xong rồi mới đổi bản. HEAD ở bản nào cũng được, kể cả khi một lượt deploy sau đó đã kéo nó đi rồi bị từ chối: tệp Compose và `nginx/` lấy từ git, theo hai bản của tag. Lùi xa hơn một bản thì lùi từng bản một, mỗi lần bằng tag của đúng lượt deploy ấy, và ba điều kiện trên phải đúng cho cả đoạn, kể cả phần migration mà một lượt deploy đỏ đã kịp chạy; sau một lượt đỏ như vậy thì `to-new` cũng phải xét lại ba điều ấy. Lượt deploy gõ tay với `QLTS_SKIP_ROLLBACK_ASSET=1` không để lại tag, script không biết có nó: đừng dùng mục này để lùi nó, báo owner. Dọn tag lùi cũ thì dọn cả `kept-…` và `qlts-nginx:truoc-ghim-…`.

Đang ở trọn bản cũ mà có bản đã sửa ⇒ deploy thẳng theo đường thường. Bản đã sửa phải còn đủ tệp migration của bản mới, vì CSDL vẫn ở mốc ấy: bỏ một thay đổi thì chỉ bỏ phần mã, giữ nguyên `Backend_FastAPI/alembic/versions/`. Thiếu tệp thì lượt deploy đỏ ở Step 6, lúc ứng dụng đã dừng. Hai lệnh trên không đổi, không thêm tệp nào trong kho, nên không có gì phải trả lại trước: mỗi lượt chạy trong một cây riêng, `/opt/qlts-ops/rollback/<tag>/qlts`, kế hoạch và nhật ký của nó cũng ở đó.

Dừng dở ở đâu cũng vậy (bước đỏ, Docker treo, rớt mạng, tắt máy): sửa nguyên nhân rồi chạy lại `to-old`, hoặc chạy `to-new`. Mỗi lệnh tự đưa năm dịch vụ và marker về trọn một bản, không cần biết lượt trước dừng ở bước nào. Lệnh hay mục khác mà các dòng `[ROLLBACK-UP]`, `[NGINX]`, `[ERROR]` gợi ý là viết cho §8.1, ở đây đừng làm theo. Đừng deploy lúc dở dang: `deploy.sh` thường tự dừng trước khi dựng ảnh, vì backend không chạy hoặc marker không còn khớp năm container; còn nếu nó đi tiếp được thì một container tạo dở có thể làm nó đỏ giữa chừng.

**Đang chạy mà muốn dừng:** bấm Ctrl-C, đợi dấu nhắc trở lại (tối đa 1 phút), rồi chạy lại. Bước nào treo cũng tự dừng sau 15 phút. Rớt mạng: nối lại, `cd` và `export` lại như khối lệnh trên (cửa sổ mới chưa có tag), rồi chạy lại đúng lệnh ấy; bước cuối của lượt trước còn chạy thì lượt mới tự đợi nó, quá 1 phút thì tự dừng nó, rồi đi tiếp.

- Báo đang có lượt deploy hay lượt đổi bản khác ⇒ script in ra ai đang giữ khoá. Chờ nó xong rồi chạy lại, đừng giết nó.
- Báo `chính cửa sổ lệnh này đang giữ khoá` ⇒ cửa sổ ấy đã chạy dòng lấy khoá, của §8.1 hay của `deploy.sh`: `exec 9>&-` rồi chạy lại.
- Báo Docker lỗi hoặc không trả lời ⇒ `systemctl status docker`; Docker trả lời lại rồi mới chạy lại.
- Báo `không có container redis` ⇒ có người đã xoá nó. Chưa có gì bị đổi. Chép nguyên lệnh script in ngay dưới dòng ấy để tạo lại nó, rồi chạy lại đúng lệnh vừa gõ: dữ liệu của redis nằm ở volume nên container mới dùng tiếp được. Thiếu container postgres, hay có hơn một container của một trong hai dịch vụ ấy, thì báo owner, đừng tự tạo lại, đừng xoá cái nào.
- Dòng `[NGINX-NEN]` báo đỏ ⇒ máy thiếu ảnh nền nginx của bản đích mà không kéo về được. Chưa có gì bị đổi: nối lại được mạng ngoài rồi chạy lại.
- Báo `ảnh nginx … không khớp nginx/ của nó trong git` ⇒ ảnh ấy từng được dựng từ một `nginx/` có sửa tay trên máy này. Chưa có gì bị đổi, chạy lại vẫn thế. Là ảnh của bản cũ thì mục này không đưa về bản ấy được: ở lại bản mới, đang dở thì chạy `to-new`, rồi báo owner. Là ảnh giữ cho bản mới thì về trọn bản cũ bằng `to-old`, rồi deploy lại bản mới.
- Báo `không so được ảnh nginx của bản …` ⇒ xem lý do ở ngay trên dòng ấy, thường là Docker lỗi. Chưa có gì bị đổi: chạy lại đúng lệnh ấy. Vẫn vậy thì làm như gạch trên.
- Bước nginx đỏ sau khi bốn dịch vụ ứng dụng đã đổi ⇒ trang web vẫn chạy, bằng nginx của bản vừa rời. Sửa nguyên nhân rồi chạy lại đúng lệnh ấy; vẫn đỏ thì chạy lệnh kia để về trọn bản vừa rời, rồi báo owner. Đừng dựng lại ảnh theo lệnh mà các dòng ở đó gợi ý, nó dựng từ `nginx/` của HEAD.
- Báo `máy đang ở bản … không phải bản nào của tag` ⇒ lấy nhầm tag: dùng tag bắt đầu bằng đúng những chữ mà dòng ấy in ra, trừ khi chính tag ấy vừa báo `CSDL đang ở mốc …`: lúc ấy làm theo gạch của câu đó.
- Báo `chỉ nhận tag của lượt gần nhất` ⇒ sau tag đang gõ còn một lượt chưa trọn; dùng đúng tag mà dòng ấy in ra, trừ khi chính tag ấy vừa báo `CSDL đang ở mốc …`: lúc ấy làm theo gạch dưới. Là một lượt deploy đỏ giữa chừng thì chạy `to-old`: về trọn một bản là đã lùi xong nó. Là một lượt đổi bản bỏ dở thì `to-old` hay `to-new` đều được, trừ lượt §8.1 đã khôi phục CSDL: chỉ `to-old`. Chỉ dùng tag cũ hơn khi còn muốn lùi xa hơn nữa. Bản của lượt gần nhất không lên nổi, mà ba điều kiện đúng cho cả đoạn, thì chuyển hẳn sang tag cũ hơn bằng hai lệnh sau rồi chạy `to-old`: `export QLTS_ROLLBACK_TAG="<tag cũ hơn>"` và `echo "$(date -u +%Y%m%dT%H%M%SZ) $QLTS_ROLLBACK_TAG" > /opt/qlts-ops/rollback/last-switch`.
- Báo `CSDL đang ở mốc …, còn thiếu migration của bản …` ⇒ CSDL cũ hơn bản đang muốn về, thường là vì đã được khôi phục từ một bản sao (§8.1). Chưa đổi bản nào. Chỉ còn về được bản cũ: `to-old` bằng tag bắt đầu bằng đúng những chữ mà dòng ấy in ra. Tag ấy lại bị từ chối thì chạy `mv /opt/qlts-ops/rollback/last-deploy.marker{,.stale-tay}` và hai lệnh ở gạch trên, rồi chạy lại `to-old`. Muốn bản mới thì deploy sau khi đã về trọn bản cũ.
- Báo `không đọc được mốc lược đồ của CSDL` ⇒ chưa đổi bản nào. Chưa ai khôi phục CSDL thì ĐỪNG khôi phục, làm vậy là mất mọi thứ nhập sau bản sao: thường chỉ là postgres chưa kịp trả lời, chạy lại đúng lệnh ấy là được; vẫn vậy thì báo owner. Đang khôi phục bằng một lệnh khác mà nó đứt hay báo lỗi thì nhiều bảng có thể còn trống dù trang web vẫn mở được: làm lại bằng lệnh của §8.1 Step 3 rồi mới chạy lại ở đây.
- Báo `backend còn lệnh chạy một lần` ⇒ dòng ấy in tên, lệnh và tuổi của nó. Lệnh `alembic …` là migration của một lượt deploy đứt giữa chừng: lượt ấy chết rồi mà nó vẫn chạy tiếp. Lệnh `…/docker-entrypoint.sh …`, ví dụ một cửa sổ `bash` ai đó mở, cũng chạy migration trước, xong thì nhật ký có dòng `Startup complete`. Đang chạy migration thì chờ nó xong rồi chạy lại, đừng giết nó; xem nó bằng `docker logs -f <tên>`. Nhật ký đứng yên lâu chưa phải là hỏng, migration dài cũng im; không chắc thì báo owner. Lệnh không chạy migration thì hỏi người mở nó rồi `docker stop <tên>`.
- Báo `không giữ được ảnh … của bản mới` ⇒ ảnh mà marker ghi không còn trên máy (có người dựng lại hay dọn ảnh). Chưa có gì bị đổi. Là ảnh nginx thì script đã thử dựng lại mà không được, thường vì không kéo được ảnh nền: nối lại được mạng ngoài rồi chạy lại. Vẫn phải lùi thì `mv /opt/qlts-ops/rollback/last-deploy.marker{,.stale-tay}` rồi chạy lại `to-old`: từ đó không còn `to-new`, muốn lên lại thì deploy.
- Báo một dịch vụ `không chạy liền được 30 giây` ⇒ nó vừa khởi động lại, hoặc chết rồi được dựng lên, lặp mãi. Chạy lại đúng lệnh ấy. Vẫn vậy thì xem `docker logs` của nó, không sửa được ngay thì chạy lệnh kia: trang web có thể vẫn vào được nhưng việc nền thì đứng. Là postgres hay redis thì lệnh kia không giúp được, vì bản nào cũng dùng chính container ấy: báo owner.
- Backend khởi động lại liên tục, nhật ký có `Can't locate revision` ⇒ bản cũ đang chạy bằng container không mang cờ tắt migration (ví dụ có người gõ tay `docker compose up` hay `docker start`). Dữ liệu không mất; chạy `to-old` bằng tag của lượt gần nhất: lượt deploy vừa đỏ, hoặc lượt vừa lùi.
- `to-new` báo `chưa lần nào giữ được ảnh của bản mới` ⇒ thường là lượt deploy đỏ giữa chừng, bản mới chưa lên trọn lần nào: chỉ về được bản cũ, và `to-old` đã báo trước điều ấy. Bản cũ cũng không lên nổi ⇒ deploy bản đã sửa: `deploy.sh` nhận khi backend đang chạy và marker còn khớp cả năm container, dù trang web đang hỏng. Nó dừng ở cổng menu (G2, backend không chạy) hay ở Step 3b (marker không khớp) thì báo owner, đừng gõ tay `docker compose up`.
- Đã làm mục 6b ⇒ sau cùng luôn kiểm `active_queues` (6b, "Sau khi tạo lại"), kể cả khi lệnh báo `CHƯA đổi gì`: celery-worker không bị tạo lại thì vẫn đang ngừng nhận việc, cho nó nghe lại theo "Cách lùi khi bỏ dở".
- Cả hai lệnh đều dùng tệp Compose của bản mới, nên biến môi trường bản mới thêm vào (ví dụ `TZ` của giao diện) có hiệu lực với cả ảnh cũ.

## 9. Go/No-Go Checklist

**MUST 100% PASS trước T-1d sign-off:**

### 9.1. Backup
- [ ] DB pg_dump verified offsite + restore rehearsal PASS.
- [ ] Uploads tar verified.
- [ ] Env/config bundle uploaded S3.
- [ ] Image tag pre-cutover pushed registry.

### 9.2. Staging rehearsal
- [ ] Migration chain apply lần 1 PASS trên staging clone.
- [ ] Migration chain apply lần 2 (idempotency) — diff với lần 1 = 0.
- [ ] 5 backfill scripts run PASS, exception count expected.
- [ ] E2E vận hành smoke test 8 critical journey PASS.
- [ ] Casbin matrix 4×14 PASS.
- [ ] Outbox worker rig (concurrency + crash recovery) PASS.
- [ ] Frontend full multi-NV E2E PASS.

### 9.3. Production readiness — Task 0 prerequisites (xem Phần 3.5)

5 infrastructure family Task 0 BẮT BUỘC ship + tested trên staging trước Go decision (6 tracker row vì T0-4 split):
- [ ] **T0-1** 2 env flag gates trong `docker-entrypoint.sh` — tested 9-case matrix (3 RUN_MIGRATIONS × 3 RUN_SYNC_NOTIFICATION_RULES) + 5 defensive variant (TRUE/FALSE/typo) PASS. Cutover combo `RUN_MIGRATIONS_ON_STARTUP=false` + `RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP=false` skip cả 2; default unset/true chạy alembic + sync_notification_rules như cũ.
- [ ] **T0-2** `ADMISSION_FROZEN` middleware shipped — nghiệm thu theo §6.2: Tier 4 xanh + hai smoke HTTP thật (backend trực tiếp và qua nginx) 0 lệch ở CẢ hai trạng thái. Phân loại router là **thế giới đóng**, nên router tuyển sinh mới chưa khai báo sẽ làm CI ĐỎ thay vì im lặng thoát. ĐỪNG chép danh sách tiền tố ra ngoài `admission_freeze.py`.
- [ ] **T0-3** Nginx admission block config (env-driven `NGINX_ADMISSION_FROZEN`) — nghiệm thu bằng **cặp request thật 200 ↔ 503** theo §6.1b, KHÔNG bằng `nginx -t` + reload smoke. `nginx -t` báo "syntax is ok" cho cả một config rỗng, và reload nạp lại đúng bản render cũ: bộ đôi ấy xanh ngay cả khi cần gạt không hề động đậy.
- [ ] **T0-4a** `dispatch_pending_outbox` skeleton scheduled 30s + worker registered + no-op safe before outbox table/model exists.
- [ ] **T0-4b** `dispatch_pending_outbox` real worker wiring shipped after B2 + M-1-19a + 3-step claim/dispatch/finalize tested.
- [ ] **T0-5** `POST /api/v2/admin/casbin/reload` endpoint shipped + admin-only `require_admin` + `ADMIN_WRITE` rate limit + audit log + `scope="current_process"` field. **Multi-worker reality**: fleet-wide reload = restart backend (§7.2 T+3:15); endpoint = current-process diagnostic only.

Misc readiness:
- [ ] Profile creation flow PLAN §3.3.g.1 implemented (Q11 resolved — auto-create draft + issue submit token).
- [ ] Maintenance window communicated 7d trước.
- [ ] Standby team confirmed availability.
- [ ] Rollback compose override file `docker-compose.rollback.yml` chuẩn bị sẵn (Phần 8.1 Cách B) HOẶC `docker-compose.yml` support env var image tag (Cách A).

### 9.4. Rollback readiness
- [ ] Rollback procedure documented + tested trên staging.
- [ ] Recovery time documented (Phần 5.5).
- [ ] Pre-cutover image tags verified pullable.

**Nếu bất kỳ checkbox FAIL → No-Go, reschedule cutover.**

## 10. Owner / Sign-off

### 10.0 Solo dev sign-off (Phase1-Hotfix-4 amend, 2026-05-07)

Per memory `solo-developer` + `solo-cutover-simple-data-import`: dự án này solo dev (1 owner). Multi-role sign-off table dưới đây originally thiết kế cho team-style cutover; cho solo cold cutover, các role consolidated thành single-owner sign-off với explicit waiver acceptance for the V3 effective gate (~99% direct + ~1% indirect via locked unit tests).

**Effective Go gate satisfied** thay vì literal 100% strict per V3 plan, với rationale:

| Gap class | Indirect coverage source | Acceptance |
|---|---|---|
| §B alt paths direct API | §F RBAC matrix 56/56 (auth/IDOR layer) + state machine 17/17 unit tests (business-rule transitions) | Multi-angle locked; recreate alt paths = redundant với existing test suite |
| §C C6 documents 3-tier resolution với items | PR #227 12/12 unit tests (resolver isolated) + §C2-4 curl earlier (audience filter narrowing) | Resolver behavior locked by unit tests independent of fixture items |
| §E best-effort dispatch log assertion | V3 plan itself: "log-only-not-asserted"; non-strict per spec; 3/3 reachable outbox events dispatched | Outbox path (CRITICAL) verified; log-only events explicitly outside V3 strict scope |

Sign-off table dưới đây applies to solo dev: cùng 1 owner xác nhận tất cả role-specific scope đã satisfied (full audit trail trong DAILY_LOG + REHEARSAL_LOG entries 2026-05-06/07).

### 10.1 Sign-off table

| Role | Signed by | Date | Decision (Go/No-Go) |
|---|---|---|---|
| Backend Lead | favouritekid (solo dev) | 2026-05-07 | GO Phase 7 Step B (gated user explicit signal) |
| Frontend Lead | favouritekid (solo dev) | 2026-05-07 | GO |
| DBA / Ops Lead | favouritekid (solo dev) | 2026-05-07 | GO |
| QA Lead | favouritekid (solo dev) | 2026-05-07 | GO (per Rehearsal #1/#2/#3 GREEN) |
| Product Owner | favouritekid (solo dev) | 2026-05-07 | GO |
| Admission Ops | favouritekid (solo dev) | 2026-05-07 | GO (no live admission intake — frozen 2026-05-01) |
| Legal/Compliance | N/A | 2026-05-07 | N/A — solo dev, no live live intake during refactor window |

**Sign-off evidence references**: `Documents/ADMISSION_DAILY_LOG.md` 2026-05-06/07 entries + `Documents/ADMISSION_REHEARSAL_LOG.md` Rehearsal #1/#2/#3 + Implementation Tracker Section 12 sign-off + 4 hotfix PRs (#228 status_history runtime writer, #229 payload-template parity, #230 status_history override, #231 deploy alignment).

**Sign-off scope per role:**
- **Backend Lead**: full scope v2.13.1 implementation + 26 migration + 14 code task + Task 0 prerequisites (Phần 3.5) + state service + outbox + multi-NV engine. Sign-off rằng code đã pass CI/test/lint trên `feat/admission-full-cutover` branch.
- **Frontend Lead**: i18n inline 25 keys + 14 status render + 5 component mới + multi-NV UX + typed `available_actions` contract. Sign-off rằng FE bundle production-ready.
- **DBA / Ops Lead**: backup/restore plan + 26 migration chain review + one-way migration risk acceptance + maintenance window schedule + rollback playbook + monitoring dashboard + Nginx admission block config (T0-3).
- **QA Lead**: E2E checklist + rehearsal protocol 2 lần + smoke test 8 critical journey sign-off + Casbin matrix 4×14 verified.
- **Product Owner**: Q1-Q10 decisions chốt (Q11 resolved trong PLAN §3.3.g.1) + multi-NV launch user-facing + maintenance window 4-6h communication.
- **Admission Ops** (vận hành admission daily): freeze window timing acceptable cho operational continuity + read-only allowed endpoints đáp ứng tham khảo officer trong window + post-cutover unlock procedure.
- **Legal/Compliance**: bypass consent in-app+email; Zalo/SMS gated `zalo_template_approved` flag (12 ZNS template approval roadmap).

**Rollback decision authority**: Backend Lead + DBA/Ops Lead **bất kỳ một** có thẩm quyền trigger rollback (Phần 8.3 trigger conditions). Product Owner + Admission Ops được notify, KHÔNG block rollback decision khi data corruption phát hiện.

---

**Appendix: file map sau cleanup 2026-05-01**

```
Documents/
├── ADMISSION_REFACTOR_PLAN.md            (KEEP — source of truth, v2.13.1)
├── ADMISSION_REFACTOR_RISK_REVIEW.md     (KEEP — evidence/risk log)
├── ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md  (THIS FILE — operations runbook)
├── ADMISSION_IMPLEMENTATION_TRACKER.md   (KEEP — daily progress tracker)
└── archive/
    ├── ADMISSION_MATRIX_MAPPING.md             (ARCHIVED 2026-05-01 — stale 2026-01-15 lệch với code; source of truth là code, không doc)
    ├── ADMISSION_MVP_CUTOVER_PLAN.md           (ARCHIVED — MVP rút scope mâu thuẫn full v2.13)
    ├── ADMISSION_STATE_MACHINE_IMPLEMENTATION_PLAN.md  (ARCHIVED — v3.1 historical)
    ├── ADMISSION_PIPELINE_SYNC_SOLUTION.md     (ARCHIVED — historical impl summary)
    ├── ADMISSION_MODULE_AUDIT_2026-04-27.md    (ARCHIVED — Wave 1+2 audit closed)
    └── PR_DRAFTS_2026-05-01.md                 (ARCHIVED — staged PR sequence không còn áp dụng)
```

**Event/pipeline projection source of truth = code** (4 file):
- `Backend_FastAPI/app/core/admission_event_mapping.py`
- `Backend_FastAPI/app/services/lead_admission_sync.py`
- `Backend_FastAPI/scripts/data/consultation_status_v3.csv`
- `Backend_FastAPI/scripts/data/allowed_transitions_v3.csv`

`ADMISSION_FULL_CUTOVER_PLAN.md` (DELETED 2026-05-01 — duplicate spec với REFACTOR_PLAN.md, không tạo full plan thứ hai).
