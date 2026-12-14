#!/usr/bin/env bash
#
# Module 45: production deployment installer for BL-DCMS.
#
# Installs Nginx (if missing), installs the Gunicorn systemd unit, installs the Nginx site
# config, stops the development servers (Vite + standalone Uvicorn) this replaces, and starts
# the production services. Idempotent - safe to re-run.
#
# Must be run as root:
#   sudo bash deploy/install_production.sh
#
# What this does NOT do (deliberately, see Documentation/DEPLOYMENT.md):
#   - Does not create a systemd unit for Vite - there is no production Vite process; the
#     Dashboard is a static build served by Nginx.
#   - Does not touch PostgreSQL configuration.
#   - Does not rotate DATABASE_URL - only JWT_SECRET_KEY was freshly generated for this
#     deployment (baked into the systemd unit's Environment=, not into source code).

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "This script must be run as root: sudo bash deploy/install_production.sh" >&2
    exit 1
fi

BACKEND_DIR="/home/elsbl/Checksheet/backend"
DASHBOARD_DIR="/home/elsbl/Checksheet/Dashboard"
DEPLOY_DIR="${BACKEND_DIR}/deploy"

echo "==> 1/7: Installing Nginx (skipped if already present)"
if ! command -v nginx >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y nginx
else
    echo "    nginx already installed: $(nginx -v 2>&1)"
fi

echo "==> 2/7: Verifying the Dashboard production build exists"
if [[ ! -f "${DASHBOARD_DIR}/dist/index.html" ]]; then
    echo "Error: ${DASHBOARD_DIR}/dist/index.html not found. Run 'npm run build' in ${DASHBOARD_DIR} first." >&2
    exit 1
fi
echo "    found ${DASHBOARD_DIR}/dist/index.html"

echo "==> 2b/7: Granting Nginx (www-data) traversal into /home/elsbl"
# /home/elsbl is 750 by default (owner-only) - every directory below it down to dist/index.html
# is already 775/664 (group/other readable), so this one non-recursive bit is the only thing
# blocking www-data from reaching the build output. This grants execute (traversal) only, not
# read - www-data still cannot list /home/elsbl's contents (`ls /home/elsbl` still fails for it),
# it can only walk through to a path it's already been given, matching the standard fix for this
# exact "Nginx 403 serving from a home directory" situation.
chmod o+x /home/elsbl

echo "==> 3/7: Stopping development servers this deployment replaces"
pkill -f "venv/bin/uvicorn main:app" 2>/dev/null && echo "    stopped standalone dev Uvicorn" || echo "    dev Uvicorn was not running"
pkill -f "node .*/Dashboard/node_modules/.bin/vite" 2>/dev/null && echo "    stopped Vite dev server" || echo "    Vite dev server was not running"
sleep 1

echo "==> 4/7: Installing the Gunicorn systemd unit"
cp "${DEPLOY_DIR}/systemd/bldcms-backend.service" /etc/systemd/system/bldcms-backend.service
systemctl daemon-reload

echo "==> 5/7: Installing the Nginx site config"
mkdir -p /etc/nginx/bldcms
cp "${DEPLOY_DIR}/nginx/security_headers.conf" /etc/nginx/bldcms/security_headers.conf
cp "${DEPLOY_DIR}/nginx/bldcms.conf" /etc/nginx/sites-available/bldcms.conf
mkdir -p /etc/nginx/sites-enabled
ln -sf /etc/nginx/sites-available/bldcms.conf /etc/nginx/sites-enabled/bldcms.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t

echo "==> 6/7: Starting/enabling services (auto-start on boot, auto-restart on crash)"
systemctl enable --now bldcms-backend
systemctl enable --now nginx
systemctl reload nginx

echo "==> 7/7: Waiting for the backend to come up"
for i in $(seq 1 15); do
    if curl -fs http://127.0.0.1:8080/ >/dev/null 2>&1; then
        echo "    backend is responding"
        break
    fi
    sleep 1
done

echo
echo "Done."
systemctl --no-pager status bldcms-backend | head -5
echo
systemctl --no-pager status nginx | head -5
echo
echo "Dashboard should now be reachable at: http://$(hostname -I | awk '{print $1}')/"
echo "Remember: the Android app's local.properties API_BASE_URL must point at this same origin"
echo "(port 80, no :8080) now that the backend only binds to 127.0.0.1 - see Documentation/DEPLOYMENT.md."
