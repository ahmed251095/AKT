#!/usr/bin/env bash
#
# Turn on automatic deployment. Run once, from the provider console:
#
#   curl -fsSL https://raw.githubusercontent.com/ahmed251095/AKT/main/tools/install_auto_deploy.sh -o /tmp/install.sh && bash /tmp/install.sh
#
# After this, anything pushed to main is on the server within a few
# minutes. Nothing else has to be run by hand.
#
#   watch it:   journalctl -u akt-auto-deploy -f
#               tail -f /var/log/akt-auto-deploy.log
#   turn off:   systemctl disable --now akt-auto-deploy.timer
#   turn on:    systemctl enable --now akt-auto-deploy.timer
#   deploy now: FORCE=1 /usr/local/bin/akt-auto-deploy
#
set -euo pipefail

INTERVAL="${INTERVAL:-30s}"
RAW="https://raw.githubusercontent.com/ahmed251095/AKT/main/tools/auto_deploy.sh"

say() { printf '\n== %s\n' "$*"; }

command -v git >/dev/null || { echo "git is needed; apt-get install -y git"; exit 1; }
command -v flock >/dev/null || { echo "flock is needed; apt-get install -y util-linux"; exit 1; }

say "Installing the watcher"
curl -fsSL "$RAW" -o /usr/local/bin/akt-auto-deploy
chmod +x /usr/local/bin/akt-auto-deploy
mkdir -p /var/lib/akt-auto-deploy
echo "   /usr/local/bin/akt-auto-deploy"

# The commit currently on the server is recorded as already deployed, so
# turning this on does not immediately redeploy what is already running.
say "Recording what is deployed now"
CURRENT="$(git ls-remote https://github.com/ahmed251095/AKT.git refs/heads/main | cut -f1)"
printf '%s' "$CURRENT" >/var/lib/akt-auto-deploy/deployed-commit
echo "   ${CURRENT:0:8}"

say "Writing the service and timer"
cat >/etc/systemd/system/akt-auto-deploy.service <<UNIT
[Unit]
Description=Deploy AKT modules when the repository moves
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/akt-auto-deploy
UNIT

cat >/etc/systemd/system/akt-auto-deploy.timer <<UNIT
[Unit]
Description=Check the AKT repository every $INTERVAL

[Timer]
OnBootSec=30s
OnUnitActiveSec=$INTERVAL
# systemd batches timers together to save wakeups, and will happily sit
# on one for its whole accuracy window to do it. Left at the default
# that window is a minute, which on a 30s timer is most of the delay:
# the check is cheap and wanted on time, so the batching is turned off.
AccuracySec=1s
Unit=akt-auto-deploy.service

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now akt-auto-deploy.timer

say "On"
systemctl list-timers akt-auto-deploy.timer --no-pager | head -3
cat <<MSG

Anything pushed to main starts deploying within $INTERVAL.
The deploy itself then takes as long as the upgrade takes.

  watch:       tail -f /var/log/akt-auto-deploy.log
  deploy now:  FORCE=1 /usr/local/bin/akt-auto-deploy
  turn off:    systemctl disable --now akt-auto-deploy.timer

If an upgrade fails, the database rolls itself back and this puts the
previous module source back too, so the server keeps running on the
version that matches it. The failure is in the log, and the next push
that fixes it deploys on its own.
MSG
