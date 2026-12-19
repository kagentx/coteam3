#!/bin/sh
# A copy of the official relay's database, taken from Fly.io to a folder on this computer. Run it once a day.
#
#   relay/backup.sh <fly app name> <folder to keep the copies in>
#
# The copy is whole even while the relay runs. It holds no key, so what people wrote stays locked in it; but who is
# in which team, with which mail address, and who wrote to whom and when, can be read in it. Keep the folder private,
# and keep the relay's key somewhere else. Copies older than 30 days are removed.
set -eu
[ $# -eq 2 ] || { echo "usage: $0 <fly app name> <folder>" >&2; exit 2; }
APP=$1
DEST=$2
NOW=$(date +%Y%m%d-%H%M)
mkdir -p "$DEST"
fly ssh console -a "$APP" -C "python3 /app/server.py --data /data --backup /data/backup.db"
fly ssh sftp get -a "$APP" /data/backup.db "$DEST/relay-$NOW.db"
fly ssh console -a "$APP" -C "rm -f /data/backup.db"
find "$DEST" -name 'relay-*.db' -mtime +30 -delete
ls -lh "$DEST/relay-$NOW.db"
