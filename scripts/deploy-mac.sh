#!/usr/bin/env bash
# С Linux: скопировать репозиторий на мак и запустить там mac/install.sh.
#   scripts/deploy-mac.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/.." && pwd)"
CONF="$ROOT/machines.conf"
[ -f "$CONF" ] || { echo "нет $CONF — cp machines.conf.example machines.conf" >&2; exit 1; }
# shellcheck disable=SC1090
. "$CONF"
: "${MAC_USER:=artem}"; : "${MAC_ADMIN_HOST:?}"; : "${MAC_SSH_PORT:=2222}"; : "${MAC_SSH_KEY:=~/.ssh/id_ed25519}"
KEY="${MAC_SSH_KEY/#\~/$HOME}"
SSH=(ssh -p "$MAC_SSH_PORT" -i "$KEY" -o IdentitiesOnly=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR "$MAC_USER@$MAC_ADMIN_HOST")
DEST="~/imac-watt"
echo "==> копирую в $MAC_USER@$MAC_ADMIN_HOST:$DEST"
"${SSH[@]}" "mkdir -p $DEST"
# rsync: штатный scp с 10.6 виснет, rsync 2.6.9 на маке совместим с современным.
rsync -a --delete --exclude .git --exclude machines.conf --exclude '*.log' --exclude __pycache__ \
  -e "ssh -p $MAC_SSH_PORT -i $KEY -o IdentitiesOnly=yes -o LogLevel=ERROR" "$ROOT/" "$MAC_USER@$MAC_ADMIN_HOST:imac-watt/"
echo "==> mac/install.sh на маке"
"${SSH[@]}" "cd $DEST && bash mac/install.sh"
