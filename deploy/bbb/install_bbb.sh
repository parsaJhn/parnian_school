#!/usr/bin/env bash
# Installs BigBlueButton 4.0 (Ubuntu 24.04) for the Parnian school online classes, with the official installer.
# Usage (as root on a FRESH Ubuntu 24.04 server whose DNS name already points to it):
#   bash install_bbb.sh class.example.ir admin@example.ir
# Afterwards it prints the API URL and secret; on the school site run:
#   python manage.py bbb_config --url <URL>api/ --secret <SECRET> --capacity 200 --checksum sha256 --test
set -euo pipefail
HOST="${1:?server name, e.g. class.example.ir}"
EMAIL="${2:?email for the SSL certificate}"
EXTRA="${BBB_EXTRA:-}"          # e.g. BBB_EXTRA="-j" if the datacenter has no IPv6 (installer check)

echo "== BigBlueButton 4.0 for ${HOST}"
# -v noble-400 : BigBlueButton 4.0 on Ubuntu 24.04
# -s / -e      : server name + Let's Encrypt e-mail (HTTPS is required for camera/microphone)
# -b           : harden SSH ciphers
# built-in TURN (coturn) is installed by default — needed for users on mobile networks / strict NAT
wget -qO- https://raw.githubusercontent.com/bigbluebutton/bbb-install/v4.0.x-release/bbb-install.sh \
  | bash -s -- -v noble-400 -s "${HOST}" -e "${EMAIL}" -b ${EXTRA}

# Keep recordings (if any are made) for 60 days only — saves disk
if [ -f /etc/cron.daily/bigbluebutton ]; then
  sed -i 's/^history=.*/history=60/' /etc/cron.daily/bigbluebutton || true
fi

bbb-conf --check || true
echo
echo "== API address and secret (give these to the school site with manage.py bbb_config):"
bbb-conf --secret
