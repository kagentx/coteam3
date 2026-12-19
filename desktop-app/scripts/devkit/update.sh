#!/bin/sh
# Put in an update (the zip named, else the newest coteam3-update*.zip in Downloads), then start the app again.
set -eu
cd "$(dirname "$0")"
KIT=$(pwd)
ZIP=${1:-$(ls -t "$HOME"/Downloads/coteam3-update*.zip 2>/dev/null | head -1)}
[ -n "$ZIP" ] && [ -f "$ZIP" ] || { echo "No coteam3-update.zip in Downloads." >&2; exit 1; }
TMP=$(mktemp -d)
unzip -q "$ZIP" -d "$TMP"
[ -f "$TMP/run.py" ] && [ -d "$TMP/coteam3" ] || { echo "$ZIP is not an update of Co Team 3." >&2; rm -rf "$TMP"; exit 1; }
# the code is replaced as a whole, so that what was deleted there is gone here too
rm -rf coteam3 desktop-app/src desktop-app/pages desktop-app/assets
cp "$TMP/run.py" .
cp -R "$TMP/coteam3" coteam3
cp -R "$TMP/desktop-app/src" "$TMP/desktop-app/pages" "$TMP/desktop-app/assets" desktop-app/
cp "$TMP/desktop-app/package.json" desktop-app/
rm -rf "$TMP"
echo "Updated from $(basename "$ZIP")."
sh "$KIT/start.sh"
