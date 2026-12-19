#!/bin/sh
# The small agent program for a Mac with an Apple chip: the Python the Mac app carries (desktop-app/scripts/prepare.sh
# makes it in desktop-app/build/python) and the core, in one archive. The relay hands it out at /agent/ (relay/web.py),
# and the command the page gives installs it (web.INSTALL).
#
#   sh relay/agent.sh <folder to put it in> [the Python folder]
#
# On the official relay the archive goes to the volume, not into the image:
#   fly ssh sftp put -a coteam3-relay <folder>/coteam3-agent-macos-arm64.tar.gz /data/dist/coteam3-agent-macos-arm64.tar.gz
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:?"where to put it"}
PY=${2:-$ROOT/desktop-app/build/python}
[ -x "$PY/bin/python3" ] || { echo "agent: no Python in $PY (desktop-app/scripts/prepare.sh makes it)" >&2; exit 1; }
file -b "$PY/bin/python3" | grep -q arm64 || { echo "agent: the Python in $PY is not for Apple chips" >&2; exit 1; }
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/core"
cp -R "$PY" "$T/python"
rm -f "$T/python/.made"
cp "$ROOT/run.py" "$T/core/"
cp -R "$ROOT/coteam3" "$T/core/coteam3"
find "$T" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p "$OUT"
COPYFILE_DISABLE=1 tar -czf "$OUT/coteam3-agent-macos-arm64.tar.gz" -C "$T" python core
# what the programs already installed ask for, to know whether there is a newer one (run.py update_agent): put it on the
# volume beside the bundle, as /data/dist/agent.json
"$PY/bin/python3" -I -c '
import hashlib, json, os, sys
sys.path.insert(0, sys.argv[1])
import coteam3
f = sys.argv[2]
with open(f, "rb") as x:
    data = x.read()
json.dump({"build": coteam3.__build__, "version": coteam3.__version__, "file": os.path.basename(f),
           "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}, open(sys.argv[3], "w"))
' "$T/core" "$OUT/coteam3-agent-macos-arm64.tar.gz" "$OUT/agent.json"
ls -l "$OUT/coteam3-agent-macos-arm64.tar.gz" "$OUT/agent.json"
