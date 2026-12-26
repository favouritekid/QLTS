#!/bin/bash
# dung-ui.sh — dựng bản chạy thật trên máy GitHub dùng một lần: ảnh giao diện từ frontend/Dockerfile, máy chủ từ Backend_FastAPI/Dockerfile,
# CSDL và Redis tạm, dữ liệu giả. Cùng tên container và cổng với ui.sh nên dùng chung kịch bản bấm thử.
set -euo pipefail
[ "${GITHUB_ACTIONS:-}" = true ] || { echo "chỉ chạy trên máy GitHub" >&2; exit 2; }
KIT="$(cd "$(dirname "$0")" && pwd)"; GOC="${GOC:-$GITHUB_WORKSPACE}"; NHAP="$RUNNER_TEMP/ui"; P=olead-ui; CONG=3196
mkdir -p "$NHAP"
hong() { echo "LỖI: $1"; for c in be fe; do echo "--- $P-$c"; docker logs --tail 60 "$P-$c" 2>&1 || true; done; exit 1; }

echo "== dựng ảnh $(date +%T)"
docker build --progress=plain -t $P-anh-be "$GOC/Backend_FastAPI" > "$NHAP/be.log" 2>&1 & be=$!
docker build --progress=plain --build-arg NEXT_PUBLIC_API_URL=http://127.0.0.1:$CONG --build-arg NEXT_PUBLIC_SOCKET_URL=http://127.0.0.1:$CONG \
  -t $P-anh-fe "$GOC/frontend" > "$NHAP/fe.log" 2>&1 || { tail -60 "$NHAP/fe.log"; echo "LỖI: ảnh giao diện"; exit 1; }
wait $be || { tail -60 "$NHAP/be.log"; echo "LỖI: ảnh máy chủ"; exit 1; }
grep -m1 -F 'npx next build --webpack' "$NHAP/fe.log"; grep -m1 -E 'Compiled (successfully|with warnings)' "$NHAP/fe.log"

ngau() { openssl rand -hex "${1:-32}"; }
printf 'Thu-%sAa1!' "$(ngau 9)" > "$NHAP/mat-khau.txt"
{
  echo APP_ENV=development; echo LOG_LEVEL=INFO; echo AUTO_SYNC_TEMPLATES=true
  echo DATABASE_URL=postgresql+asyncpg://test:test@127.0.0.1:5432/qlts_dev
  echo REDIS_URL=redis://127.0.0.1:6379/1; echo CELERY_BROKER_URL=redis://127.0.0.1:6379/2; echo CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/3
  echo "SECRET_KEY=$(ngau)"; echo "JWT_SECRET_KEY=$(ngau)"; echo "DEVICE_FINGERPRINT_SALT=$(ngau)"; echo "MFA_BACKUP_CODE_PEPPER=$(ngau)"
  echo "MFA_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')"
  echo MAIL_USERNAME=ui-thu@example.com; echo MAIL_PASSWORD=ui-thu-gia; echo MAIL_FROM=ui-thu@example.com; echo MAIL_SERVER=smtp.invalid
  echo FRONTEND_URL=http://127.0.0.1:$CONG; echo CORS_ORIGINS=http://127.0.0.1:$CONG
  echo HIBP_CHECK_ENABLED=false; echo 'MFA_ENFORCE_ROLES=[]'; echo PYTHONDONTWRITEBYTECODE=1
  echo "UI_PASSWORD=$(cat "$NHAP/mat-khau.txt")"
} > "$NHAP/be.env"

echo "== dựng CSDL, Redis, máy chủ, giao diện $(date +%T)"
docker run -d --name $P-pg --add-host backend:127.0.0.1 -p 127.0.0.1:$CONG:3001 --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=qlts_dev postgres:16-alpine \
  -c fsync=off -c synchronous_commit=off -c full_page_writes=off > /dev/null
docker run -d --name $P-rd --network container:$P-pg redis:7-alpine > /dev/null
for _ in $(seq 1 60); do docker exec $P-pg pg_isready -h 127.0.0.1 -U test -d qlts_dev > /dev/null 2>&1 && break; sleep 0.5; done
docker run -d --name $P-be --network container:$P-pg --env-file "$NHAP/be.env" -v "$GOC/Backend_FastAPI:/src:ro" -v "$KIT:/kit:ro" \
  --entrypoint bash $P-anh-be -c '
    set -e; mkdir -p /tmp/app; cp -a /src/. /tmp/app/; cd /tmp/app
    alembic upgrade head; python /kit/seed_dot_sau.py --users
    exec uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1' > /dev/null
# 512m = giới hạn của service frontend trong docker-compose.yml.
docker run -d --name $P-fe --network container:$P-pg --memory 512m -v "$KIT:/kit:ro" -e HOSTNAME=127.0.0.1 -e PORT=3000 \
  -e BACKEND_URL=http://127.0.0.1:8000 -e BACKEND_INTERNAL_URL=http://127.0.0.1:8000 $P-anh-fe \
  sh -c '(node /kit/proxy.js &) && exec node server.js' > /dev/null

ok=0; a=-; b=-
for _ in $(seq 1 150); do
  [ "$(docker inspect -f '{{.State.Running}}' $P-be)" = true ] || hong "máy chủ dừng"
  a=$(curl -s -o /dev/null -w '%{http_code}' -m 10 http://127.0.0.1:$CONG/login || true)
  b=$(curl -s -o /dev/null -w '%{http_code}' -m 10 http://127.0.0.1:$CONG/api/pipeline/all || true)
  if [ "$a" = 200 ] && { [ "$b" = 401 ] || [ "$b" = 403 ]; }; then ok=1; break; fi
  sleep 2
done
[ "$ok" = 1 ] || hong "không sẵn sàng (login=$a api=$b)"
echo "SẴN SÀNG (login 200, API chưa đăng nhập $b) $(date +%T)"
