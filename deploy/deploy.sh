#!/usr/bin/env bash
# Build the image locally, push it to Docker Hub, then pull and restart it on the VM.
# Usage: ./deploy/deploy.sh
set -euo pipefail

IMAGE="maazmlr/hotels-docs-rag"
VM="ubuntu@161.118.191.36"
SSH_KEY="$HOME/Downloads/ssh-key-2025-10-31.key"
URL="https://mail.techxaura.pro/api/schema/"

cd "$(dirname "$0")/.."

TAG="$(git rev-parse --short HEAD)"
if [ -n "$(git status --porcelain)" ]; then
    TAG="$TAG-dirty"
fi

echo "==> Building $IMAGE:latest ($TAG)"
docker --context default build --network=host --platform linux/amd64 \
    -t "$IMAGE:latest" -t "$IMAGE:$TAG" .

echo "==> Pushing to Docker Hub"
docker --context default push "$IMAGE:latest"
docker --context default push "$IMAGE:$TAG"

echo "==> Deploying on VM"
ssh -i "$SSH_KEY" -o BatchMode=yes "$VM" \
    'cd ~/hotels && sudo docker compose pull web && sudo docker compose up -d web && sudo docker image prune -f >/dev/null'

echo "==> Checking $URL"
for _ in $(seq 20); do
    if curl -fsS -o /dev/null "$URL"; then
        echo "==> Deployed $TAG, site is up"
        exit 0
    fi
    sleep 3
done

echo "!! Site did not respond. Recent web logs:"
ssh -i "$SSH_KEY" -o BatchMode=yes "$VM" 'cd ~/hotels && sudo docker compose logs web --tail 30'
exit 1
