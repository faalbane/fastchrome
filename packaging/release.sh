#!/usr/bin/env bash
# Builds, signs and notarizes the DMG people download, and points the Homebrew cask at it.
#
#   packaging/release.sh --dry-run        # unsigned DMG, to check the layout on this Mac
#   SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
#   NOTARY_PROFILE=fastchrome packaging/release.sh
#
# Once per Mac, save the notarization login in your keychain. Run it yourself: it asks for an
# app-specific password from https://account.apple.com.
#
#   xcrun notarytool store-credentials fastchrome --apple-id you@example.com --team-id TEAMID
#
# It uploads nothing except the DMG, to Apple's notary service. Publishing is the last, manual step
# and the command for it is printed at the end.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

arch="${ARCH:-arm64}"
version="$(sed -n 's/^version = "\(.*\)"/\1/p' Cargo.toml | head -1)"
dmg="dist/FastChrome-$arch.dmg"

if [[ "${1:-}" == "--dry-run" ]]; then
  identity="-"
else
  identity="${SIGN_IDENTITY:?set SIGN_IDENTITY, or use --dry-run}"
  profile="${NOTARY_PROFILE:?set NOTARY_PROFILE, or use --dry-run}"
  [[ -z "${ENGINE_APP:-}" ]] || { echo "ENGINE_APP skips the checksum, so it only works with --dry-run"; exit 1; }
  [[ -z "$(git status --porcelain)" ]] || { echo "Commit your changes first: a release has to match a commit."; exit 1; }
fi

packaging/build_app.py --arch "$arch" --sign "$identity" ${ENGINE_APP:+--engine "$ENGINE_APP"}

staging="$(mktemp -d dist/dmg.XXXXXX)"
trap 'rm -rf "$staging"' EXIT
mv dist/FastChrome.app "$staging/"
ln -s /Applications "$staging/Applications"
rm -f "$dmg"
# macOS sometimes still holds the disk image and says "Resource busy". Waiting a moment is enough.
for try in 1 2 3 4 5; do
  hdiutil create -ov -volname FastChrome -srcfolder "$staging" -fs APFS -format ULMO "$dmg" && break
  [[ $try -lt 5 ]] || exit 1
  sleep 5
done

if [[ "$identity" != "-" ]]; then
  codesign --sign "$identity" --timestamp "$dmg"
  xcrun notarytool submit "$dmg" --keychain-profile "$profile" --wait
  xcrun stapler staple "$dmg"
  # What a downloaded copy goes through on someone else's Mac.
  spctl --assess --type open --context context:primary-signature --verbose "$dmg"

  if [[ "$arch" == "arm64" ]]; then # the cask is for Apple silicon only
    sha="$(shasum -a 256 "$dmg" | cut -d' ' -f1)"
    sed -i '' -e "s/^  version \".*\"/  version \"$version\"/" -e "s/^  sha256 \".*\"/  sha256 \"$sha\"/" Casks/fastchrome.rb
  fi
fi

echo
echo "$dmg  $(du -h "$dmg" | cut -f1)"
if [[ "$identity" != "-" ]]; then
  cat <<NEXT
Try it on a Mac that has never had FastChrome, then publish:

  git commit -am "Release $version" && git push
  gh release create v$version $dmg --title "FastChrome $version" --generate-notes
NEXT
fi
