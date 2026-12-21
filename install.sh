#!/usr/bin/env bash
set -euo pipefail

echo "🔥 Installing FastChrome..."

if [[ "$(uname -s)" == "Darwin" ]]; then
  if [[ ! -d "/Applications/Chromium.app" ]]; then
    if command -v brew >/dev/null 2>&1; then
      echo "Installing open-source Ungoogled Chromium via Homebrew..."
      brew install --cask ungoogled-chromium
      xattr -dr com.apple.quarantine /Applications/Chromium.app 2>/dev/null || true
    else
      echo "Please install Homebrew (https://brew.sh) or install Chromium.app into /Applications first."
      exit 1
    fi
  fi
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  chmod +x "$SCRIPT_DIR/bin/fastchrome"
  "$SCRIPT_DIR/bin/fastchrome" install-app --profile turbo
  "$SCRIPT_DIR/bin/fastchrome" doctor
  echo ""
  echo "✅ Done! Launch FastChrome from Spotlight/Applications or run: ./bin/fastchrome launch"
else
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  chmod +x "$SCRIPT_DIR/bin/fastchrome"
  "$SCRIPT_DIR/bin/fastchrome" doctor
  echo ""
  echo "✅ Done! Run: ./bin/fastchrome launch"
fi
