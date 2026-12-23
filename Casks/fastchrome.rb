# frozen_string_literal: true

# brew tap faalbane/fastchrome https://github.com/faalbane/fastchrome
# brew install --cask faalbane/fastchrome/fastchrome
cask "fastchrome" do
  version "0.6.1"
  sha256 "ca1cb15eb3e59d8349e74d7605324d37faa7613072a81b224b94dee2f5f5e7d8" # set by packaging/release.sh

  url "https://github.com/faalbane/fastchrome/releases/download/v#{version}/FastChrome-arm64.dmg"
  name "FastChrome"
  desc "Chromium that puts unused tabs to sleep to save memory"
  homepage "https://github.com/faalbane/fastchrome"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: :ventura

  app "FastChrome.app"
  binary "#{appdir}/FastChrome.app/Contents/MacOS/FastChrome", target: "fastchrome"

  zap trash: [
    "~/.fastchrome",
    "~/Library/Caches/dev.fastchrome.browser",
    "~/Library/Preferences/dev.fastchrome.browser.plist",
    "~/Library/Saved Application State/dev.fastchrome.browser.savedState",
  ]
end
