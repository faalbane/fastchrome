#!/usr/bin/env bash
# Puts the key server online (Google Cloud Run) and writes what the app needs to know into the source.
# Run it again after changing the server. It never shows a secret.
#
# The first run creates the secret FASTCHROME_LICENSE_SIGNING_KEY. Keep it: with a new one, every key
# sold so far stops working in the next version of the app.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
project="${PROJECT:?set PROJECT to the Google Cloud project}"
region="${REGION:-us-central1}"
name=fastchrome-keys
secret=FASTCHROME_LICENSE_SIGNING_KEY
g() { gcloud --quiet --project "$project" "$@"; }

node --test --test-skip-pattern="public half of the real key" >/dev/null || { echo "The tests fail: node --test server/keys"; exit 1; }

if ! g secrets describe "$secret" >/dev/null 2>&1; then
  node -e 'const { privateKey } = require("node:crypto").generateKeyPairSync("ed25519");
    process.stdout.write(privateKey.export({ format: "der", type: "pkcs8" }).toString("base64"))' |
    g secrets create "$secret" --replication-policy=automatic --data-file=-
fi
account="$(g projects describe "$project" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
g secrets add-iam-policy-binding "$secret" --member="serviceAccount:$account" --role=roles/secretmanager.secretAccessor >/dev/null

g run deploy "$name" --source . --region "$region" --allow-unauthenticated \
  --max-instances 10 --memory 256Mi --timeout 30 --service-account "$account" \
  --set-secrets "STRIPE_API_KEY=NEXTUP_STRIPE_API_KEY:latest,LICENSE_SIGNING_KEY=$secret:latest"

url="$(g run services describe "$name" --region "$region" --format='value(status.url)')"
public="$(g secrets versions access latest --secret "$secret" |
  node --input-type=module -e 'import { loadPrivateKey, publicHalf } from "./keys.mjs";
    let s = ""; for await (const p of process.stdin) s += p; console.log(publicHalf(loadPrivateKey(s)))')"
sed -i '' "s|^const LICENSE_PUBLIC_KEY = \".*\";|const LICENSE_PUBLIC_KEY = \"$public\";|" ../../extension/pro.js
sed -i '' "s|const KEY_SERVER = \".*\";|const KEY_SERVER = \"$url\";|" ../../site/pro.html
echo "Online: $url"
