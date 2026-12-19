#!/bin/sh
# Make the file people download: a disk image with the app and a link to the Applications folder beside it.
# Opened, it shows both; the app is dragged onto the link and is installed.
#
#   sh scripts/dmg.sh               the image from the app in out.noindex/, signed and looked at:
#                                   out.noindex/Co-Team-3-<version>-<chip>.dmg
#   sh scripts/dmg.sh --notarize    and then sent to Apple; accepted, Apple's ticket is put into the image
#   sh scripts/dmg.sh --check FILE  only look at an image that is there already; nothing is made or sent
#
# The app has to be the finished one: signed, accepted by Apple and carrying Apple's ticket (scripts/release.sh
# --notarize). An image made from another app would be turned away on the Mac it is downloaded to, so none is made.
# The image is signed with the same certificate as the app (APPLE_SIGNING_IDENTITY), and Apple's credentials are
# the same too (COTEAM3_NOTARY_PROFILE, default lat-notary).
#
# Not done here: a picture behind the two icons and fixed places for them. Finder shows the two in its usual way.
set -eu
# A file named for --check is found from the folder this was called in, not from the one gone to below.
if [ "${1:-}" = "--check" ] && [ $# -eq 2 ] && [ -f "$2" ]; then
    set -- --check "$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
fi
cd "$(dirname "$0")/.."
# Which certificate: APPLE_SIGNING_IDENTITY, else the line of that name in ~/.config/coteam3/release.env (this Mac's own,
# kept out of the repository), e.g. APPLE_SIGNING_IDENTITY="Developer ID Application: Your Name (TEAMID1234)"
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || [ ! -f "$HOME/.config/coteam3/release.env" ] || . "$HOME/.config/coteam3/release.env"
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || { echo "dmg: say which certificate signs: set APPLE_SIGNING_IDENTITY (security find-identity -v -p codesigning lists them)" >&2; exit 2; }
IDENTITY="${APPLE_SIGNING_IDENTITY:-}"
PROFILE=${COTEAM3_NOTARY_PROFILE:-lat-notary}
NAME="Co Team 3"
APP="out.noindex/$NAME-darwin-arm64/$NAME.app"

MODE=${1:-}
case "$MODE" in
    '' | --notarize) [ $# -le 1 ] || { echo "dmg: too many words after $MODE" >&2; exit 2; } ;;
    --check) [ $# -eq 2 ] || { echo "dmg: sh scripts/dmg.sh --check <the .dmg>" >&2; exit 2; } ;;
    *) echo "dmg: do not know '$MODE' (--notarize, --check FILE, or nothing)" >&2; exit 2 ;;
esac

TMP=$(mktemp -d)
MNT=
cleanup() {
    [ -n "$MNT" ] && hdiutil detach "$MNT" -quiet -force 2>/dev/null || true
    rm -rf "$TMP"
}
trap cleanup EXIT

# Look at an image: whole, signed by the certificate, and holding the finished app and the link, nothing else.
# $2 = notarized: Apple's ticket has to be in the image too, and macOS has to say it lets the image through.
check() {
    DMG=$1
    BAD=0
    bad() { echo "dmg: NOT right: $*" >&2; BAD=1; }
    [ -f "$DMG" ] || { echo "dmg: no image at $DMG" >&2; exit 2; }
    hdiutil verify -quiet "$DMG" 2> "$TMP/verify" || bad "the image is damaged: $(tr '\n' ' ' < "$TMP/verify")"
    got=$(codesign -dvv "$DMG" 2>&1 || true)
    codesign --verify --strict "$DMG" 2> "$TMP/seal" || bad "the image's signature does not hold: $(tr '\n' ' ' < "$TMP/seal")"
    echo "$got" | grep -q "^Authority=$IDENTITY\$" || bad "the image is not signed by $IDENTITY"
    echo "$got" | grep -q "^Timestamp=" || bad "the image has no timestamp of Apple"

    MNT="$TMP/mnt"
    mkdir -p "$MNT"
    if hdiutil attach "$DMG" -readonly -nobrowse -noautoopen -mountpoint "$MNT" -quiet 2> "$TMP/attach"; then
        INSIDE="$MNT/$NAME.app"
        [ -d "$INSIDE" ] || bad "no $NAME.app in the image"
        [ "$(readlink "$MNT/Applications" 2>/dev/null)" = "/Applications" ] || bad "no link to /Applications in the image"
        # what Finder shows of it: the app and the link, nothing else
        others=$(ls "$MNT" | grep -vxF -e "$NAME.app" -e "Applications" | tr '\n' ' ')
        [ -z "$others" ] || bad "the image holds more than the app and the link: $others"
        if [ -d "$INSIDE" ]; then
            codesign --verify --deep --strict "$INSIDE" 2> "$TMP/app" || bad "the app in the image: its signature does not hold: $(tr '\n' ' ' < "$TMP/app")"
            xcrun stapler validate "$INSIDE" > "$TMP/staple" 2>&1 || bad "the app in the image carries no ticket of Apple"
            spctl -a -t exec -vv "$INSIDE" > "$TMP/gate" 2>&1 || bad "macOS would not open the app in the image: $(tr '\n' ' ' < "$TMP/gate")"
            want=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$INSIDE/Contents/Info.plist" 2>/dev/null || true)
            case "$(basename "$DMG")" in *"-$want-"*) ;; *) bad "the image's name does not say the app's version ($want)" ;; esac
        fi
        hdiutil detach "$MNT" -quiet || hdiutil detach "$MNT" -quiet -force || true
    else
        bad "the image cannot be opened: $(tr '\n' ' ' < "$TMP/attach")"
    fi
    MNT=

    if [ "${2:-}" = "notarized" ]; then
        xcrun stapler validate "$DMG" > "$TMP/staple" 2>&1 || bad "the image carries no ticket of Apple"
        # what macOS says of a downloaded image: has to be "accepted", source "Notarized Developer ID"
        spctl -a -t open --context context:primary-signature -vv "$DMG" > "$TMP/gate" 2>&1 || bad "macOS would not open the image: $(tr '\n' ' ' < "$TMP/gate")"
        grep -q "Notarized Developer ID" "$TMP/gate" || bad "macOS does not see the image as notarized: $(tr '\n' ' ' < "$TMP/gate")"
    fi
    if [ "$BAD" != 0 ]; then
        echo "dmg: $DMG is NOT right" >&2
        exit 1
    fi
    echo "dmg: right: $DMG ($(du -h "$DMG" | cut -f1)${2:+, $2})"
}

if [ "$MODE" = "--check" ]; then
    # an image that says it is notarized is held to that; one that does not is looked at as far as it goes
    if xcrun stapler validate "$2" > /dev/null 2>&1; then check "$2" notarized; else check "$2"; fi
    exit 0
fi

# The app this is made from: the finished one, or no image.
[ -d "$APP" ] || { echo "dmg: no app at $APP (run scripts/release.sh --notarize first)" >&2; exit 1; }
codesign --verify --deep --strict "$APP" || { echo "dmg: the app's signature does not hold" >&2; exit 1; }
xcrun stapler validate "$APP" > /dev/null 2>&1 || {
    echo "dmg: the app carries no ticket of Apple yet: run scripts/release.sh --notarize (or --only-notarize) first" >&2; exit 1; }
VERSION=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP/Contents/Info.plist")
case "$(lipo -archs "$APP/Contents/MacOS/$NAME")" in
    arm64) CHIP=arm64 ;;
    x86_64) CHIP=x64 ;;
    *) CHIP=universal ;;
esac
DMG="out.noindex/Co-Team-3-$VERSION-$CHIP.dmg"

# What the image holds. `ditto` copies the app as it is, its signature and Apple's ticket with it.
mkdir "$TMP/stage"
ditto "$APP" "$TMP/stage/$NAME.app"
ln -s /Applications "$TMP/stage/Applications"
rm -f "$DMG"
hdiutil create -volname "$NAME" -srcfolder "$TMP/stage" -fs HFS+ -format UDZO -imagekey zlib-level=9 -quiet "$DMG"
codesign --force --timestamp --sign "$IDENTITY" "$DMG"

if [ "$MODE" != "--notarize" ]; then
    check "$DMG"
    echo "dmg: not sent to Apple: a Mac that downloads this image asks Apple about it when it is opened. With --notarize the answer is in the image."
    exit 0
fi

# Apple's check of the image. The app in it is known to Apple already, so this is quick.
mkdir -p build
echo "dmg: sending the image to Apple ($(du -h "$DMG" | cut -f1)); this takes a few minutes"
xcrun notarytool submit "$DMG" --keychain-profile "$PROFILE" --wait 2>&1 | tee build/notarize-dmg.log
ID=$(sed -n 's/^ *id: *//p' build/notarize-dmg.log | head -1)
if ! grep -q "status: Accepted" build/notarize-dmg.log; then
    echo "dmg: Apple did not accept the image. What it found:" >&2
    [ -n "$ID" ] && xcrun notarytool log "$ID" --keychain-profile "$PROFILE" >&2
    exit 1
fi
xcrun stapler staple "$DMG"
check "$DMG" notarized
