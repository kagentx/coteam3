#!/bin/sh
# Try the app from this repository on another Mac, without packaging, signing and notarizing it each time.
#
#   sh scripts/devkit.sh            the whole kit, once: out.noindex/devkit/coteam3-dev.zip (about 140 MB)
#                                   the core, the shell's code, the Python the app carries, Electron, and two scripts
#   sh scripts/devkit.sh update     what changes from one try to the next: out.noindex/devkit/coteam3-update.zip
#                                   (the core and the shell's code, under 1 MB)
#
# On the other Mac (Apple chip; nothing to install there):
#   once:        unzip coteam3-dev.zip, then in Terminal:  sh ~/coteam3-dev/start.sh
#   each update: AirDrop coteam3-update.zip (it lands in Downloads), then:  sh ~/coteam3-dev/update.sh
#
# It runs as the app run from the repository does (`npm start`): the data and the login of that Mac's own account,
# the View menu with Reload (⌘R). The app installed from a .dmg must not run beside it: the two are one app to "is it
# running already" and share the same data folder.
set -eu
cd "$(dirname "$0")/.."
OUT=out.noindex/devkit
KIT=$OUT/coteam3-dev
MODE=${1:-full}
case "$MODE" in full | update) ;; *) echo "devkit: do not know '$MODE' (update, or nothing)" >&2; exit 2 ;; esac
[ -x build/python/bin/python3 ] || { echo "devkit: no build/python; run sh scripts/prepare.sh once" >&2; exit 1; }
[ -d node_modules/electron/dist/Electron.app ] || { echo "devkit: no Electron; run npm install once" >&2; exit 1; }

rm -rf "$KIT"
mkdir -p "$KIT/desktop-app"
# what changes from one try to the next
cp ../run.py "$KIT/"
cp -R ../coteam3 "$KIT/coteam3"
find "$KIT/coteam3" -name __pycache__ -type d -prune -exec rm -rf {} +
cp -R package.json src pages assets "$KIT/desktop-app/"

if [ "$MODE" = update ]; then
    rm -f "$OUT/coteam3-update.zip"
    (cd "$KIT" && zip -qry ../coteam3-update.zip run.py coteam3 desktop-app)
    rm -rf "$KIT"
    echo "devkit: $OUT/coteam3-update.zip ($(du -h "$OUT/coteam3-update.zip" | cut -f1 | tr -d ' '))"
    exit 0
fi

# what stays: the Python the app carries, and Electron (with the links inside its frameworks kept as links)
mkdir -p "$KIT/desktop-app/build"
ditto build/python "$KIT/desktop-app/build/python"
ditto node_modules "$KIT/desktop-app/node_modules"

cp scripts/devkit/start.sh scripts/devkit/update.sh scripts/devkit/devapp.sh "$KIT/"

rm -f "$OUT/coteam3-dev.zip"
ditto -c -k --keepParent "$KIT" "$OUT/coteam3-dev.zip"
rm -rf "$KIT"
echo "devkit: $OUT/coteam3-dev.zip ($(du -h "$OUT/coteam3-dev.zip" | cut -f1 | tr -d ' '))"
