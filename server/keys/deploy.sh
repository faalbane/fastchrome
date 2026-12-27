#!/usr/bin/env bash
# Puts the key server online (Google Cloud Run) and writes what the app needs to know into the source.
# Run it again after changing the server. It never shows a secret.
#
# The first run creates the secret FASTCHROME_LICENSE_SIGNING_KEY. Keep its version 1 for good: with
# another key, everything sold so far stops working. So a later run only accepts the key the app knows.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
project="${PROJECT:?set PROJECT to the Google Cloud project}"
region="${REGION:-us-central1}"
name=fastchrome-keys
secret=FASTCHROME_LICENSE_SIGNING_KEY
g() { gcloud --quiet --project "$project" "$@"; }

node --test --test-skip-pattern="public half of the real key" >/dev/null || { echo "The tests fail: node --test server/keys"; exit 1; }

known="$(sed -n 's/^const LICENSE_PUBLIC_KEY = "\(.*\)";/\1/p' ../../extension/pro.js)"
if [[ -z "$known" ]] && ! g secrets describe "$secret" >/dev/null 2>&1; then
  node -e 'const { privateKey } = require("node:crypto").generateKeyPairSync("ed25519");
    process.stdout.write(privateKey.export({ format: "der", type: "pkcs8" }).toString("base64"))' |
    g secrets create "$secret" --replication-policy=automatic --data-file=-
fi
public="$(g secrets versions access 1 --secret "$secret" |
  node --input-type=module -e 'import { loadPrivateKey, publicHalf } from "./keys.mjs";
    let s = ""; for await (const p of process.stdin) s += p; console.log(publicHalf(loadPrivateKey(s)))')"
[[ -n "$public" && ( -z "$known" || "$known" == "$public" ) ]] ||
  { echo "This project's signing key is not the one the app knows. Wrong project?"; exit 1; }
account="$(g projects describe "$project" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
g secrets add-iam-policy-binding "$secret" --member="serviceAccount:$account" --role=roles/secretmanager.secretAccessor >/dev/null

g run deploy "$name" --source . --region "$region" --allow-unauthenticated \
  --max-instances 5 --memory 256Mi --timeout 30 --service-account "$account" \
  --set-secrets "STRIPE_API_KEY=NEXTUP_STRIPE_API_KEY:latest,LICENSE_SIGNING_KEY=$secret:1"

url="$(g run services describe "$name" --region "$region" --format='value(status.url)')"
sed -i '' "s|^const LICENSE_PUBLIC_KEY = \".*\";|const LICENSE_PUBLIC_KEY = \"$public\";|" ../../extension/pro.js
sed -i '' "s|const KEY_SERVER = \".*\";|const KEY_SERVER = \"$url\";|" ../../site/pro.html
grep -q "LICENSE_PUBLIC_KEY = \"$public\"" ../../extension/pro.js && grep -q "KEY_SERVER = \"$url\"" ../../site/pro.html ||
  { echo "Online: $url, but the app or the page does not know it"; exit 1; }
echo "Online: $url"
