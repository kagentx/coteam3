#!/bin/sh
# The app a Mac runs Co Team 3 from while it is being made (from the repository on this Mac, the kit's start.sh on another Mac):
# Electron, as npm put it, copied once into an app of its own, "Co Team 3 Dev" (com.coteam3.app.dev), with the app's
# icon and signed on this Mac. Run as Electron itself, macOS takes it for another program: its notifications were
# never shown, and one that was clicked did not open Co Team 3. The code still comes from the
# repository (or the kit) each time it starts; only Electron is copied. Made again when Electron or the icon changes.
#
#   sh devapp.sh <Electron.app> <folder to put it in> [icon.icns]      -> prints where the app is
set -eu
SRC=${1:?"the Electron.app npm installed"}
OUT=${2:?"where to put the app"}
ICON=${3:-}
APP="$OUT/Co Team 3 Dev.app"
STAMP="$OUT/.made-from"         # beside the app, not in it: what is written into a signed app breaks its signature
WANT="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$SRC/Contents/Info.plist") $(stat -f %m "$SRC/Contents/MacOS/Electron") 2"
if [ -n "$ICON" ] && [ -f "$ICON" ]; then
    WANT="$WANT $(cksum < "$ICON" | cut -d' ' -f1)"         # the app carries a copy of the icon: a new icon, a new copy
fi
if [ ! -d "$APP" ] || [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$WANT" ]; then
    rm -rf "$APP"
    mkdir -p "$OUT"
    ditto "$SRC" "$APP"
    P="$APP/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier com.coteam3.app.dev" -c "Set :CFBundleName Co Team 3 Dev" "$P"
    /usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName Co Team 3 Dev" "$P" 2>/dev/null ||
        /usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string Co Team 3 Dev" "$P"
    if [ -n "$ICON" ] && [ -f "$ICON" ]; then
        cp "$ICON" "$APP/Contents/Resources/electron.icns"
    fi
    xattr -cr "$APP" 2>/dev/null || true
    codesign --force --deep --sign - "$APP" > /dev/null 2>&1
    # the copy keeps Electron's own date (1980): the Dock goes by the app's date and would keep showing the icon it
    # remembers. Its date is now; the date is not part of what was signed.
    touch "$APP"
    echo "$WANT" > "$STAMP"
fi
echo "$APP"
