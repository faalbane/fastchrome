#!/usr/bin/env bash
# Builds FastChrome from source and installs it. Most people want the download in the README.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if ! command -v cargo >/dev/null; then
  echo "FastChrome's launcher is written in Rust. Install it from https://rustup.rs and run this again."
  exit 1
fi

if [[ "$(uname -s)" == "Darwin" ]]; then
  # An installed Chromium saves the 150 MB download, if it is the version we test against.
  engine=()
  want="$(/usr/bin/python3 -c 'import json; print(json.load(open("packaging/engine.json"))["version"].split("-")[0])')"
  have="$(defaults read /Applications/Chromium.app/Contents/Info CFBundleShortVersionString 2>/dev/null || true)"
  [[ "$have" == "$want" ]] && engine=(--engine /Applications/Chromium.app)
  packaging/build_app.py --install ${engine[@]+"${engine[@]}"}
else
  cargo install --locked --path .
  fastchrome doctor
fi
