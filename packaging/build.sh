#!/usr/bin/env bash
# Builds Keepalong.dmg and Keepalong.zip, ready to use on any Apple silicon Mac:  packaging/build.sh OUT_DIR
# Everything is inside, so people need neither Homebrew nor Apple's command line tools. Needs swiftc and uv here.
# OUT_DIR must be empty or from an earlier build. To sign it, see docs/TECHNICAL.md.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"

SIGN="${KEEPALONG_SIGN:-}"
NOTARIZE=""
if [ -n "$SIGN" ] && [ -n "${KEEPALONG_NOTARY_PROFILE:-}" ]; then NOTARIZE=1; fi
if [ -n "$SIGN" ] && [ -n "${NOTARY_KEY_PATH:-}" ] && [ -n "${NOTARY_KEY_ID:-}" ]; then NOTARIZE=1; fi
unchecked() { echo "WARNING: signed, but not checked by Apple. macOS will still warn people who download it." >&2; }
if [ -z "$NOTARIZE" ]; then
  if [ -n "${KEEPALONG_REQUIRE_NOTARY:-}" ]; then echo "This build must be signed and checked by Apple, but the certificate or the notary key is missing." >&2; exit 1; fi
  [ -z "$SIGN" ] || unchecked
fi

mkdir -p "$1"
OUT="$(cd "$1" && pwd)"
WHISPER="${WHISPER_TAG:-v1.9.6}"
PYTHON=3.12
TARGET=arm64-apple-macos14.4
W="$(mktemp -d "$OUT/build.XXXXXX")"
APP="$W/dmg/Keepalong.app"
RT="$APP/Contents/Resources/runtime"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO/pyproject.toml")"

mkdir -p "$W/dmg"
"$REPO/menubar/build.sh" "$APP"
mkdir -p "$RT/bin"

helper() { # name, file, extra flags
  local N="$1" F="$2"; shift 2
  swiftc -O -target "$TARGET" -o "$RT/bin/$N" "$F" "$@"
  codesign -s - -f --identifier "local.keepalong.$N" "$RT/bin/$N" 2>/dev/null
}
helper capture "$REPO/capture/capture.swift" -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$REPO/capture/Info.plist" & A=$!
helper screen "$REPO/capture/screen.swift" & B=$!
helper speech "$REPO/capture/speech.swift" -parse-as-library & C=$!
helper tiny "$REPO/capture/tiny.swift" & T=$!
# Next to each helper the sum of its source, to know on an update whether it really changed.
sum() { shasum -a 256 | cut -d' ' -f1; }
cat "$REPO/capture/capture.swift" "$REPO/capture/Info.plist" | sum > "$RT/bin/capture.source"
sum < "$REPO/capture/screen.swift" > "$RT/bin/screen.source"
sum < "$REPO/capture/speech.swift" > "$RT/bin/speech.source"
cat "$REPO/capture/tiny.swift" "$REPO/packaging/entitlements/tiny.plist" | sum > "$RT/bin/tiny.source"

# Whisper's server as one file, for the languages and Macs that Apple's models don't cover.
CACHE="$OUT/whisper-$WHISPER"
if [ ! -x "$CACHE/build/bin/whisper-server" ]; then
  [ -d "$CACHE" ] || git clone --quiet --depth 1 --branch "$WHISPER" https://github.com/ggml-org/whisper.cpp "$CACHE"
  # A tag can be moved to other code; this is what it was when it was chosen.
  if [ "$WHISPER" = v1.9.6 ] && [ "$(git -C "$CACHE" rev-parse HEAD)" != 96ec4d9823e9d0211944172da35f9f29134af990 ]; then
    echo "whisper.cpp $WHISPER is not the code it was. Look at what changed before building it." >&2; exit 1
  fi
  uvx --quiet cmake@4.5.1 -S "$CACHE" -B "$CACHE/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_METAL_EMBED_LIBRARY=ON \
    -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DWHISPER_BUILD_TESTS=OFF -DCMAKE_OSX_DEPLOYMENT_TARGET=14.4 -DCMAKE_OSX_ARCHITECTURES=arm64 > "$OUT/cmake.log"
  uvx --quiet cmake@4.5.1 --build "$CACHE/build" --target whisper-server -j 6 >> "$OUT/cmake.log"
fi
cp "$CACHE/build/bin/whisper-server" "$RT/bin/whisper-server"
strip "$RT/bin/whisper-server" 2>/dev/null
codesign -s - -f "$RT/bin/whisper-server" 2>/dev/null
echo "$WHISPER" > "$RT/bin/whisper-server.source"
wait $A; wait $B; wait $C; wait $T
# Without the right to compile code, tinyasr's WebAssembly would run many times slower.
codesign -s - -f --identifier local.keepalong.tiny --entitlements "$REPO/packaging/entitlements/tiny.plist" "$RT/bin/tiny" 2>/dev/null

# A Python of its own, with Keepalong in it. Only what the recorder uses is copied.
UV_PYTHON_INSTALL_DIR="$W/python" uv python install --quiet --no-bin "$PYTHON"
FROM="$(find "$W/python" -maxdepth 1 -type d -name 'cpython-*' | head -1)"
rsync -a --exclude __pycache__ --exclude /include --exclude /share --exclude /lib/pkgconfig --exclude '/lib/tcl*' --exclude '/lib/tk*' \
  --exclude '/lib/itcl*' --exclude '/lib/thread*' --exclude '/lib/libtcl*' --exclude '/lib/libtk*' --exclude '_tkinter*' \
  --exclude '/lib/python*/test' --exclude '/lib/python*/idlelib' --exclude '/lib/python*/tkinter' --exclude '/lib/python*/turtledemo' \
  --exclude '/lib/python*/ensurepip' --exclude '/lib/python*/config-*' --exclude '/lib/python*/site-packages/*' \
  --include '/bin/python3' --include "/bin/python$PYTHON" --exclude '/bin/*' "$FROM/" "$RT/python/"
PY="$RT/python/bin/python3"
SITE="$RT/python/lib/python$PYTHON/site-packages"
uv export --quiet --frozen --no-dev --no-emit-project --project "$REPO" -o "$W/requirements.txt" >/dev/null
uv pip install --quiet --python "$PY" --target "$SITE" --require-hashes -r "$W/requirements.txt"
echo "hatchling==1.33.0" > "$W/build-tools.txt"
uv pip install --quiet --python "$PY" --target "$SITE" --no-deps --build-constraints "$W/build-tools.txt" "$REPO"
script() { # these work from any folder, unlike the ones an installer writes
  printf '#!/bin/sh\nF="$0"\n[ -L "$F" ] && F="$(readlink "$F")"\nexec "$(dirname "$F")/python3" -m keepalong.%s "$@"\n' "$2" > "$RT/python/bin/$1"
  chmod +x "$RT/python/bin/$1"
}
script keepalong cli
script keepalong-mcp mcp_server
"$PY" -m compileall -q "$RT/python/lib" >/dev/null || true  # so nothing is written into the app later

cp "$REPO/packaging/setup.sh" "$APP/Contents/Resources/setup.sh"
cp -R "$REPO/LICENSE" "$REPO/packaging/THIRD-PARTY.md" "$REPO/packaging/licences" "$APP/Contents/Resources/"
BUILD="$VERSION-$(date -u +%Y%m%d%H%M%S)"
for KV in "KeepalongBuild $BUILD" "CFBundleShortVersionString $VERSION" "CFBundleVersion $VERSION"; do
  plutil -replace "${KV% *}" -string "${KV#* }" "$APP/Contents/Info.plist"
done
if [ -n "$SIGN${KEEPALONG_HARDENED:-}" ]; then
  "$REPO/packaging/sign.sh" "$APP"
else
  codesign -s - -f --options runtime --entitlements "$REPO/menubar/app.entitlements" "$APP" 2>/dev/null
fi
codesign --verify --deep --strict "$APP"
[ -z "$NOTARIZE" ] || "$REPO/packaging/sign.sh" --notarize "$APP"

ln -s /Applications "$W/dmg/Applications"
ditto -ck --keepParent "$APP" "$W/Keepalong.zip"
FORMAT=ULMO
[ -z "$SIGN" ] || FORMAT=UDZO  # larger, but the format Apple asks for
hdiutil create -quiet -volname Keepalong -srcfolder "$W/dmg" -format $FORMAT "$W/Keepalong.dmg"
[ -z "$SIGN" ] || codesign -s "$SIGN" --timestamp --identifier local.keepalong.menubar.dmg "$W/Keepalong.dmg"
[ -z "$NOTARIZE" ] || "$REPO/packaging/sign.sh" --notarize "$W/Keepalong.dmg"
mv -f "$W/Keepalong.zip" "$W/Keepalong.dmg" "$OUT/"
echo "$W/dmg/Keepalong.app"
du -sh "$OUT/Keepalong.dmg" "$OUT/Keepalong.zip" "$APP"
if [ -n "$SIGN" ] && [ -z "$NOTARIZE" ]; then unchecked; fi
