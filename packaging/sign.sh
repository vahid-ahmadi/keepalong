#!/usr/bin/env bash
# Signs a finished Keepalong.app from the inside out, for packaging/build.sh:
#   packaging/sign.sh Keepalong.app               sign, with KEEPALONG_SIGN (a Developer ID Application identity), or
#                                                 only for this Mac but as strictly, with KEEPALONG_HARDENED=1. Else nothing.
#   packaging/sign.sh --notarize APP_OR_DMG       let Apple check it, and attach the answer
#   packaging/sign.sh --list DIR                  every program and library in it
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
die() { echo "sign.sh: $*" >&2; exit 1; }

list() { # a file for two kinds of Mac gets a line for each kind too, which is not a file
  find "$1" -type f -print0 | xargs -0 file -F $'\t' | awk -F'\t' '$2 ~ /^ *Mach-O/ && $1 !~ /\(for architecture [^)]*\):?$/ { print $1 }'
}

notarize() {
  local FILE="$1" SEND="$1" W ID STATUS KEY
  if [ -n "${KEEPALONG_NOTARY_PROFILE:-}" ]; then KEY=(--keychain-profile "$KEEPALONG_NOTARY_PROFILE")
  else
    KEY=(--key "$NOTARY_KEY_PATH" --key-id "$NOTARY_KEY_ID")
    [ -z "${NOTARY_ISSUER:-}" ] || KEY+=(--issuer "$NOTARY_ISSUER")  # a team's key has one, a person's own key does not
  fi
  W="$(mktemp -d)"
  if [ -d "$FILE" ]; then SEND="$W/app.zip"; ditto -ck --keepParent "$FILE" "$SEND"; fi
  echo "Apple is checking $(basename "$FILE")"
  # The answer decides, not the exit code: a refusal is an answer too.
  xcrun notarytool submit "$SEND" "${KEY[@]}" --wait --timeout 2h --output-format json > "$W/answer.json" || true
  ID="$(plutil -extract id raw -o - "$W/answer.json" 2>/dev/null)" || ID=""
  STATUS="$(plutil -extract status raw -o - "$W/answer.json" 2>/dev/null)" || STATUS=""
  if [ -n "$ID" ]; then xcrun notarytool log "$ID" "${KEY[@]}" || true; fi  # it can hold warnings when all is well
  if [ "$STATUS" != Accepted ]; then cat "$W/answer.json" >&2; die "Apple did not accept $FILE (${STATUS:-no answer})"; fi
  rm -rf "${W:?}"
  xcrun stapler staple "$FILE"
}

case "${1:-}" in
  --list) list "$2"; exit ;;
  --notarize) notarize "$2"; exit ;;
esac

APP="$1"
if [ -n "${KEEPALONG_SIGN:-}" ]; then
  FLAGS=(-s "$KEEPALONG_SIGN" -f --options runtime --timestamp)
elif [ -n "${KEEPALONG_HARDENED:-}" ]; then
  FLAGS=(-s - -f --options runtime --timestamp=none)
else
  exit 0
fi

RT="$APP/Contents/Resources/runtime"
FOUND="$(list "$RT")"
LIBS=()
while IFS= read -r F; do
  case "$F" in
    # The recorder starts capture, and macOS may ask either of them for the right to use a microphone.
    # Python loads its libraries itself. Signed only for this Mac they have no common owner, which macOS would refuse.
    "$RT"/python/bin/*) codesign "${FLAGS[@]}" --identifier local.keepalong.python --entitlements "$HERE/entitlements/python.plist" "$F" ;;
    "$RT"/bin/capture) codesign "${FLAGS[@]}" --identifier local.keepalong.capture --entitlements "$HERE/entitlements/capture.plist" "$F" ;;
    "$RT"/bin/tiny) codesign "${FLAGS[@]}" --identifier local.keepalong.tiny --entitlements "$HERE/entitlements/tiny.plist" "$F" ;;
    "$RT"/bin/*) codesign "${FLAGS[@]}" --identifier "local.keepalong.$(basename "$F")" "$F" ;;
    ?*) LIBS+=("$F") ;;
  esac
done <<< "$FOUND"
[ ${#LIBS[@]} = 0 ] || codesign "${FLAGS[@]}" "${LIBS[@]}"

# setup.sh replaces a helper only when its .source changes. The owner's team in it replaces them all once, on the first
# signed update: macOS then knows a helper by its owner, and a permission can outlast the next change.
if [ -n "${KEEPALONG_SIGN:-}" ]; then
  INFO="$(codesign -dvv "$RT/bin/capture" 2>&1)"
  TEAM="$(sed -n 's/^TeamIdentifier=//p' <<< "$INFO")"
  grep -q '^Authority=Developer ID Application' <<< "$INFO" || die "KEEPALONG_SIGN must be a Developer ID Application certificate"
  for F in "$RT"/bin/*.source; do
    SUM="$(cut -d' ' -f1 "$F")"
    echo "$SUM $TEAM" > "$F"
  done
fi

codesign "${FLAGS[@]}" --entitlements "$HERE/../menubar/widget/widget.entitlements" "$APP/Contents/PlugIns/KeepalongWidget.appex"
codesign "${FLAGS[@]}" --entitlements "$HERE/../menubar/app.entitlements" "$APP"
