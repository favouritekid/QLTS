#!/usr/bin/env bash
# Diễn tập lùi bản — dựng ảnh của MỘT phần (backend | frontend) ở MỘT bản (cu | moi) từ mã ghim, rồi đóng gói.
# Các job kịch bản nạp lại gói này nên không phải dựng lần nào nữa.
set -euo pipefail

: "${PHAN:?}" "${BAN:?}" "${SHA_CU:?}" "${SHA_MOI:?}" "${TEN_MIEN_THU:?}" "${RUNNER_TEMP:?}"
case "$BAN" in
    cu) sha="$SHA_CU" ;;
    moi) sha="$SHA_MOI" ;;
    *) echo "::error::BAN phải là cu hoặc moi"; exit 1 ;;
esac

src="$RUNNER_TEMP/src-$BAN"
ra="$RUNNER_TEMP/anh"
mkdir -p "$ra"
git worktree add --detach "$src" "$sha" >/dev/null
[ "$(git -C "$src" rev-parse HEAD)" = "$sha" ] || { echo "::error::cây mã lệch SHA ghim"; exit 1; }
echo "DO|ma-nguon-$BAN|$sha"

case "$PHAN" in
    backend)
        docker build --progress=plain -t "dt-backend:$BAN" "$src/Backend_FastAPI"
        ds=("dt-backend:$BAN")
        # Ở máy chủ thật, ba dịch vụ dùng chung Dockerfile nhưng là BA ảnh khác ID (Compose dựng riêng từng dịch vụ).
        # Giữ đúng điều đó: script lùi phải nhặt đúng ảnh của từng dịch vụ chứ không phải "ảnh nào cũng được".
        for s in celery-worker celery-beat; do
            printf 'FROM dt-backend:%s\nLABEL dien-tap.dich-vu=%s\n' "$BAN" "$s" | docker build -q -t "dt-$s:$BAN" - >/dev/null
            ds+=("dt-$s:$BAN")
        done
        ;;
    frontend)
        docker build --progress=plain --build-arg "NEXT_PUBLIC_API_URL=https://$TEN_MIEN_THU" \
            --build-arg "NEXT_PUBLIC_SOCKET_URL=https://$TEN_MIEN_THU" --build-arg "QLTS_GIT_SHA=$sha" \
            -t "dt-frontend:$BAN" "$src/frontend"
        ds=("dt-frontend:$BAN")
        ;;
    *) echo "::error::PHAN phải là backend hoặc frontend"; exit 1 ;;
esac

for a in "${ds[@]}"; do echo "DO|id-$a|$(docker image inspect -f '{{.Id}}' "$a")"; done
so_id=$(for a in "${ds[@]}"; do docker image inspect -f '{{.Id}}' "$a"; done | sort -u | wc -l)
[ "$so_id" = "${#ds[@]}" ] || { echo "::error::các ảnh phải khác ID (có $so_id / ${#ds[@]})"; exit 1; }

docker save "${ds[@]}" | zstd -q -T0 -3 -o "$ra/$PHAN-$BAN.tar.zst"
echo "DO|goi-$PHAN-$BAN|$(stat -c %s "$ra/$PHAN-$BAN.tar.zst") byte"
