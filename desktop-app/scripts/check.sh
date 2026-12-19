#!/bin/sh
# Look at a finished app and say whether it is what it has to be. Reads only: the app is never started, nothing in
# it is changed.
#
#   sh scripts/check.sh "out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"                the app other people get
#   sh scripts/check.sh --unsigned "out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"     the app for this Mac only
#
# Every finding is printed; one of them is enough for exit code 1.
#   APPLE_SIGNING_IDENTITY     the certificate every program in the app has to be signed with (else the one in
#                              ~/.config/coteam3/release.env). Not looked at with --unsigned.
set -eu

UNSIGNED=
if [ "${1:-}" = "--unsigned" ]; then UNSIGNED=1; shift; fi
[ $# -eq 1 ] || { echo "check: sh scripts/check.sh [--unsigned] <the .app>" >&2; exit 2; }
[ -d "$1" ] || { echo "check: no app at $1" >&2; exit 2; }
APP=$(cd "$1" && pwd)                      # the full path: the tools below are run from this folder's parent
cd "$(dirname "$0")/.."
# Which certificate: APPLE_SIGNING_IDENTITY, else the line of that name in ~/.config/coteam3/release.env (this Mac's own,
# kept out of the repository), e.g. APPLE_SIGNING_IDENTITY="Developer ID Application: Your Name (TEAMID1234)"
[ -n "${APPLE_SIGNING_IDENTITY:-}" ] || [ ! -f "$HOME/.config/coteam3/release.env" ] || . "$HOME/.config/coteam3/release.env"
[ -n "$UNSIGNED" ] || [ -n "${APPLE_SIGNING_IDENTITY:-}" ] || { echo "check: say which certificate signs: set APPLE_SIGNING_IDENTITY (security find-identity -v -p codesigning lists them)" >&2; exit 2; }
IDENTITY="${APPLE_SIGNING_IDENTITY:-}"
RES="$APP/Contents/Resources"
PLIST="$APP/Contents/Info.plist"
BAD=0
bad() { echo "check: NOT right: $*" >&2; BAD=1; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# what the app is made of
for f in "$RES/python/bin/python3" "$RES/core/run.py" "$RES/app.asar" "$APP/Contents/MacOS/Co Team 3"; do
    [ -f "$f" ] || bad "missing: ${f#"$APP"/}"
done

# the seal: nothing was changed after signing
codesign --verify --deep --strict "$APP" 2> "$TMP/seal" || bad "the signature does not hold: $(tr '\n' ' ' < "$TMP/seal")"

# every program and library in it (found by what the file is, not by its name)
find "$APP" -type f -print0 | xargs -0 file -N -F ':::' | grep ':::.*Mach-O' | sed 's/:::.*//' > "$TMP/programs"
[ -s "$TMP/programs" ] || bad "no program found in the app"
if [ -z "$UNSIGNED" ]; then
    # signed by this certificate, with Apple's timestamp and the hardened runtime: Apple asks for all three
    while read -r f; do
        [ -f "$f" ] || continue             # `file` gives a program for two chips one line per chip
        got=$(codesign -dvv "$f" 2>&1 || true)
        echo "$got" | grep -q "^Authority=$IDENTITY\$" || bad "not signed by $IDENTITY: ${f#"$APP"/}"
        echo "$got" | grep -q "^Timestamp=" || bad "no timestamp of Apple: ${f#"$APP"/}"
        echo "$got" | grep -q "flags=.*runtime" || bad "no hardened runtime: ${f#"$APP"/}"
    done < "$TMP/programs"
    # the Python may do nothing that the hardened runtime forbids: it has no entitlements at all
    if [ -f "$RES/python/bin/python3" ] && [ -n "$(codesign -d --entitlements - "$RES/python/bin/python3" 2>/dev/null)" ]; then
        bad "the Python has entitlements; it is to have none"
    fi
fi
echo "check: $(wc -l < "$TMP/programs" | tr -d ' ') programs and libraries"

# nothing in it may say where it was built: no file names the home folder of this computer (the archive is not
# compressed, so it is searched like any other file), and no link leads out of the app
if grep -rlF -- "$HOME" "$APP" > "$TMP/home" 2>/dev/null; then
    bad "these files name the home folder of this computer: $(head -5 "$TMP/home" | tr '\n' ' ')"
fi
find "$APP" -type l | while read -r l; do
    case "$(readlink "$l")" in /*) echo "${l#"$APP"/}" ;; esac
done > "$TMP/links"
[ -s "$TMP/links" ] && bad "these links lead to a folder of this computer: $(head -5 "$TMP/links" | tr '\n' ' ')"

# the archive holds the app's own code and nothing else of the folder it was built in
if [ -f "$RES/app.asar" ]; then
    if npx --no-install asar list "$RES/app.asar" > "$TMP/asar" 2> "$TMP/asar.err"; then
        for f in /package.json /src/main.js /src/preload.js /pages/failed.html /assets/tray.png; do
            grep -qxF -- "$f" "$TMP/asar" || bad "the archive lacks $f"
        done
        if grep -E '^/(build|out|out\.noindex|scripts|test|node_modules)(/|$)|python|node_modules' "$TMP/asar" > "$TMP/asar.bad"; then
            bad "the archive holds what it should not: $(head -5 "$TMP/asar.bad" | tr '\n' ' ')"
        fi
        echo "check: the archive holds $(wc -l < "$TMP/asar" | tr -d ' ') entries"
    else
        bad "the archive cannot be read: $(tr '\n' ' ' < "$TMP/asar.err")"
    fi
fi

# who the app says it is
key() { /usr/libexec/PlistBuddy -c "Print :$1" "$PLIST" 2>/dev/null || true; }
[ "$(key CFBundleIdentifier)" = "com.coteam3.app" ] || bad "CFBundleIdentifier is '$(key CFBundleIdentifier)', not com.coteam3.app"
# the version this folder builds: package.json says it, and the core inside the app has to be the same one
WANT=$(sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' package.json | head -1)
[ "$(key CFBundleShortVersionString)" = "$WANT" ] || bad "CFBundleShortVersionString is '$(key CFBundleShortVersionString)', not $WANT"
[ "$(key CFBundleVersion)" = "$WANT" ] || bad "CFBundleVersion is '$(key CFBundleVersion)', not $WANT"
CORE=$(sed -n "s/^__version__ = '\(.*\)'/\1/p" "$RES/core/coteam3/__init__.py" 2>/dev/null | head -1)
[ "$CORE" = "$WANT" ] || bad "the core inside says version '$CORE', not $WANT (coteam3/__init__.py and package.json have to agree)"
[ "$(key CFBundleExecutable)" = "Co Team 3" ] || bad "CFBundleExecutable is '$(key CFBundleExecutable)', not Co Team 3"
# Electron 45 does not run on a macOS before 13; an app that says less would start there and fail
MIN=$(key LSMinimumSystemVersion)
case "${MIN%%.*}" in
    '' | *[!0-9]*) bad "LSMinimumSystemVersion is '$MIN'" ;;
    *) [ "${MIN%%.*}" -ge 13 ] || bad "LSMinimumSystemVersion is $MIN, below 13.0 (scripts/pack.mjs: extendInfo: { LSMinimumSystemVersion: '13.0' })" ;;
esac

# the switches inside Electron's program file (scripts/pack.mjs sets them, and says there what each is for)
cat > "$TMP/fuses.want" << 'EOF'
RunAsNode is Disabled
EnableCookieEncryption is Disabled
EnableNodeOptionsEnvironmentVariable is Disabled
EnableNodeCliInspectArguments is Disabled
EnableEmbeddedAsarIntegrityValidation is Enabled
OnlyLoadAppFromAsar is Enabled
LoadBrowserProcessSpecificV8Snapshot is Disabled
GrantFileProtocolExtraPrivileges is Disabled
WasmTrapHandlers is Enabled
EOF
if NO_COLOR=1 npx --no-install electron-fuses read --app "$APP" > "$TMP/fuses.raw" 2> "$TMP/fuses.err"; then
    # the lines "  <name> is <state>", without the colours the tool may put around the words
    sed -e "s/$(printf '\033')\[[0-9;]*m//g" "$TMP/fuses.raw" | sed -n 's/^  \([A-Za-z0-9]* is [A-Za-z]*\)$/\1/p' > "$TMP/fuses.got"
    if ! diff "$TMP/fuses.want" "$TMP/fuses.got" > "$TMP/fuses.diff"; then
        bad "the switches are not as they have to be (< wanted, > found): $(grep '^[<>]' "$TMP/fuses.diff" | tr '\n' ' ')"
    fi
else
    bad "the switches cannot be read: $(tr '\n' ' ' < "$TMP/fuses.err")"
fi

if [ "$BAD" != 0 ]; then
    echo "check: $APP is NOT right" >&2
    exit 1
fi
echo "check: right: $APP ($(du -sh "$APP" | cut -f1))${UNSIGNED:+, signed by nobody}"
