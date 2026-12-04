#!/usr/bin/env bash
# =============================================================================
# SnapVault - automated server setup (Ubuntu 22.04 / 24.04)
#
# Installs Python 3 + venv + Nginx, copies the app to /opt/snapvault,
# runs it with Gunicorn (systemd, port 5000) behind Nginx (port 80).
#
# Safe to run many times (idempotent). After it runs once, the services are
# "enabled", so a Golden AMI made from this server starts the app on boot.
#
# Usage 1 - from inside the cloned repo:
#   sudo S3_BUCKET_NAME=my-bucket AWS_REGION=ap-south-1 bash deploy/setup.sh
#
# Usage 2 - as EC2 User Data (no repo on the server yet):
#   #!/bin/bash
#   export REPO_URL=https://github.com/<you>/pakretail-snapvault-app.git
#   export S3_BUCKET_NAME=my-bucket AWS_REGION=ap-south-1
#   curl -fsSL https://raw.githubusercontent.com/<you>/pakretail-snapvault-app/main/deploy/setup.sh | bash
# =============================================================================
set -euo pipefail

APP_NAME="snapvault"
APP_DIR="/opt/${APP_NAME}"
SRC_CLONE_DIR="/opt/${APP_NAME}-src"
APP_USER="${APP_NAME}"
APP_PORT="${PORT:-5000}"
REPO_URL="${REPO_URL:-}"
REPO_BRANCH="${REPO_BRANCH:-main}"

log() { echo -e "\n\033[1;34m[setup]\033[0m $*"; }

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run as root: sudo bash deploy/setup.sh" >&2
  exit 1
fi

# ---------- 1. System packages ----------
log "1/7 Installing packages (python3, venv, pip, nginx, git)..."
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=a          # stops the Ubuntu 24.04 "restart services?" prompt
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx git rsync curl

# ---------- 2. Find the source code ----------
log "2/7 Locating application source..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || echo "")"
SRC_DIR=""
if [[ -n "${SCRIPT_DIR}" && -f "${SCRIPT_DIR}/../app.py" ]]; then
  SRC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
elif [[ -n "${REPO_URL}" ]]; then
  if [[ -d "${SRC_CLONE_DIR}/.git" ]]; then
    git -C "${SRC_CLONE_DIR}" fetch --all --quiet
    git -C "${SRC_CLONE_DIR}" reset --hard "origin/${REPO_BRANCH}" --quiet
  else
    rm -rf "${SRC_CLONE_DIR}"
    git clone --branch "${REPO_BRANCH}" "${REPO_URL}" "${SRC_CLONE_DIR}"
  fi
  SRC_DIR="${SRC_CLONE_DIR}"
elif [[ -f "${APP_DIR}/app.py" ]]; then
  SRC_DIR=""   # app already installed (e.g. Golden AMI) - just refresh services
else
  echo "Cannot find app.py. Run this script from the repo, or set REPO_URL." >&2
  exit 1
fi
echo "Source: ${SRC_DIR:-already in ${APP_DIR}}"

# ---------- 3. App user + copy files ----------
log "3/7 Creating app user and copying files to ${APP_DIR}..."
id -u "${APP_USER}" &>/dev/null || useradd --system --home "${APP_DIR}" --shell /usr/sbin/nologin "${APP_USER}"
mkdir -p "${APP_DIR}"
if [[ -n "${SRC_DIR}" ]]; then
  rsync -a --delete \
    --exclude ".git" --exclude "venv" --exclude ".env" --exclude "__pycache__" \
    "${SRC_DIR}/" "${APP_DIR}/"
fi

# ---------- 4. Python virtual environment ----------
log "4/7 Creating virtualenv and installing requirements..."
[[ -d "${APP_DIR}/venv" ]] || python3 -m venv "${APP_DIR}/venv"
"${APP_DIR}/venv/bin/pip" install --quiet --upgrade pip
"${APP_DIR}/venv/bin/pip" install --quiet -r "${APP_DIR}/requirements.txt"

# ---------- 5. .env file (no AWS keys - the IAM Role gives credentials) ----------
log "5/7 Writing ${APP_DIR}/.env..."
if [[ -n "${S3_BUCKET_NAME:-}" ]]; then
  cat > "${APP_DIR}/.env" <<EOF
S3_BUCKET_NAME=${S3_BUCKET_NAME}
AWS_REGION=${AWS_REGION:-ap-south-1}
PORT=${APP_PORT}
EOF
elif [[ ! -f "${APP_DIR}/.env" ]]; then
  cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
  echo "WARNING: S3_BUCKET_NAME not given. Edit ${APP_DIR}/.env, then: sudo systemctl restart ${APP_NAME}"
fi
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
chmod 640 "${APP_DIR}/.env"

# ---------- 6. systemd service for Gunicorn ----------
log "6/7 Creating systemd service (Gunicorn on 127.0.0.1:${APP_PORT})..."
WORKERS=$(( $(nproc) * 2 + 1 ))
cat > "/etc/systemd/system/${APP_NAME}.service" <<EOF
[Unit]
Description=SnapVault Flask app (Gunicorn)
After=network-online.target
Wants=network-online.target

[Service]
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/venv/bin/gunicorn --workers ${WORKERS} --bind 127.0.0.1:${APP_PORT} --timeout 60 --access-logfile - app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${APP_NAME}" >/dev/null
systemctl restart "${APP_NAME}"

# ---------- 7. Nginx reverse proxy ----------
log "7/7 Configuring Nginx (port 80 -> ${APP_PORT})..."
cp "${APP_DIR}/deploy/nginx.conf" "/etc/nginx/sites-available/${APP_NAME}"
sed -i "s/127.0.0.1:5000/127.0.0.1:${APP_PORT}/g" "/etc/nginx/sites-available/${APP_NAME}"
ln -sf "/etc/nginx/sites-available/${APP_NAME}" "/etc/nginx/sites-enabled/${APP_NAME}"
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable nginx >/dev/null
systemctl restart nginx

# ---------- Check ----------
sleep 2
if curl -fsS "http://127.0.0.1/health" >/dev/null; then
  log "DONE. App is healthy:"
  curl -s "http://127.0.0.1/health"; echo
else
  echo "Health check failed. See: sudo journalctl -u ${APP_NAME} -n 50" >&2
  exit 1
fi
