# frozen_string_literal: true

# brew tap faalbane/fastchrome https://github.com/faalbane/fastchrome
# brew install --cask faalbane/fastchrome/fastchrome
cask "fastchrome" do
  version "0.6.2"
  sha256 "08d2b042d8fa2dffba97aefe0070a2b607a0c86ba6a19883778d2f8e9c8633bf" # set by packaging/release.sh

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
