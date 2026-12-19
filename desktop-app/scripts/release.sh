#!/bin/sh
# Build the app other people get: signed with the Developer ID certificate, the Python inside included, and checked.
#
#   sh scripts/release.sh                    build, sign, check
#   sh scripts/release.sh --notarize         and then have Apple check it (notarization): without that, macOS does
#                                            not open an app that was downloaded. The app is sent to Apple for this.
#                                            Then the file people download is made of it and sent to Apple as well:
#                                            out.noindex/Co-Team-3-<version>-<chip>.dmg (scripts/dmg.sh)
#   sh scripts/release.sh --only-notarize    the app that is built already: checked here, then sent to Apple, and the
#                                            file to download made as above
#
# The certificate has to be in the keychain of this Mac (`security find-identity -v -p codesigning` lists it). The
# first time a new tool signs with it, macOS may ask once for the keychain's password.
# For notarization, so do the credentials, under the name lat-notary (or the name in COTEAM3_NOTARY_PROFILE):
#   xcrun notarytool store-credentials lat-notary --apple-id <the Apple account> --team-id <the team>
set -eu
cd "$(dirname "$0")/.."
# Which certificate: APPLE_SIGNING_IDENTITY, else the line of that name in ~/.config/coteam3/release.env (this Mac's own,
# kept out of the repository), e.g. APPLE_SIGNING_IDENTITY="Developer ID Application: Your Name (TEAMID1234)"
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || [ ! -f "$HOME/.config/coteam3/release.env" ] || . "$HOME/.config/coteam3/release.env"
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || { echo "release: say which certificate signs: set APPLE_SIGNING_IDENTITY (security find-identity -v -p codesigning lists them)" >&2; exit 2; }
export APPLE_SIGNING_IDENTITY

MODE=${1:-}
case "$MODE" in
    '' | --notarize | --only-notarize) ;;
    *) echo "release: do not know '$MODE' (--notarize, --only-notarize, or nothing)" >&2; exit 2 ;;
esac

APP="out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"
if [ "$MODE" != "--only-notarize" ]; then
    sh scripts/prepare.sh           # the Python and the core; with the certificate set, the Python is signed with it
    node scripts/pack.mjs           # the app around them: packaged, switches set, signed
fi
sh scripts/check.sh "$APP"          # every program signed as Apple asks, nothing of this computer in it, and more

case "$MODE" in --notarize | --only-notarize) ;; *) exit 0 ;; esac

# Apple's check. The app goes there as a zip; Apple answers in a few minutes. Accepted: Apple's ticket is put into the
# app itself (stapled), so that it opens on a Mac that is offline too.
PROFILE=${COTEAM3_NOTARY_PROFILE:-lat-notary}
ZIP=build/notarize.zip
mkdir -p build
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
echo "release: sending the app to Apple ($(du -h "$ZIP" | cut -f1)); this takes a few minutes"
xcrun notarytool submit "$ZIP" --keychain-profile "$PROFILE" --wait 2>&1 | tee build/notarize.log
rm -f "$ZIP"
ID=$(sed -n 's/^ *id: *//p' build/notarize.log | head -1)
if ! grep -q "status: Accepted" build/notarize.log; then
    echo "release: Apple did not accept the app. What it found:" >&2
    [ -n "$ID" ] && xcrun notarytool log "$ID" --keychain-profile "$PROFILE" >&2
    exit 1
fi
xcrun stapler staple "$APP"
xcrun stapler validate "$APP"
spctl -a -t exec -vv "$APP"                 # what macOS itself says of the app now: has to be "accepted"
echo "release: notarized: $APP"

# The file people download: a disk image with this app in it, signed, sent to Apple too, and looked at.
sh scripts/dmg.sh --notarize
