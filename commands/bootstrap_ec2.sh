#!/bin/bash

# One-time setup of a fresh Ubuntu 24.04 EC2 instance for this project:
# swap file, Docker Engine, project clone, .env files with random secrets
# and the production containers. It follows the steps of the README.
#
# Run it as root, for example from EC2 user data. It is safe to run again.
#
# Optional variables:
#   REPO_URL               - repository to deploy
#   SWAP_SIZE              - size of the swap file (default 2G)
#   API_USER, API_PASSWORD - Basic Auth login for the API docs (see generate_env.sh)

set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/KorJ4/py-fastapi-homework-5-ec2-deploy-task.git}"
APP_USER="ubuntu"
APP_DIR="/home/${APP_USER}/src/py-fastapi-homework-5-ec2-deploy-task"
SWAP_SIZE="${SWAP_SIZE:-2G}"

echo "==> Swap file (${SWAP_SIZE})"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
    fallocate -l "$SWAP_SIZE" /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab

echo "==> Docker Engine"
if ! command -v docker > /dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y ca-certificates curl git openssl
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    # shellcheck source=/dev/null
    codename="$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc]" \
        "https://download.docker.com/linux/ubuntu ${codename} stable" > /etc/apt/sources.list.d/docker.list
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
usermod -aG docker "$APP_USER"

echo "==> Project in ${APP_DIR}"
sudo -u "$APP_USER" mkdir -p "$(dirname "$APP_DIR")"
if [ ! -d "${APP_DIR}/.git" ]; then
    sudo -u "$APP_USER" git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
sudo -u "$APP_USER" env API_USER="${API_USER:-}" API_PASSWORD="${API_PASSWORD:-}" bash commands/generate_env.sh

echo "==> Containers"
# On the first boot the images are built while the CPU is busy, so a health check can time out;
# the second run starts the services that were left waiting.
if ! docker compose -f docker-compose-prod.yml up -d --build; then
    sleep 30
    docker compose -f docker-compose-prod.yml up -d
fi

echo "==> Done. The API is available on port 80 of this instance."
