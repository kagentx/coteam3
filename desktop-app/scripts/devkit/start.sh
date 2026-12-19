#!/bin/sh
# Start Co Team 3 from this folder (the app quits first if it runs from here already). ⌘R in its window shows a new page.
cd "$(dirname "$0")"
KIT=$(pwd)
ELECTRON="$KIT/desktop-app/node_modules/electron/dist/Electron.app"
# what came by AirDrop or a download is marked, and macOS would not run the Electron and the Python in it
xattr -dr com.apple.quarantine "$KIT" 2>/dev/null || true
# run as "Co Team 3 Dev", an app of its own (devapp.sh): run as Electron, its notifications never showed
APP=$(sh "$KIT/devapp.sh" "$ELECTRON" "$KIT/devapp" "$KIT/desktop-app/assets/icon.icns")
if [ -d "/Applications/Co Team 3.app" ]; then
    echo "Co Team 3 is installed in Applications as well. Quit it before this one runs (the two share their data)."
fi
for running in "$ELECTRON/Contents/MacOS/Electron" "Co Team 3 Dev.app/Contents/MacOS/Electron"; do         # its core ends with it
    if pkill -f "$running" 2>/dev/null; then sleep 2; fi
done
# started by macOS itself, not as a child of this shell: it stays when the shell (or a remote command) ends
env -u ELECTRON_RUN_AS_NODE open -n -a "$APP" --args "$KIT/desktop-app"        # handed on by an app that runs in Electron, it would make Electron run as plain Node
echo "Co Team 3 is starting (about 10 seconds). Its log: ~/Library/Logs/Co Team 3/shell.log"
