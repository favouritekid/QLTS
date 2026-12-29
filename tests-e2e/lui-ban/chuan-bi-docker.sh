#!/usr/bin/env bash
# Diễn tập lùi bản — đưa Docker của runner CI về GẦN máy chủ thật: Docker Engine đúng bản ghim, kho ảnh containerd.
#
# Vì sao: với kho containerd, ID ảnh là digest của index nên đổi sau MỖI lần build; script lùi so ID ảnh (kể cả nginx).
# Diễn tập trên kho overlay2 mặc định của runner sẽ ra ID giống nhau và che mất bước "áp nginx ảnh ghim".
#
# Chỉ chạy trên runner GitHub dùng một lần (script thay gói Docker và khởi động lại dịch vụ Docker).
set -euo pipefail

BAN_GHIM="${DOCKER_BAN_GHIM:-29.6.1}"
# Compose: từ 5.4 / 5.5 cách so ảnh đổi ("prevent unnecessary container recreation") — dựng lại nginx mà nội dung không đổi thì `up -d`
# KHÔNG thay container nữa, và chốt so ID ảnh (G2) của nginx-apply.sh báo đỏ. Máy chủ còn ở bản trước đó (lượt deploy 24-12 vẫn dựng lại
# nginx khi nội dung không đổi) ⇒ ghim bản cuối trước thay đổi, cùng thời với Docker 29.6.1.
COMPOSE_BAN_GHIM="${COMPOSE_BAN_GHIM:-5.3.1}"

[ "${CHO_PHEP_DIEN_TAP_LUI:-0}" = "1" ] || { echo "thiếu CHO_PHEP_DIEN_TAP_LUI=1" >&2; exit 2; }
[ "${GITHUB_ACTIONS:-}" = "true" ] && [ "${RUNNER_ENVIRONMENT:-}" = "github-hosted" ] \
    || { echo "chỉ chạy trên runner GitHub dùng một lần" >&2; exit 2; }
[ "$(id -u)" = "0" ] || { echo "cần chạy bằng root" >&2; exit 2; }

echo "DO|docker-truoc|$(docker version -f '{{.Server.Version}}')"

if [ "$(docker version -f '{{.Server.Version}}')" != "$BAN_GHIM" ] || [ "$(docker compose version --short)" != "$COMPOSE_BAN_GHIM" ]; then
    . /etc/os-release
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL --retry 3 https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker-dien-tap.asc
    chmod a+r /etc/apt/keyrings/docker-dien-tap.asc
    nguon=/etc/apt/sources.list.d/docker-dien-tap.list
    # Một nguồn duy nhất cho kho Docker: hai dòng cùng kho khác khoá ký làm apt từ chối cả hai.
    { grep -rlsF 'download.docker.com' /etc/apt/sources.list.d || true; } | xargs -r rm -f --
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker-dien-tap.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" > "$nguon"
    apt-get update -qq -o Dir::Etc::sourcelist="$nguon" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0
    ban=$(apt-cache madison docker-ce | awk -v v="$BAN_GHIM" -F'|' '{gsub(/ /, "", $2)} $2 ~ ("^5:" v "-") && !x++ {print $2}')
    [ -n "$ban" ] || { echo "::error::kho Docker không có bản $BAN_GHIM"; exit 1; }
    ban_c=$(apt-cache madison docker-compose-plugin | awk -v v="$COMPOSE_BAN_GHIM" -F'|' '{gsub(/ /, "", $2)} $2 ~ ("^" v "-") && !x++ {print $2}')
    [ -n "$ban_c" ] || { echo "::error::kho Docker không có Compose $COMPOSE_BAN_GHIM"; exit 1; }
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades --allow-change-held-packages \
        -o Dpkg::Options::=--force-confold \
        "docker-ce=$ban" "docker-ce-cli=$ban" containerd.io docker-buildx-plugin "docker-compose-plugin=$ban_c" >/dev/null
fi

# Bật kho containerd, GIỮ các khoá runner đặt sẵn (cgroup-parent…).
python3 - <<'PY'
import json, os
p = "/etc/docker/daemon.json"
d = {}
if os.path.exists(p):
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
d.setdefault("features", {})["containerd-snapshotter"] = True
tam = p + ".tam"
os.makedirs(os.path.dirname(p), exist_ok=True)
with open(tam, "w", encoding="utf-8") as f:
    json.dump(d, f)
os.replace(tam, p)
PY
# Khởi động lại ngay sau khi gói vừa tự bật dịch vụ thì thỉnh thoảng hụt (đã gặp) ⇒ thử tối đa ba lần, in lý do mỗi lần hụt.
for lan in 1 2 3; do
    if systemctl restart docker && docker version >/dev/null 2>&1; then break; fi
    echo "DO|khoi-dong-docker-hut|lần $lan"
    journalctl -u docker --no-pager -o cat -n 12 | cut -c1-220 || true
    [ "$lan" -lt 3 ] || { echo "::error::Docker không khởi động lại được"; exit 1; }
    systemctl reset-failed docker.service docker.socket containerd.service || true
    sleep 5
done

co=$(docker version -f '{{.Server.Version}}')
kho=$(docker info -f '{{.Driver}} {{json .DriverStatus}}')
echo "DO|docker|$co"
echo "DO|compose|$(docker compose version --short)"
echo "DO|buildx|$(docker buildx version | awk '{print $2}')"
[ "$co" = "$BAN_GHIM" ] || { echo "::error::Docker đang chạy $co, cần $BAN_GHIM"; exit 1; }
[ "$(docker compose version --short)" = "$COMPOSE_BAN_GHIM" ] || { echo "::error::Compose không phải $COMPOSE_BAN_GHIM"; exit 1; }
case "$kho" in
    *io.containerd.snapshotter*) echo "DO|kho-anh|containerd" ;;
    *) echo "::error::kho ảnh không phải containerd"; exit 1 ;;
esac
