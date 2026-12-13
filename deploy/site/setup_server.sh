#!/usr/bin/env bash
# One-time setup of the school-site server (Ubuntu 24.04), run as root:
#   bash setup_server.sh school.example.ir admin@example.ir
# Before: the domain points to this server; the code is copied to /srv/parnian/web (rsync from the laptop, see README).
# What it does: security updates (automatic), firewall (only SSH/HTTP/HTTPS), fail2ban, SSH hardening (only if a
# key is installed), Python environment, gunicorn + nginx + HTTPS (Let's Encrypt), background services
# (backups hourly, online-class attendance, birthday messages), log rotation.
set -euo pipefail
DOMAIN="${1:?domain, e.g. school.example.ir}"
EMAIL="${2:?e-mail for the SSL certificate}"
APP=/srv/parnian
HERE="$(cd "$(dirname "$0")" && pwd)"
# a test server without a domain: give its IP address instead → plain HTTP, no certificate (test only, never for launch)
IPONLY=0
if [[ "$DOMAIN" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then IPONLY=1; fi

echo "== 1. system packages + automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get upgrade -y
apt-get install -y python3 python3-venv python3-dev build-essential nginx certbot python3-certbot-nginx \
  ufw fail2ban unattended-upgrades sqlite3 rsync curl
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF
cat > /etc/apt/apt.conf.d/52parnian-upgrades <<'EOF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";
EOF

echo "== 2. firewall: only SSH (rate limited), HTTP, HTTPS"
ufw default deny incoming
ufw default allow outgoing
ufw limit 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "== 3. fail2ban (blocks repeated SSH password guessing)"
cat > /etc/fail2ban/jail.d/parnian.conf <<'EOF'
[sshd]
enabled = true
maxretry = 5
bantime = 1h
EOF
systemctl enable --now fail2ban
systemctl restart fail2ban

echo "== 4. SSH: keys only (only when a key is already installed, so nobody is locked out)"
if ls /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys >/dev/null 2>&1 && \
   [ -s "$(ls /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null | head -1)" ]; then
  cat > /etc/ssh/sshd_config.d/50-parnian.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
MaxAuthTries 4
EOF
  systemctl reload ssh || systemctl reload sshd || true
else
  echo "   (no SSH key found — password login left on; install a key and run this script again)"
fi

echo "== 5. app user, folders, Python environment"
id parnian >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin parnian
mkdir -p "$APP"/{web,data/app/media,data/app/secrets,data/app/logs,backups}
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install --upgrade pip ${PIP_INDEX_URL:+--index-url "$PIP_INDEX_URL"}
"$APP/venv/bin/pip" install -r "$APP/web/requirements.txt" ${PIP_INDEX_URL:+--index-url "$PIP_INDEX_URL"}

echo "== 6. settings (/etc/parnian.env, readable only by root and the app)"
if [ ! -f /etc/parnian.env ]; then
  SECRET=$("$APP/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(64))')
  if [ "$IPONLY" = 1 ]; then
    HOSTS="${DOMAIN}"; ORIGINS="http://${DOMAIN}"
  else
    HOSTS="${DOMAIN},www.${DOMAIN}"; ORIGINS="https://${DOMAIN},https://www.${DOMAIN}"
  fi
  cat > /etc/parnian.env <<EOF
PARNIAN_DEBUG=0
PARNIAN_SECRET_KEY=${SECRET}
PARNIAN_ALLOWED_HOSTS=${HOSTS}
PARNIAN_CSRF_ORIGINS=${ORIGINS}
PARNIAN_DB=${APP}/data/app/parnian_app.sqlite3
PARNIAN_BACKUP_DIR=${APP}/backups
PARNIAN_XACCEL=1
PARNIAN_2FA_ENFORCE=1
PARNIAN_HSTS_SECONDS=2592000
EOF
  if [ "$IPONLY" = 1 ]; then
    printf 'PARNIAN_TEST_HTTP=1\nPARNIAN_SSL_REDIRECT=0\nPARNIAN_HSTS_SECONDS=0\nPARNIAN_2FA_ENFORCE=0\n' >> /etc/parnian.env
  fi
fi
chown root:parnian /etc/parnian.env && chmod 640 /etc/parnian.env
chown -R parnian:parnian "$APP/data" "$APP/backups"
chmod 700 "$APP/data/app/secrets"

echo "== 7. database + static files"
sudo -u parnian bash -c "set -a; . /etc/parnian.env; set +a; cd $APP/web && $APP/venv/bin/python manage.py migrate --noinput && $APP/venv/bin/python manage.py collectstatic --noinput >/dev/null"

echo "== 8. services"
for f in "$HERE"/systemd/*; do
  sed "s#@APP@#${APP}#g" "$f" > "/etc/systemd/system/$(basename "$f")"
done
systemctl daemon-reload
systemctl enable --now parnian-web parnian-backup parnian-bbb-sync parnian-payments parnian-library parnian-birthdays.timer

echo "== 9. nginx + HTTPS"
sed -e "s#@DOMAIN@#${DOMAIN}#g" -e "s#@APP@#${APP}#g" "$HERE/nginx-parnian.conf" > /etc/nginx/sites-available/parnian
ln -sf /etc/nginx/sites-available/parnian /etc/nginx/sites-enabled/parnian
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
if [ "$IPONLY" = 1 ]; then
  echo "   (test server by IP: no HTTPS certificate)"
else
  certbot --nginx -d "$DOMAIN" -d "www.$DOMAIN" -m "$EMAIL" --agree-tos -n --redirect || \
    certbot --nginx -d "$DOMAIN" -m "$EMAIL" --agree-tos -n --redirect
fi

echo "== 10. log rotation"
cat > /etc/logrotate.d/parnian <<EOF
${APP}/data/app/logs/*.log {
  weekly
  rotate 8
  compress
  missingok
  notifempty
  copytruncate
}
EOF

echo
if [ "$IPONLY" = 1 ]; then echo "Done. http://${DOMAIN}  (test only)"; else echo "Done. https://${DOMAIN}"; fi
echo "Next: put the backup PUBLIC key in ${APP}/data/app/secrets/backup_public.pem and run"
echo "  sudo -u parnian bash -c 'set -a; . /etc/parnian.env; set +a; cd ${APP}/web; ${APP}/venv/bin/python manage.py backup_config --endpoint ... --bucket ... --access-key ... --secret-key ... --test'"
