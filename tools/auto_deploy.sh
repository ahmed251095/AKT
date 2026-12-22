#!/usr/bin/env bash
#
# Watch the repository and deploy what lands on it.
#
# Run from a systemd timer (see install_auto_deploy.sh). Each run asks
# GitHub what main points at, compares it with what was last deployed,
# and does nothing at all unless they differ. So it is cheap to run
# often and safe to run when nothing has changed.
#
# What it adds over running deploy_module.sh by hand:
#
#   * it only acts on a new commit, so it can be left on a timer;
#   * it puts the old source back when the upgrade fails. Odoo rolls the
#     database back by itself, but the deploy script leaves the new code
#     on disk and restarts the service onto it -- new code against an
#     old database, which is how this server broke twice. Rolling the
#     source back is the whole reason this script exists.
#
# Everything it does goes to /var/log/akt-auto-deploy.log.
#
set -uo pipefail

REPO_URL="https://github.com/ahmed251095/AKT.git"
BRANCH="main"
STATE="/var/lib/akt-auto-deploy/deployed-commit"
LOG="/var/log/akt-auto-deploy.log"
DEPLOY_URL="https://raw.githubusercontent.com/ahmed251095/AKT/$BRANCH/tools/deploy_module.sh"
ODOO_CONF="${ODOO_CONF:-/etc/odoo/odoo.conf}"

log() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$LOG"; }

mkdir -p "$(dirname "$STATE")"
touch "$LOG"

# Only one deploy at a time. A timer that fires while the last run is
# still upgrading would stop Odoo underneath it.
exec 9>"/var/lib/akt-auto-deploy/lock"
flock -n 9 || { log "another run is still going; skipping"; exit 0; }

REMOTE="$(git ls-remote "$REPO_URL" "refs/heads/$BRANCH" 2>/dev/null | cut -f1)"
if [ -z "$REMOTE" ]; then
    log "could not reach $REPO_URL; will try again next time"
    exit 0
fi

# FORCE=1 deploys whatever main points at, even when that is what the
# state file already says. Needed when the two have drifted apart: the
# installer records the current commit so turning the watcher on does
# not redeploy what is already running, and if the server was behind at
# that moment it stays behind, with nothing to notice it.
DEPLOYED="$(cat "$STATE" 2>/dev/null || true)"
if [ "$REMOTE" = "$DEPLOYED" ] && [ "${FORCE:-0}" != "1" ]; then
    exit 0
fi

log "new commit ${REMOTE:0:8} (was ${DEPLOYED:0:8}${DEPLOYED:+ }); deploying"

# Where the module lives, so the source can be put back if this fails.
ADDONS_PATH="$(grep -E '^\s*addons_path\s*=' "$ODOO_CONF" | tail -1 | cut -d= -f2- | tr -d ' ')"
PARENT=""
IFS=',' read -ra DIRS <<< "$ADDONS_PATH"
for d in "${DIRS[@]}"; do
    [ -d "$d/aos_construction_ext" ] && { PARENT="$d"; break; }
done
BEFORE="$(ls -d /root/akt-backup-* 2>/dev/null | tail -1 || true)"

OUT="$(mktemp)"
curl -fsSL "$DEPLOY_URL" -o /tmp/akt-deploy.sh 2>>"$LOG" \
  && bash /tmp/akt-deploy.sh >"$OUT" 2>&1
RC=$?

tail -40 "$OUT" >>"$LOG"

if [ "$RC" -eq 0 ]; then
    printf '%s' "$REMOTE" >"$STATE"
    log "deployed ${REMOTE:0:8}"
    rm -f "$OUT"
    exit 0
fi

# Failed. The database rolled itself back; the source did not.
log "deploy failed with $RC"
AFTER="$(ls -d /root/akt-backup-* 2>/dev/null | tail -1 || true)"
if [ -n "$PARENT" ] && [ -n "$AFTER" ] && [ "$AFTER" != "$BEFORE" ]; then
    # The backup this run took, which is the source as it was before the
    # copy -- the version that matches the database.
    cp -a "$AFTER"/* "$PARENT"/ 2>>"$LOG" \
      && systemctl restart odoo 2>>"$LOG" \
      && log "put the previous source back from $AFTER and restarted odoo"
else
    log "could not identify a backup to restore; the source on disk may be ahead of the database"
fi
# The commit is deliberately not recorded, so a fixed commit deploys on
# the next run without anyone resetting anything.
rm -f "$OUT"
exit "$RC"
