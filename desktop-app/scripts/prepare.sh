#!/bin/sh
# Put into desktop-app/build what the Mac app carries inside itself:
#
#   build/python    a Python of its own, so the app runs on a Mac that has none
#   build/core      the program behind the app (run.py and coteam3), compiled
#
# `npm run app` and scripts/release.sh run this first; scripts/pack.mjs then puts both folders into the app
# (Contents/Resources/python, Contents/Resources/core). A run from source (`npm start`) takes build/python when it
# is there, and the core from the folder above this one.
#
# The Python is a python-build-standalone build: made to be moved to another place and another Mac; it needs
# nothing but what macOS itself has. `uv` fetches it and checks its checksum. What the core never uses is taken
# out (pip, IDLE, Tk, headers), which leaves about half.
#
#   COTEAM3_ARCH=x86_64 sh scripts/prepare.sh     for a Mac with an Intel chip (default: the chip of this Mac)
#   COTEAM3_PYTHON_SRC=/path/to/python            an unpacked python-build-standalone build to take instead of asking uv
#   COTEAM3_FRESH=1                               build/python again, even when it is there already
#   APPLE_SIGNING_IDENTITY="Developer ID Application: ..."     sign the Python with this certificate (scripts/release.sh
#                                             sets it). Apple lets an app through only when every program and library
#                                             inside it is signed, not just the app as a whole. Without: not signed.
set -eu
cd "$(dirname "$0")/.."

VERSION=3.13.13
MINOR=${VERSION%.*}

case "${COTEAM3_ARCH:-$(uname -m)}" in
    arm64 | aarch64) ARCH=aarch64 ;;
    x86_64) ARCH=x86_64 ;;
    *) echo "prepare: do not know the chip '${COTEAM3_ARCH:-$(uname -m)}'" >&2; exit 1 ;;
esac
KEY="cpython-$VERSION-macos-$ARCH-none"
SIGN=${APPLE_SIGNING_IDENTITY:--}
# This script is read by its place under the folder gone to above, not by "$0": called from another folder by a
# relative path, "$0" points nowhere after the cd.
STAMP="$KEY $(cksum < scripts/prepare.sh) $SIGN"      # another Python, another way of slimming it, another signer: build/python is made again

if [ -z "${COTEAM3_FRESH:-}" ] && [ "$(cat build/python/.made 2>/dev/null)" = "$STAMP" ]; then
    echo "prepare: build/python is there already ($KEY)"
else
    if [ -n "${COTEAM3_PYTHON_SRC:-}" ]; then
        SRC=$COTEAM3_PYTHON_SRC
    else
        UV=$(command -v uv || echo "$HOME/.local/bin/uv")
        [ -x "$UV" ] || { echo "prepare: uv is not installed (https://docs.astral.sh/uv/), and COTEAM3_PYTHON_SRC is not set" >&2; exit 1; }
        SRC="$("$UV" python dir)/$KEY"
        if [ ! -x "$SRC/bin/python$MINOR" ]; then
            echo "prepare: fetching $KEY with uv"
            "$UV" python install "$KEY"
        fi
    fi
    [ -x "$SRC/bin/python$MINOR" ] || { echo "prepare: no Python $MINOR in $SRC" >&2; exit 1; }

    rm -rf build/python
    mkdir -p build
    cp -R "$SRC" build/python
    P=build/python
    L=$P/lib/python$MINOR

    # what the core never uses
    rm -rf "$P/include" "$P/share" "$P/lib/pkgconfig" "$P"/lib/itcl* "$P"/lib/tcl* "$P"/lib/tk* "$P"/lib/thread* "$P"/lib/libtcl*
    rm -rf "$L/ensurepip" "$L/idlelib" "$L/tkinter" "$L/turtledemo" "$L/turtle.py" "$L/pydoc_data" "$L/__phello__" "$L/test"
    rm -rf "$L"/config-* "$L"/lib-dynload/_tkinter* "$L/EXTERNALLY-MANAGED"
    rm -rf "$L/site-packages" && mkdir "$L/site-packages"
    find "$P" -name __pycache__ -type d -prune -exec rm -rf {} +
    # one program, under one name
    mv "$P/bin/python$MINOR" "$P/python.keep"
    rm -rf "$P/bin" && mkdir "$P/bin"
    mv "$P/python.keep" "$P/bin/python3"

    # uv writes the folder it installed into, into two files. That is a path on the computer this was built on:
    # it has no business in an app other people get.
    install_name_tool -id "@rpath/libpython$MINOR.dylib" "$P/lib/libpython$MINOR.dylib" 2>/dev/null
    # signed from the inside out: the libraries, then the program that loads them. With a certificate: with Apple's
    # timestamp and the hardened runtime, both of which Apple asks for before it lets an app through.
    find "$P/lib" -type f \( -name '*.dylib' -o -name '*.so' \) | while read -r f; do
        if [ "$SIGN" = "-" ]; then codesign --force --sign - "$f" 2>/dev/null; else codesign --force --timestamp --options runtime --sign "$SIGN" "$f"; fi
    done
    if [ "$SIGN" != "-" ]; then codesign --force --timestamp --options runtime --sign "$SIGN" "$P/bin/python3"; fi
    for f in "$L"/_sysconfigdata_*.py; do
        sed -i '' "s|$SRC|/install|g" "$f"
    done

    # compiled once, here: the app is never to write into itself (that would break its signature). The compiled
    # files do not go by the date of the source, which copying into the app changes.
    "$P/bin/python3" -I -B -m compileall -q --invalidation-mode unchecked-hash -s "$(pwd)/build" "$L" > /dev/null
    echo "$STAMP" > "$P/.made"
fi

P=build/python
rm -rf build/core
mkdir -p build/core
cp ../run.py build/core/
cp -R ../coteam3 build/core/coteam3
find build/core -name __pycache__ -type d -prune -exec rm -rf {} +
"$P/bin/python3" -I -B -m compileall -q --invalidation-mode unchecked-hash -s "$(pwd)/build" build/core > /dev/null

# does it run with nothing around it, and can it do what the core needs: all its modules, and https
env -i "$P/bin/python3" -I -B -c "
import sys
sys.path.insert(0, 'build/core')
import ssl, os
from coteam3 import app, server, reader_server, runner, google, readers
assert sys.prefix.endswith('build/python'), sys.prefix
assert os.path.exists(ssl.get_default_verify_paths().cafile or ''), 'no certificates to check https with'
print('prepare: Python %s runs the core' % sys.version.split()[0])
"

# nothing in it may say where it was built
for where in "$HOME" "$(pwd)"; do
    if grep -rlF -- "$where" build/python build/core > /dev/null 2>&1; then
        echo "prepare: these files name a folder of this computer ($where):" >&2
        grep -rlF -- "$where" build/python build/core | head >&2
        exit 1
    fi
done
echo "prepare: build/python $(du -sh build/python | cut -f1), build/core $(du -sh build/core | cut -f1)"
